"""An SNMPv3 user of AES-192 or AES-256 whose hash is shorter than the
cipher's key.

A localised key is as long as the hash that made it: MD5 gives 16 bytes,
SHA-1 20 and SHA-224 28, where AES-192 takes 24 and AES-256 32.  The key is then
extended, and two methods are in use: the AES draft's (a hash of the key
appended to it) and Cisco's (the key localised again).  A manager set
for one does not decrypt a user written with the other, and the
configuration that holds the user says nothing of which method the
device uses.

So a job onto another platform writes the target's keyword for the
SOURCE's method where it has one (FortiOS: ``aes256cisco`` is Cisco's,
``aes256`` is not, by Fortinet's CLI reference); writes a review line in
place of the user where every keyword the target has is established to
extend it otherwise (IOS-XE uses Cisco's, by Cisco's page; Arista EOS the
draft's, by Arista's own generator); and writes the user with a line
that asks for a check on the device where neither is established (NX-OS,
Junos, AOS-CX and RouterOS: no vendor page found names a method).  A
hash as long as the key needs no extension, and a job between two
configs of one platform carries the user as it stands.

What each job is to do is typed here by hand, cell by cell, and the
output is read as TEXT by a reader of each target's grammar written
here, beside the target's own parser: a guard that asked the product's
table would agree with it.
"""
from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration import _usm_keys
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

AUTH_KEY = "fakeAuthPass"
PRIV_KEY = "fakePrivPass"

#: Each source: (codec, the tree's ``source_vendor``, the privacy
#: protocol of its user).  FortiOS is there twice, once for each of its
#: AES-256 keywords.
SOURCES: dict[str, tuple[str, str, str]] = {
    "IOS-XE": ("cisco_iosxe_cli", "cisco_iosxe", "aes256"),
    "FortiOS aes256cisco": ("fortigate_cli", "fortigate", "aes256c"),
    "FortiOS aes256": ("fortigate_cli", "fortigate", "aes256"),
    "Arista EOS": ("arista_eos", "arista_eos", "aes256"),
    "Junos": ("juniper_junos", "juniper_junos", "aes256"),
    "IOS-XE AES-192": ("cisco_iosxe_cli", "cisco_iosxe", "aes192"),
    "Arista EOS AES-192": ("arista_eos", "arista_eos", "aes192"),
}

#: Hashes shorter than every key above, and one long enough for both.
SHORT = ("md5", "sha")
LONG = "sha256"

#: SHA-224 gives 28 bytes: short of AES-256's 32, and enough for
#: AES-192's 24.  Its jobs are read on the targets whose grammar has both
#: SHA-224 and AES-256, from the sources whose own grammar has SHA-224.
SHA224 = "sha224"
SHA224_SOURCES = (
    "FortiOS aes256cisco", "FortiOS aes256", "Arista EOS", "Junos",
    "Arista EOS AES-192",
)
SHA224_TARGETS = (
    "arista_eos", "aruba_aoscx", "cisco_nxos", "fortigate_cli",
    "juniper_junos",
)

W, D, R, L = "written", "doubted", "refused", "lacked"

