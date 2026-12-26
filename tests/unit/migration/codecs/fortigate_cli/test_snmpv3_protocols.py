"""A FortiOS SNMPv3 user's protocols, written as FortiOS names them, and
never as another algorithm.

FortiOS's ``config system snmp user`` takes ``auth-proto`` md5, sha
(SHA-1), sha224, sha256, sha384 or sha512, and ``priv-proto`` des, aes
(AES-128), aes256 or aes256cisco (Fortinet, FortiOS CLI reference).  The
tables below are typed by hand from that reference, not read from the
codec.  A canonical protocol FortiOS has is written as its keyword and
read back as the same protocol; one it has not (AES-192, 3DES) is a
``#`` review line in place of the user, said in the job's warnings, and
the job is ``partial``.  Up to 0.8.2 3DES was written ``aes``, a user
encrypted with another cipher, and AES-192 ``aes192``, a value FortiOS
does not take, in jobs that said ``completed``.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.fortigate_cli import render as fg_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

#: Each canonical authentication protocol and the FortiOS keyword it is
#: written as, or ``None`` where FortiOS has none.
AUTH: dict[str, str | None] = {
    "md5": "md5", "sha": "sha", "sha224": "sha224",
    "sha256": "sha256", "sha384": "sha384", "sha512": "sha512",
}

#: Each canonical privacy protocol and the FortiOS keyword it is written
#: as, or ``None`` where FortiOS has none.
PRIV: dict[str, str | None] = {
    "des": "des", "3des": None, "aes": "aes", "aes128": "aes",
    "aes192": None, "aes256": "aes256", "aes256c": "aes256cisco",
}

#: What a protocol is read back as, where not itself: FortiOS ``aes`` is
#: AES-128, which the parser reads as ``aes128``.
BACK = {"aes": "aes128"}

#: Each keyword the reference lists, with the canonical protocol it is
#: read as.  ``aes256cisco`` is AES-256 that extends a key the hash is
#: too short for with Cisco's method, which the tree calls ``aes256c``.
READS: dict[str, dict[str, str]] = {
    "auth-proto": {
        "md5": "md5", "sha": "sha", "sha224": "sha224",
        "sha256": "sha256", "sha384": "sha384", "sha512": "sha512",
    },
    "priv-proto": {
        "des": "des", "aes": "aes128", "aes256": "aes256",
        "aes256cisco": "aes256c",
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
    """A job onto FortiOS of a user of *auth* and *priv*, whose keys are
    passphrases (which FortiOS takes from any source, and encrypts).  Its
    group reads, which FortiOS gives every user, so that no line is about
    the grant."""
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
        _Gives(get_codec("cisco_iosxe_cli"), tree), get_codec("fortigate_cli"), "x\n",
    )


def _settings(rendered: str) -> list[dict[str, str]]:
    """Each ``edit "fakeUser"`` record of the text, as its ``set`` words."""
    records: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for raw in rendered.splitlines():
        line = raw.strip()
        if line == 'edit "fakeUser"':
            current = {}
            records.append(current)
        elif current is not None and line == "next":
            current = None
        elif current is not None and line.startswith("set "):
            words = line.split(None, 2)
            if len(words) == 3:
                current[words[1]] = words[2]
    return records


def _problems(auth: str, priv: str, job: Any) -> list[str]:
    """What is wrong with *job*, the user of *auth* and *priv* onto
    FortiOS, a sentence each: read from the output's text and from the
    output parsed again, never from the codec's own tables."""
    rendered = job.rendered or ""
    records = _settings(rendered)
    said = [ln for ln in rendered.splitlines() if ln.startswith("# snmpv3 user fakeUser")]
    warned = [w for w in job.warnings if w.startswith("Review: snmpv3 user fakeUser")]
    back = get_codec("fortigate_cli").parse(rendered).snmp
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
    want = {"auth-proto": AUTH[auth]}
    if priv:
        want["priv-proto"] = PRIV[priv]
    got = {k: v for k, v in (records[0] if len(records) == 1 else {}).items() if k in want}
    if got != want:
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
    ("md5", ""),
    ("sha512", "3des"),
]


@pytest.mark.parametrize(("auth", "priv"), CASES, ids=[f"{a}-{p or 'none'}" for a, p in CASES])
def test_each_protocol_is_fortioss_own_or_said(auth: str, priv: str) -> None:
    assert _problems(auth, priv, _job(auth, priv)) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [(field, value) for field, values in READS.items() for value in values],
)
def test_the_parser_reads_each_keyword(field: str, value: str) -> None:
    auth = value if field == "auth-proto" else "sha"
    priv = value if field == "priv-proto" else "des"
    tree = get_codec("fortigate_cli").parse(
        "config system snmp sysinfo\n    set status enable\nend\n"
        "config system snmp user\n"
        '    edit "fakeUser"\n'
        "        set security-level auth-priv\n"
        f"        set auth-proto {auth}\n"
        '        set auth-pwd "fakeAuthPass"\n'
        f"        set priv-proto {priv}\n"
        '        set priv-pwd "fakePrivPass"\n'
        "    next\n"
        "end\n",
    )
    [user] = tree.snmp.v3_users
    got = user.auth_protocol if field == "auth-proto" else user.priv_protocol
    assert got == READS[field][value]


class TestEachCheckFails:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_another_hash_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(fg_render._SNMPV3_AUTH, "sha256", "sha")
        assert _problems("sha256", "aes128", _job("sha256", "aes128"))

    def test_another_cipher_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(fg_render._SNMPV3_PRIV, "3des", "aes")
        assert _problems("sha", "3des", _job("sha", "3des"))

    def test_a_value_fortios_does_not_take(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(fg_render._SNMPV3_PRIV, "aes192", "aes192")
        assert _problems("sha", "aes192", _job("sha", "aes192"))

    def test_a_user_left_out_and_not_said(self) -> None:
        job = _job("sha", "3des")
        quiet = [w for w in job.warnings if not w.startswith("Review: ")]
        assert quiet != job.warnings
        assert _problems("sha", "3des", job.model_copy(update={
            "warnings": quiet, "status": MigrationJobStatus.completed,
        }))
