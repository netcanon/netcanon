"""An SNMPv3 user whose privacy key names no cipher.

NX-OS prints a user's privacy key as ``priv <key>`` with no cipher as
often as ``priv aes-128 <key>``, and which cipher the bare form is the
text does not say: the default moved from DES to AES-128 ("New users
(Release 10.1(1) and later) are default configured with AES-128
protocol", Cisco, Nexus 9000 System Management Configuration Guide), and
a printout need not say which release wrote it.  The parser reads such a
user with its key and no privacy protocol.

Onto another platform the user used to be written with no privacy at
all -- the key dropped and the user's traffic in the clear -- or, on Dell
OS10, with AES, in jobs that said ``completed``.  Neither is the user the
source holds.  So onto every other platform a comment line takes its
place and the job is partial; onto NX-OS it is written as it stands.

The output is read as TEXT here (a line that names the user and is not
a comment is the user written), and with the target's own parser.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

AUTH_KEY = "fakeAuthPass"
PRIV_KEY = "fakePrivPass"

#: An NX-OS user whose ``priv`` names no cipher, its keys passphrases
#: (no ``localizedkey``), which NX-OS localises itself.
NXOS = f"""\
hostname r1
snmp-server user fakeUser network-operator auth sha {AUTH_KEY} priv {PRIV_KEY}
"""

#: The same user with its cipher named: nothing is said of it here.
NXOS_NAMED = NXOS.replace(f"priv {PRIV_KEY}", f"priv aes-128 {PRIV_KEY}")

#: The public codecs that write no SNMPv3 user at all: their jobs are
#: partial for every v3 user, and say so of the users as a whole.
WRITE_NO_USER = frozenset({"cisco_iosxe", "cisco_iosxr", "opnsense"})

#: What opens a comment in each target's text, typed by hand.
COMMENT: dict[str, tuple[str, ...]] = {
    "arista_eos": ("!",), "aruba_aoscx": ("!",), "aruba_aoss": (";",),
    "cisco_iosxe": ("<!--",), "cisco_iosxe_cli": ("!",), "cisco_iosxr": ("!",),
    "cisco_nxos": ("!",), "dell_os10": ("!",), "fortigate_cli": ("#",),
    "juniper_junos": ("#",), "mikrotik_routeros": ("#",), "opnsense": ("<!--",),
    "vyos": ("/*", "//"),
}


def _job(text: str, target: str) -> Any:
    return run_plan(get_codec("cisco_nxos"), get_codec(target), text)


def _written(target: str, text: str) -> list[str]:
    """The lines of *text* that name the user and are not comments."""
    return [
        ln.strip() for ln in text.splitlines()
        if "fakeUser" in ln and not ln.strip().startswith(COMMENT[target])
    ]


def _read_back(target: str, text: str) -> list[Any]:
    snmp = get_codec(target).parse(text).snmp if text.strip() else None
    return [u for u in (snmp.v3_users if snmp else []) if u.name == "fakeUser"]


def _problems(target: str, job: Any) -> list[str]:
    """What is wrong with *job*, a sentence each."""
    text = job.rendered or ""
    said = [
        ln.strip() for ln in text.splitlines()
        if "fakeUser" in ln and "review:" in ln
    ]
    warned = [w for w in job.warnings if "fakeUser" in w]
    problems: list[str] = []
    if target == "cisco_nxos":
        users = _read_back(target, text)
        if [(u.priv_protocol, u.priv_passphrase) for u in users] != [("", PRIV_KEY)]:
            problems.append(f"it is read back as {users}")
        if not any(f"priv {PRIV_KEY}" in ln for ln in _written(target, text)):
            problems.append("its bare priv line is not in the output")
        if said or warned:
            problems.append(f"something is said of it: {said} {warned}")
        if job.status is not MigrationJobStatus.completed:
            problems.append(f"the job is {job.status.value}")
        return problems
    if _written(target, text):
        problems.append(f"the user is written: {_written(target, text)}")
    if _read_back(target, text):
        problems.append("the target's parser reads the user back")
    if PRIV_KEY in text or AUTH_KEY in text:
        problems.append("a key of the user is in the output")
    if job.status is not MigrationJobStatus.partial:
        problems.append(f"the job is {job.status.value}")
    if not warned and target not in WRITE_NO_USER:
        problems.append("the job says nothing of the user")
    return problems


def test_the_parser_reads_no_cipher_for_a_bare_priv() -> None:
    users = get_codec("cisco_nxos").parse(NXOS).snmp.v3_users
    assert [(u.name, u.priv_protocol, u.priv_passphrase) for u in users] == [
        ("fakeUser", "", PRIV_KEY),
    ]


def test_every_public_codec_has_a_comment_marker() -> None:
    assert set(COMMENT) == set(list_public_codecs())


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_privacy_key_with_no_cipher_is_written_only_onto_its_platform(
    target: str,
) -> None:
    assert _problems(target, _job(NXOS, target)) == []


@pytest.mark.parametrize("target", sorted(
    {"arista_eos", "aruba_aoss", "cisco_iosxe_cli", "dell_os10",
     "fortigate_cli", "juniper_junos", "mikrotik_routeros"},
))
def test_one_line_says_it_where_the_target_writes_users(target: str) -> None:
    text = _job(NXOS, target).rendered or ""
    said = [ln for ln in text.splitlines() if "fakeUser" in ln and "review:" in ln]
    assert len(said) == 1, said
    assert "no privacy protocol" in said[0], said


@pytest.mark.parametrize("target", sorted(
    {"arista_eos", "aruba_aoss", "cisco_iosxe_cli", "dell_os10",
     "fortigate_cli", "juniper_junos", "mikrotik_routeros"},
))
def test_a_user_that_names_its_cipher_is_not_said(target: str) -> None:
    job = _job(NXOS_NAMED, target)
    text = job.rendered or ""
    assert not [ln for ln in text.splitlines() if "no privacy protocol" in ln]
    assert _written(target, text), text


class TestTheChecks:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_a_user_written_with_no_privacy(self) -> None:
        job = _job(NXOS, "arista_eos")
        rendered = (job.rendered or "") + (
            f"snmp-server user fakeUser network-operator v3 auth sha {AUTH_KEY}\n"
        )
        assert _problems("arista_eos", job.model_copy(update={
            "rendered": rendered, "status": MigrationJobStatus.completed,
        }))

    def test_a_user_written_with_another_cipher(self) -> None:
        job = _job(NXOS, "dell_os10")
        rendered = (job.rendered or "") + (
            f"snmp-server user fakeUser network-operator 3 auth sha "
            f"{AUTH_KEY} priv aes {PRIV_KEY}\n"
        )
        assert _problems("dell_os10", job.model_copy(update={"rendered": rendered}))

    def test_a_job_that_says_nothing(self) -> None:
        job = _job(NXOS, "juniper_junos")
        assert _problems("juniper_junos", job.model_copy(update={
            "warnings": [], "status": MigrationJobStatus.completed,
        }))

    def test_nxos_that_loses_the_bare_priv(self) -> None:
        job = _job(NXOS, "cisco_nxos")
        rendered = (job.rendered or "").replace(f" priv {PRIV_KEY}", "")
        assert _problems("cisco_nxos", job.model_copy(update={"rendered": rendered}))
