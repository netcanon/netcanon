"""An AOS-S account printed as ``encrypted-password`` is the switch's own.

With ``encrypt-credentials`` on, an ArubaOS-Switch prints its manager
and operator accounts as ``encrypted-password <role> user-name <name>
<ciphertext>`` (HPE Access Security Guide, AOS-S 16.05, "Configuring
Username and Password Security", Tables 3-5).  The ciphertext is AES-256
under the switch's key: HPE's default key, "common to all networking
devices", or a pre-shared key that "must be identical" on the
destination and is "not visible in any file transfers" (the same guide,
"Encrypting credentials in the configuration file").

The parser did not read the line.  Both accounts were left out of every
translation, said only as "a line in column 0 that begins with no
command this parser knows".  It now reads each as the role's account,
with the ciphertext behind a tag of its own (``aoss_encrypted:``).  AOS-S
writes it back as it was, under a review line that names the key, and
every other target refuses it: the account is a review line, and the
ciphertext is in no line of the output.
"""

from __future__ import annotations

import json
import logging
import re

import pytest

from netcanon.migration._user_secrets import (
    _TARGET_ACCEPTS,
    AOSS_ENCRYPTED,
    classify_hash,
    is_migratable,
)
from netcanon.migration.canonical.intent import CanonicalLocalUser
from netcanon.migration.codecs.aruba_aoss import parse as aoss_parse
from netcanon.migration.codecs.aruba_aoss.codec import ArubaAOSSCodec
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.tools.sanitize import _SubstitutionTable

pytestmark = pytest.mark.unit

#: Synthetic ciphertexts in the shape the switch prints (OpenSSL's
#: ``Salted__`` header in base64, then the body): no real secret.
_MANAGER = "U2FsdGVkX1fakeCiphertext0001+ab/cd="
_OPERATOR = "U2FsdGVkX1fakeCiphertext0002+ef/gh="

#: Every codec that renders local users (as in
#: ``tests/unit/migration/test_secret_fail_open.py``).
_USER_RENDERING_TARGETS = (
    "arista_eos", "aruba_aoss", "aruba_aoscx", "cisco_iosxe_cli", "cisco_iosxr",
    "cisco_nxos", "dell_os10", "fortigate_cli", "juniper_junos",
    "mikrotik_routeros", "opnsense", "vyos",
)

_COMMENT_MARKERS = ("!", "#", ";", "/*", "//", "<!--")


def _parse(*lines: str):
    return ArubaAOSSCodec().parse('hostname "sw"\n' + "\n".join(lines) + "\n")


def _users(tree) -> list[tuple[str, int, str, str]]:
    return [(u.name, u.privilege_level, u.hashed_password, u.role) for u in tree.local_users]


def _printed() -> str:
    """A config as a switch with ``include-credentials`` and
    ``encrypt-credentials`` on prints it."""
    return (
        'hostname "sw"\n'
        "include-credentials\n"
        "encrypt-credentials\n"
        f'encrypted-password manager user-name "zqboss" "{_MANAGER}"\n'
        f'encrypted-password operator user-name "zqview" "{_OPERATOR}"\n'
        "vlan 1\n"
        '   name "DEFAULT_VLAN"\n'
        "   untagged 1-4\n"
        "   ip address 192.0.2.10 255.255.255.0\n"
        "   exit\n"
    )


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lines", "user"),
    [
        # As the switch prints it.
        ((f'encrypted-password manager user-name "zqboss" "{_MANAGER}"',),
         ("zqboss", 15, f"{AOSS_ENCRYPTED}:{_MANAGER}", "manager")),
        # As HPE types it in its example: no user name, no quotes.
        ((f"encrypted-password manager {_MANAGER}",),
         ("manager", 15, f"{AOSS_ENCRYPTED}:{_MANAGER}", "manager")),
        ((f"encrypted-password operator user-name zqview {_OPERATOR}",),
         ("zqview", 1, f"{AOSS_ENCRYPTED}:{_OPERATOR}", "operator")),
        # A terminal wrapped the ciphertext onto the next line.
        (('encrypted-password manager user-name "zqboss"', f'   "{_MANAGER}"'),
         ("zqboss", 15, f"{AOSS_ENCRYPTED}:{_MANAGER}", "manager")),
    ],
)
def test_each_form_is_the_roles_account(lines: tuple[str, ...], user) -> None:
    tree = _parse(*lines)
    assert _users(tree) == [user]
    assert tree.dropped_tier3_sections == []


