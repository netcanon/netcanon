"""An EOS ``username <name> ssh-key <key>`` line is no account.

EOS prints a user's SSH key on a ``username`` line of its own:
``ssh-key`` after EOS 4.20.10 and ``sshkey`` before.  That is the
version test of the arista.eos collection's ``eos_user`` module, which
writes each setting of a user as a ``username <name> <setting>``
command.  The parser's pattern stopped after its optional groups, so
such a line was taken for an account with no password: a second record
of the main line's name, or an account with no line of its own.  Every
target then wrote a review line saying that no password was read for
it, and four of them wrote it beside the account they had written with
its secret.  The tree holds no key, so the line is now read by nothing
and is a ``username`` row, as it is on NX-OS and OS10.

Each form below is typed by hand with the records it makes, and the
committed EOS inputs are read by a reader of the test's own.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs.arista_eos import parse as eos_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_EOS = get_codec("arista_eos")
_REAL = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "arista_eos"

MAIN = "username admin privilege 15 role network-admin secret sha512 $6$fake$hash\n"
ADMIN = ("admin", 15, "network-admin", "arista:sha512:$6$fake$hash")

#: (the lines after ``hostname sw1``, the records as (name, privilege,
#: role, hash), the rows).
FORMS = [
    (MAIN, [ADMIN], []),
    (MAIN + "username admin ssh-key ssh-ed25519 AAAAfakeKey admin@host\n", [ADMIN], ["username"]),
    (MAIN + "username admin sshkey ssh-rsa AAAAfakeKey\n", [ADMIN], ["username"]),
    ("username keyonly ssh-key ssh-rsa AAAAfakeKey2\n", [], ["username"]),
    (
        "username keyonly nopassword\nusername keyonly ssh-key ssh-rsa AAAAfakeKey2\n",
        [("keyonly", 1, "", "")], ["username"],
    ),
    ("username admin secret 5 $1$fake$hash\n", [("admin", 1, "", "arista:5:$1$fake$hash")], []),
    (
        "username admin privilege 15 role network-admin nopassword\n",
        [("admin", 15, "network-admin", "")], [],
    ),
    (MAIN.replace("\n", " \r\n"), [ADMIN], []),
    # A tail the pattern does not read is no account either.
    (MAIN.replace("\n", " extra\n"), [], ["username"]),
]


def _check(lines: str, records: list[tuple], rows: list[str]) -> None:
    tree = _EOS.parse("hostname sw1\n" + lines)
    assert [
        (u.name, u.privilege_level, u.role, u.hashed_password) for u in tree.local_users
    ] == records
    assert tree.dropped_tier3_sections == rows


@pytest.mark.parametrize(("lines", "records", "rows"), FORMS, ids=[f[0][:60] for f in FORMS])
def test_each_form_makes_the_records_typed_beside_it(lines, records, rows) -> None:
    _check(lines, records, rows)


#: The pattern as it was: it stopped after its optional groups.
_AS_IT_WAS = re.compile(
    eos_parse._USERNAME_RE.pattern.removesuffix(r"[^\S\n]*$"),
    eos_parse._USERNAME_RE.flags,
)


def test_the_check_fails_for_a_parser_that_takes_a_key_line(monkeypatch) -> None:
    assert _AS_IT_WAS.pattern != eos_parse._USERNAME_RE.pattern
    monkeypatch.setattr(eos_parse, "_USERNAME_RE", _AS_IT_WAS)
    with pytest.raises(AssertionError):
        _check(*FORMS[1])
    with pytest.raises(AssertionError):
        _check(*FORMS[3])


KEYS = MAIN + (
    "username admin ssh-key ssh-ed25519 AAAAfakeKey admin@host\n"
    "username keyonly ssh-key ssh-rsa AAAAfakeKey2 keyonly@host\n"
)


@pytest.mark.parametrize("target", list_public_codecs())
def test_no_target_is_given_an_account_of_a_key_line(target: str) -> None:
    """No target writes the account a key line is not, nor says that no
    password was read for the account its main line holds."""
    job = run_plan_with_checked_names(
        _EOS, get_codec(target), "hostname sw1\n" + KEYS, port_rename_map={},
    )
    assert job.rendered, job.error
    said = [job.rendered, *job.warnings]
    assert not any(re.search(r"\bkeyonly\b", text) for text in said)
    assert not any("no password for this account was read" in text for text in said)


#: What the main line of an account may say after its name: a reader of
#: the test's own, from the forms the EOS parser documents.
_MAIN_TAIL = re.compile(
    r"(?: privilege \d+)?(?: role \S+)?(?: nopassword| secret \S+ \S+)?",
)


def _accounts_by_hand(text: str) -> list[str]:
    names = []
    for line in text.splitlines():
        words = line.split(" ", 2)
        if line.startswith("username ") and len(words) > 1:
            tail = " " + words[2].rstrip() if len(words) == 3 else ""
            if _MAIN_TAIL.fullmatch(tail):
                names.append(words[1])
    return names


def test_every_committed_input_has_the_accounts_its_main_lines_state() -> None:
    inputs = sorted(_REAL.glob("*.txt"))
    assert inputs
    accounts = 0
    for path in inputs:
        text = path.read_text(encoding="utf-8", errors="replace")
        expected = _accounts_by_hand(text)
        assert [u.name for u in _EOS.parse(text).local_users] == expected, path.name
        accounts += len(expected)
    assert accounts