#: What a job of a user whose hash is too short does on each target:
#: (outcome, the privacy protocol the target's parser reads back).
#: ``written``: the user, and no line about it.  ``doubted``: the user,
#: and one line that asks for a check on the device; the job is not
#: held.  ``refused``: one review line in place of the user; the job is
#: partial.  ``lacked``: the target has no such cipher, and says so.
WHEN_SHORT: dict[str, dict[str, tuple[str, str]]] = {
    "IOS-XE": {
        "cisco_iosxe_cli": (W, "aes256"), "fortigate_cli": (W, "aes256c"),
        "arista_eos": (R, ""), "juniper_junos": (D, "aes256"),
        "cisco_nxos": (D, "aes256"), "aruba_aoscx": (D, "aes256"),
        "mikrotik_routeros": (D, "aes256"),
        "dell_os10": (L, ""), "aruba_aoss": (L, ""), "vyos": (L, ""),
    },
    "FortiOS aes256cisco": {
        "cisco_iosxe_cli": (W, "aes256"), "fortigate_cli": (W, "aes256c"),
        "arista_eos": (R, ""), "juniper_junos": (D, "aes256"),
        "cisco_nxos": (D, "aes256"), "aruba_aoscx": (D, "aes256"),
        "mikrotik_routeros": (D, "aes256"),
        "dell_os10": (L, ""), "aruba_aoss": (L, ""), "vyos": (L, ""),
    },
    "FortiOS aes256": {
        "cisco_iosxe_cli": (R, ""), "fortigate_cli": (W, "aes256"),
        "arista_eos": (D, "aes256"), "juniper_junos": (D, "aes256"),
        "cisco_nxos": (D, "aes256"), "aruba_aoscx": (D, "aes256"),
        "mikrotik_routeros": (D, "aes256"),
        "dell_os10": (L, ""), "aruba_aoss": (L, ""), "vyos": (L, ""),
    },
    "Arista EOS": {
        "cisco_iosxe_cli": (R, ""), "fortigate_cli": (D, "aes256"),
        "arista_eos": (W, "aes256"), "juniper_junos": (D, "aes256"),
        "cisco_nxos": (D, "aes256"), "aruba_aoscx": (D, "aes256"),
        "mikrotik_routeros": (D, "aes256"),
        "dell_os10": (L, ""), "aruba_aoss": (L, ""), "vyos": (L, ""),
    },
    "Junos": {
        "cisco_iosxe_cli": (D, "aes256"), "fortigate_cli": (D, "aes256"),
        "arista_eos": (D, "aes256"), "juniper_junos": (W, "aes256"),
        "cisco_nxos": (D, "aes256"), "aruba_aoscx": (D, "aes256"),
        "mikrotik_routeros": (D, "aes256"),
        "dell_os10": (L, ""), "aruba_aoss": (L, ""), "vyos": (L, ""),
    },
    "IOS-XE AES-192": {
        "cisco_iosxe_cli": (W, "aes192"), "fortigate_cli": (L, ""),
        "arista_eos": (R, ""), "juniper_junos": (L, ""),
        "cisco_nxos": (L, ""), "aruba_aoscx": (D, "aes192"),
        "mikrotik_routeros": (L, ""),
        "dell_os10": (L, ""), "aruba_aoss": (L, ""), "vyos": (L, ""),
    },
    "Arista EOS AES-192": {
        "cisco_iosxe_cli": (R, ""), "fortigate_cli": (L, ""),
        "arista_eos": (W, "aes192"), "juniper_junos": (L, ""),
        "cisco_nxos": (L, ""), "aruba_aoscx": (D, "aes192"),
        "mikrotik_routeros": (L, ""),
        "dell_os10": (L, ""), "aruba_aoss": (L, ""), "vyos": (L, ""),
    },
}

#: The same users with a hash as long as the key: no extension, so the
#: user is written wherever the target has the cipher.
WHEN_LONG: dict[str, dict[str, tuple[str, str]]] = {
    source: {
        target: (
            (W, "aes256c" if (source, target) == ("FortiOS aes256cisco", "fortigate_cli")
             else SOURCES[source][2].replace("aes256c", "aes256"))
            if outcome in (W, D, R) or (SOURCES[source][2] == "aes192" and target == "arista_eos")
            else (L, "")
        )
        for target, (outcome, _) in cells.items()
    }
    for source, cells in WHEN_SHORT.items()
}

#: The public codecs that write no SNMPv3 user at all.
WRITE_NO_USER = frozenset({"cisco_iosxe", "cisco_iosxr", "opnsense"})

#: The privacy keyword of the user, read from each target's text by a
#: pattern of its grammar typed here.
TEXT_READER: dict[str, str] = {
    "cisco_iosxe_cli": r"^snmp-server user fakeUser .* priv (aes \d+|\S+) ",
    "arista_eos": r"^snmp-server user fakeUser .* priv (\S+) ",
    "cisco_nxos": r"^snmp-server user fakeUser .* priv (\S+) ",
    "aruba_aoscx": r"^snmpv3 user fakeUser .* priv (\S+) ",
    "juniper_junos": r"^set snmp v3 usm local-engine user fakeUser (privacy-\S+) ",
    "fortigate_cli": r"^[^\S\n]*set priv-proto (\S+)[^\S\n]*$",
    "mikrotik_routeros": r"^add name=fakeUser .*encryption-protocol=(\S+) ",
    "dell_os10": r"^snmp-server user fakeUser .* priv (\S+) ",
    "aruba_aoss": r"^snmpv3 user fakeUser .* priv (\S+) ",
    "vyos": r"^[^\S\n]*privacy \{[^}]*type (\S+)",
}