def test_the_ciphertext_is_classified_as_the_switchs_own() -> None:
    hashed = _users(_parse(f'encrypted-password manager user-name "a" "{_MANAGER}"'))[0][2]
    assert classify_hash(hashed) == (AOSS_ENCRYPTED, _MANAGER)


def test_either_kind_of_line_sets_the_one_account_of_a_role() -> None:
    """The last line of a role is the switch's, whichever kind it is."""
    tree = _parse(
        'password manager user-name "old" sha1 "ab12"',
        f'encrypted-password manager user-name "zqboss" "{_MANAGER}"',
    )
    assert _users(tree) == [("zqboss", 15, f"{AOSS_ENCRYPTED}:{_MANAGER}", "manager")]
    tree = _parse(
        f'encrypted-password manager user-name "zqboss" "{_MANAGER}"',
        'password manager user-name "new" sha1 "ab12"',
    )
    assert _users(tree) == [("new", 15, "sha1:ab12", "manager")]


def test_a_line_with_no_ciphertext_holds_no_secret() -> None:
    tree = _parse('encrypted-password manager user-name "zqboss"')
    (name, _level, hashed, _role), = _users(tree)
    assert name == "zqboss"
    assert classify_hash(hashed)[1] == ""


def test_a_column_0_encrypted_line_ends_a_stanza() -> None:
    """A line the top reads ends a stanza whose indentation was lost."""
    tree = _parse("vlan 2", 'name "two"', f"encrypted-password manager {_MANAGER}", "untagged 1")
    vlan = next(v for v in tree.vlans if v.id == 2)
    assert vlan.untagged_ports == []
    assert [u.role for u in tree.local_users] == ["manager"]


def test_the_parse_check_fails_without_the_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """Handed the parser as it was -- the line unread -- the account is
    gone and the line is a row: the checks above fail."""
    monkeypatch.setattr(aoss_parse, "_ENCRYPTED_PASSWORD_LINE_RE", re.compile(r"(?!)"))
    tree = _parse(f'encrypted-password manager user-name "zqboss" "{_MANAGER}"')
    assert _users(tree) == []
    assert tree.dropped_tier3_sections != []


# ---------------------------------------------------------------------------
# The policy: AOS-S's alone
# ---------------------------------------------------------------------------


def test_only_aos_s_takes_the_ciphertext() -> None:
    hashed = f"{AOSS_ENCRYPTED}:{_MANAGER}"
    takes = sorted(target for target in _TARGET_ACCEPTS if is_migratable(hashed, target))
    assert takes == ["aruba_aoss"]


# ---------------------------------------------------------------------------
# The output of every target
# ---------------------------------------------------------------------------


def _translated(target: str) -> tuple[str, list[str]]:
    from netcanon.services.migration_pipeline import run_plan

    job = run_plan(ArubaAOSSCodec(), get_codec(target), _printed())
    assert job.rendered, (target, job.status, job.error)
    return job.rendered, [str(w) for w in job.warnings or []]


@pytest.mark.parametrize("target", [t for t in _USER_RENDERING_TARGETS if t != "aruba_aoss"])
def test_no_other_target_writes_the_ciphertext_or_the_account(target: str) -> None:
    out, warnings = _translated(target)
    assert "fakeCiphertext" not in out
    for name in ("zqboss", "zqview"):
        written = [
            line for line in out.splitlines()
            if name in line and not line.lstrip().startswith(_COMMENT_MARKERS)
        ]
        assert written == [], (target, written)
        assert any(name in line and "review" in line for line in out.splitlines()), (target, name)
        assert any(f'"{name}"' in w for w in warnings), (target, name)
    assert not any("fakeCiphertext" in w for w in warnings)