#: Each canonical protocol as each target spells it, typed by hand.
WORD: dict[str, dict[str, str]] = {
    "cisco_iosxe_cli": {"aes256": "aes 256", "aes192": "aes 192"},
    "arista_eos": {"aes256": "aes256", "aes192": "aes192"},
    "cisco_nxos": {"aes256": "aes-256"},
    "aruba_aoscx": {"aes256": "aes256", "aes192": "aes192"},
    "juniper_junos": {"aes256": "privacy-aes256"},
    "fortigate_cli": {"aes256": "aes256", "aes256c": "aes256cisco"},
    "mikrotik_routeros": {"aes256": "AES256"},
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


def _job(source: str, auth: str, target: str) -> Any:
    """A job onto *target* of the user of *source* with hash *auth*."""
    codec, vendor, priv = SOURCES[source]
    tree = CanonicalIntent(hostname="r1", source_vendor=vendor, snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name="fakeUser", group="fakeGroup", group_access="read",
            auth_protocol=auth, auth_passphrase=AUTH_KEY, auth_kind="plaintext",
            priv_protocol=priv, priv_passphrase=PRIV_KEY, priv_kind="plaintext",
        ),
    ]))
    return run_plan(_Gives(get_codec(codec), tree), get_codec(target), "x\n")


def _cases() -> list[tuple[str, str, str]]:
    return [
        (source, auth, target)
        for source in SOURCES
        for auth in (*SHORT, LONG)
        for target in sorted(list_public_codecs())
    ] + [
        (source, SHA224, target)
        for source in SHA224_SOURCES
        for target in SHA224_TARGETS
    ]


def _expected(source: str, auth: str, target: str) -> tuple[str, str]:
    short = auth in SHORT or (auth == SHA224 and SOURCES[source][2] != "aes192")
    return (WHEN_SHORT if short else WHEN_LONG)[source][target]


def _problems(source: str, auth: str, target: str, job: Any) -> list[str]:
    """What is wrong with *job*, a sentence each."""
    text = job.rendered or ""
    if target in WRITE_NO_USER:
        return [f"a key of the user is in the output of {target}"] if PRIV_KEY in text else []
    outcome, back = _expected(source, auth, target)
    cipher = SOURCES[source][2].replace("aes256c", "aes256")
    lines = [ln.strip() for ln in text.splitlines()]
    said = [ln for ln in lines if "fakeUser" in ln and "review:" in ln]
    warned = [w for w in job.warnings if "fakeUser" in w]
    written = re.findall(TEXT_READER[target], text, re.M)
    parsed = get_codec(target).parse(text).snmp if text.strip() else None
    users = [(u.name, u.priv_protocol) for u in (parsed.v3_users if parsed else [])]
    problems: list[str] = []
    if outcome in (W, D):
        if written != [WORD[target][back]]:
            problems.append(f"the user is written with {written}, not {WORD[target][back]!r}")
        if users != [("fakeUser", back)]:
            problems.append(f"it is read back as {users}, not as {back!r}")
        if PRIV_KEY not in text:
            problems.append("its privacy key is not in the output")
        if warned:
            problems.append(f"the job says {warned}")
        if job.status is not MigrationJobStatus.completed:
            problems.append(f"the job is {job.status.value}")
        if outcome == W and said:
            problems.append(f"a line is written about it: {said}")
        if outcome == D and (len(said) != 1 or "check it on the device" not in said[0]):
            problems.append(f"the lines that ask for a check are {said}")
        return problems
    if written or users:
        problems.append(f"the user is written: {written} {users}")
    if PRIV_KEY in text or AUTH_KEY in text:
        problems.append("a key of the user is in the output")
    if len(warned) != 1:
        problems.append(f"the job says {warned}")
    if job.status is not MigrationJobStatus.partial:
        problems.append(f"the job is {job.status.value}")
    if outcome == R:
        if len(said) != 1 or "re-create this user on the target" not in said[0] or (
            "extends it" not in said[0]
        ):
            problems.append(f"the lines that say it are {said}")
    elif len(said) != 1 or f"{cipher} encryption" not in said[0]:
        problems.append(f"the lines that say the target lacks {cipher} are {said}")
    return problems


def test_every_codec_that_writes_a_user_is_in_the_table() -> None:
    writes = set(list_public_codecs()) - WRITE_NO_USER
    for source, cells in WHEN_SHORT.items():
        assert set(cells) == writes, source
    assert set(TEXT_READER) == writes


@pytest.mark.parametrize(("source", "auth", "target"), _cases())
def test_each_user_is_written_with_its_sources_extension_or_said(
    source: str, auth: str, target: str,
) -> None:
    assert _problems(source, auth, target, _job(source, auth, target)) == []


_A_FORTIOS_USER = """\
config system snmp sysinfo
    set status enable
end
config system snmp user
    edit "fakeUser"
        set security-level auth-priv
        set auth-proto sha
        set auth-pwd fakeAuthPass
        set priv-proto aes256cisco
        set priv-pwd fakePrivPass
    next
end
"""


def test_a_fortios_aes256cisco_user_keeps_its_keyword() -> None:
    fortios = get_codec("fortigate_cli")
    users = fortios.parse(_A_FORTIOS_USER).snmp.v3_users
    assert [(u.name, u.priv_protocol) for u in users] == [("fakeUser", "aes256c")]
    job = run_plan(fortios, fortios, _A_FORTIOS_USER)
    written = re.findall(TEXT_READER["fortigate_cli"], job.rendered or "", re.M)
    assert written == ["aes256cisco"], job.rendered
    assert job.status is MigrationJobStatus.completed, job.error


class TestTheChecks:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_the_keyword_for_the_other_method(self) -> None:
        job = _job("IOS-XE", "sha", "fortigate_cli")
        rendered = job.rendered.replace("aes256cisco", "aes256")
        assert _problems("IOS-XE", "sha", "fortigate_cli", job.model_copy(update={"rendered": rendered}))

    def test_a_refused_user_written(self) -> None:
        written = _job("Arista EOS", "sha", "arista_eos")
        assert _problems("IOS-XE", "sha", "arista_eos", written)

    def test_a_refusal_that_does_not_hold_the_job(self) -> None:
        job = _job("IOS-XE", "sha", "arista_eos")
        assert _problems("IOS-XE", "sha", "arista_eos", job.model_copy(update={
            "status": MigrationJobStatus.completed, "warnings": [],
        }))

    def test_a_doubt_left_unsaid(self) -> None:
        job = _job("IOS-XE", "sha", "juniper_junos")
        rendered = "\n".join(ln for ln in job.rendered.splitlines() if "review:" not in ln)
        assert _problems("IOS-XE", "sha", "juniper_junos", job.model_copy(update={"rendered": rendered}))

    def test_a_doubt_that_holds_the_job(self) -> None:
        job = _job("IOS-XE", "sha", "juniper_junos")
        assert _problems("IOS-XE", "sha", "juniper_junos", job.model_copy(update={
            "status": MigrationJobStatus.partial,
        }))

    def test_a_long_hash_doubted(self) -> None:
        doubted = _job("IOS-XE", "sha", "aruba_aoscx")
        assert _problems("IOS-XE", LONG, "aruba_aoscx", doubted)

    def test_a_lack_left_unsaid(self) -> None:
        job = _job("IOS-XE", "sha", "vyos")
        rendered = "\n".join(ln for ln in job.rendered.splitlines() if "review:" not in ln)
        assert _problems("IOS-XE", "sha", "vyos", job.model_copy(update={"rendered": rendered}))

    def test_a_key_on_a_target_that_writes_no_user(self) -> None:
        job = _job("IOS-XE", "sha", "cisco_iosxr")
        assert _problems("IOS-XE", "sha", "cisco_iosxr", job.model_copy(update={
            "rendered": (job.rendered or "") + f"\n! {PRIV_KEY}\n",
        }))

    def test_the_products_table_emptied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_usm_keys, "_PLATFORM_EXTENSION", {})
        for source, target in (
            ("IOS-XE", "fortigate_cli"), ("IOS-XE", "arista_eos"), ("Arista EOS", "cisco_iosxe_cli"),
        ):
            assert _problems(source, "sha", target, _job(source, "sha", target)), (source, target)