def test_aos_s_writes_it_back_under_a_line_that_names_the_key() -> None:
    out, warnings = _translated("aruba_aoss")
    lines = out.splitlines()
    manager = f'encrypted-password manager user-name "zqboss" "{_MANAGER}"'
    operator = f'encrypted-password operator user-name "zqview" "{_OPERATOR}"'
    assert manager in lines and operator in lines
    review = [line for line in lines if line.startswith("; review: a hashed password line")]
    assert len(review) == 1
    assert lines.index(review[0]) < lines.index(manager)
    assert "(encrypted)" in review[0] and "pre-shared key" in review[0]
    assert "fakeCiphertext" not in review[0]
    said = [w for w in warnings if "hashed password" in w]
    assert len(said) == 1 and "pre-shared key" in said[0]
    assert "fakeCiphertext" not in said[0]
    # And read back, it is the same two accounts.
    again = ArubaAOSSCodec().parse(out)
    assert _users(again) == [
        ("zqboss", 15, f"{AOSS_ENCRYPTED}:{_MANAGER}", "manager"),
        ("zqview", 1, f"{AOSS_ENCRYPTED}:{_OPERATOR}", "operator"),
    ]


def _leaks(target: str, caplog: pytest.LogCaptureFixture) -> list[str]:
    """Where the ciphertext is in a job onto *target*, other than the
    AOS-S account lines of its ``rendered`` output: the rest of the
    job's answer (warnings, review rows, errors), the log, and every
    other line of the output.  The ciphertext is as good as the
    password under HPE's default key, so it is held like one."""
    from netcanon.services.migration_pipeline import run_plan

    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        job = run_plan(ArubaAOSSCodec(), get_codec(target), _printed())
    answer = job.model_dump(mode="json")
    rendered = answer.pop("rendered") or ""
    found: list[str] = []
    for role, secret in (("manager", _MANAGER), ("operator", _OPERATOR)):
        # A piece of it is enough: no answer holds part of a secret.
        piece = secret[10:28]
        if piece in json.dumps(answer):
            found.append(f"{role}: in the job's answer")
        if piece in caplog.text:
            found.append(f"{role}: in the log")
        holding = [line for line in rendered.splitlines() if piece in line]
        mine = f'encrypted-password {role} user-name "zq'
        allowed = 1 if target == "aruba_aoss" else 0
        if len(holding) != allowed or not all(line.startswith(mine) for line in holding):
            found.append(f"{role}: on {len(holding)} line(s) of the output")
    return found


@pytest.mark.parametrize("target", list_public_codecs())
def test_the_ciphertext_is_only_on_the_aos_s_account_line(
    target: str, caplog: pytest.LogCaptureFixture,
) -> None:
    assert _leaks(target, caplog) == []


def test_the_leak_check_finds_a_ciphertext_in_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """Handed a renderer that puts the account line into its warning,
    the check above fails."""
    from netcanon.migration.codecs.aruba_aoss import accounts

    monkeypatch.setattr(accounts, "setting_warning", lambda given: given[0].line)
    assert _leaks("aruba_aoss", caplog) == ["manager: in the job's answer"]


def test_a_hashed_line_with_no_ciphertext_says_nothing_of_a_key() -> None:
    """The key is named only where an encrypted line is written."""
    from netcanon.migration.codecs.aruba_aoss.accounts import account_lines

    lines = account_lines([
        CanonicalLocalUser(name="boss", privilege_level=15, hashed_password="sha1:ab12", role="manager"),
    ])
    assert lines[0].startswith("; review: a hashed password line (sha1)")
    assert "pre-shared" not in lines[0]


# ---------------------------------------------------------------------------
# The sanitiser
# ---------------------------------------------------------------------------


def test_a_sanitised_ciphertext_is_still_the_switchs_own() -> None:
    fake = _SubstitutionTable().redact_hash(f"{AOSS_ENCRYPTED}:{_MANAGER}")
    assert fake.startswith(f"{AOSS_ENCRYPTED}:")
    assert "fakeCiphertext" not in fake
    assert classify_hash(fake)[0] == AOSS_ENCRYPTED


def test_the_setting_is_a_row_that_names_it() -> None:
    """The ``encrypt-credentials`` line is said by name: the switch that
    loads the accounts needs the key it stands for."""
    rows = ArubaAOSSCodec().parse(_printed()).dropped_tier3_sections
    assert "encrypt-credentials" in rows
    assert [row for row in rows if "no command" in row] == []


def test_a_row_for_the_setting_shows_no_key() -> None:
    """HPE says the switch does not print its pre-shared key; were a
    pasted line to hold one, the row names the setting and not the key."""
    rows = _parse('encrypt-credentials pre-shared-key plaintext "zqKeyNotShown01"').dropped_tier3_sections
    assert "encrypt-credentials" in rows
    assert [row for row in rows if "zqKeyNotShown01" in row] == []
