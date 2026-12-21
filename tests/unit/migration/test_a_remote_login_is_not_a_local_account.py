"""An account whose login a remote server checks is no local account.

FortiOS states such an administrator with ``set remote-auth enable`` and
``set remote-group``, and a password on it is a backup, for when the
server cannot be reached.  The parser read the password and nothing of
the rest, so a job from one FortiGate to another wrote a plain local
administrator whose password was the backup one, said ``completed`` and
said nothing of it.

The tree now says it (``CanonicalLocalUser.remote_login``), and no target
is written the account: a review line stands in its place, on a FortiGate
with the admin's own lines below it as comments, and the job is
``partial`` with one warning an account
(:mod:`netcanon.migration._logins`).

Each output is read by a reader typed by hand for its target
(``_accounts`` of ``test_an_account_with_no_password.py``), by the
target's own parser and in the job's warnings, and the check is handed
each defect it is for (:class:`TestTheCheckFails`).  The FortiGate's
comment lines are held to what they are for: with the ``#`` taken off
them they are the source's admin, without its password.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest

import netcanon.migration.codecs  # noqa: F401  (registers the codecs)
from netcanon.migration._logins import REMOTE_LOGIN
from netcanon.migration._user_secrets import empty_hash_warnings, is_migratable
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalLocalUser,
    CanonicalRemoteLogin,
)
from netcanon.migration.canonical.local_user_names import translate_local_user_names
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.codecs.aruba_aoss.test_one_account_per_role import _captures
from tests.unit.migration.test_an_account_with_no_password import _accounts, _comments
from tests.unit.migration.test_secret_fail_open import (
    _USER_RENDERING_TARGETS,
    _outside_comments,
)

pytestmark = pytest.mark.unit

#: A backup password as FortiOS prints one: not a real blob.
BACKUP = "ENC fakeBackupBlob=="

#: A tree of such an administrator, stored by the code as it was before
#: the field (dev main ``e39bf3a2``).
STORED = (
    Path(__file__).resolve().parents[2]
    / "fixtures" / "stored_trees" / "fortigate_remote_admin_e39bf3a2.json"
)

SERVERS = """config user radius
    edit "rad1"
        set server "10.0.0.5"
    next
    edit "rad2"
        set server "10.0.0.6"
    next
end
config user ldap
    edit "ldap1"
        set server "10.0.0.7"
    next
end
config user tacacs+
    edit "tac1"
        set server "10.0.0.8"
    next
end
config user local
    edit "bob"
        set type password
    next
end
config user group
    edit "net-admins"
        set member "rad1" "rad2"
    next
    edit "dir-admins"
        set member "ldap1"
    next
    edit "tac-admins"
        set member "tac1"
    next
    edit "both-admins"
        set member "rad1" "ldap1"
    next
    edit "some-admins"
        set member "rad1" "bob"
    next
    edit "no-admins"
    next
end
"""


def _admin(name: str, *lines: str) -> str:
    """``config system admin`` with the one administrator *name*."""
    body = "".join(f"        {line}\n" for line in lines)
    return f'config system admin\n    edit "{name}"\n{body}    next\nend\n'


def _config(name: str, *lines: str) -> str:
    # The groups and their servers after the admins, as FortiOS prints them.
    return 'config system global\n    set hostname "fw1"\nend\n' + _admin(name, *lines) + SERVERS


REMOTE = ("set remote-auth enable", 'set accprofile "super_admin"')

#: How FortiOS states a remote administrator: the lines, and what the
#: tree holds of the login (typed by hand).
FORMS: dict[str, tuple[tuple[str, ...], CanonicalRemoteLogin]] = {
    "a backup password": (
        (*REMOTE, 'set remote-group "net-admins"', f"set password {BACKUP}"),
        CanonicalRemoteLogin(group="net-admins", server_kind="radius"),
    ),
    "no password": (
        (*REMOTE, 'set remote-group "dir-admins"'),
        CanonicalRemoteLogin(group="dir-admins", server_kind="ldap"),
    ),
    "any member of the group": (
        (*REMOTE, "set wildcard enable", 'set remote-group "tac-admins"'),
        CanonicalRemoteLogin(group="tac-admins", any_member=True, server_kind="tacacs+"),
    ),
    "a group of two kinds": (
        (*REMOTE, 'set remote-group "both-admins"', f"set password {BACKUP}"),
        CanonicalRemoteLogin(group="both-admins"),
    ),
    "a group with a local user in it": (
        (*REMOTE, 'set remote-group "some-admins"', f"set password {BACKUP}"),
        CanonicalRemoteLogin(group="some-admins"),
    ),
    "a group with no member": (
        (*REMOTE, 'set remote-group "no-admins"', f"set password {BACKUP}"),
        CanonicalRemoteLogin(group="no-admins"),
    ),
    "a group the config does not define": (
        (*REMOTE, 'set remote-group "gone"', f"set password {BACKUP}"),
        CanonicalRemoteLogin(group="gone"),
    ),
    "no group": (
        (*REMOTE, f"set password {BACKUP}"),
        CanonicalRemoteLogin(),
    ),
}


def wrong(target: str, text: str, warnings: list[str], name: str) -> list[str]:
    """What is wrong with *text* and *warnings* for the account *name*,
    whose login a remote server checks.

    A synthetic name (``zq...``) is not otherwise in the output, nor is
    any password: for one of those a line outside a comment that names
    it is wrong too, and so is a FortiOS secret anywhere."""
    said: list[str] = []
    written = _accounts(target, text, name)
    if name.startswith("zq"):
        written += [
            line for line in _outside_comments(text)
            if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", line) and line not in written
        ]
    if written:
        said.append(f"written as {written[:2]}")
    if name in {user.name for user in get_codec(target).parse(text).local_users}:
        said.append("the target's parser reads the account back")
    lines = [
        line for line in _comments(text)
        if f'"{name}"' in line and "review:" in line and "remote server" in line
    ]
    if len(lines) != 1:
        said.append(f"{len(lines)} review lines, not 1")
    told = [w for w in warnings if f'"{name}"' in w and "remote server" in w]
    if len(told) != 1:
        said.append(f"{len(told)} warnings, not 1")
    if any(f'"{name}"' in w and w not in told for w in warnings):
        said.append("another warning names it")
    if any("no password" in s for s in lines + told):
        said.append("said to have no password")
    if name.startswith("zq") and any("fakeBackupBlob" in s or "ENC" in s for s in [text, *warnings]):
        said.append("the backup password is in it")
    return said


def _job(target: str, text: str):
    return run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec(target), text, port_rename_map={},
    )


# --- what the parser reads -------------------------------------------------


@pytest.mark.parametrize("form", sorted(FORMS))
def test_the_login_is_read(form: str) -> None:
    lines, login = FORMS[form]
    (user,) = get_codec("fortigate_cli").parse(_config("zqremote", *lines)).local_users
    assert user.remote_login == login
    assert (user.name, user.role, user.privilege_level) == ("zqremote", "super_admin", 15)
    assert user.hashed_password == (f"fortios:{BACKUP}" if f"set password {BACKUP}" in lines else "")


@pytest.mark.parametrize(
    "lines",
    [
        (),
        ("set remote-auth disable",),
        ("set remote-auth disable", 'set remote-group ""', "set wildcard disable"),
        # A group with no `remote-auth enable` changes nobody's login.
        ('set remote-group "net-admins"',),
    ],
)
def test_a_local_admin_is_a_local_one(lines: tuple[str, ...]) -> None:
    text = _config("zqlocal", 'set accprofile "super_admin"', *lines, f"set password {BACKUP}")
    (user,) = get_codec("fortigate_cli").parse(text).local_users
    assert user.remote_login is None
    job = _job("fortigate_cli", text)
    assert _accounts("fortigate_cli", job.rendered, "zqlocal")
    assert f"set password {BACKUP}" in job.rendered
    assert not any("remote server" in w for w in job.warnings)
    assert REMOTE_LOGIN not in {u.path for u in job.validation.unsupported_paths}


def test_a_server_name_two_kinds_share_is_said_as_neither() -> None:
    """A group's member is a name, and one name can be a RADIUS server
    and an LDAP one."""
    text = _config("zqremote", *REMOTE, 'set remote-group "net-admins"') + (
        'config user ldap\n    edit "rad2"\n        set server "10.0.0.9"\n    next\nend\n'
    )
    (user,) = get_codec("fortigate_cli").parse(text).local_users
    assert user.remote_login == CanonicalRemoteLogin(group="net-admins")


def test_a_tree_stored_before_the_field_loads_with_none() -> None:
    """The stored tree does not say it, so nothing here can: the account
    is what it was, a local one."""
    data = json.loads(STORED.read_text(encoding="utf-8"))
    assert ["remote_login" in user for user in data["local_users"]] == [False]
    tree = CanonicalIntent.model_validate(data)
    assert [(user.name, user.remote_login) for user in tree.local_users] == [("zqremote", None)]
    assert _accounts("fortigate_cli", get_codec("fortigate_cli").render(tree), "zqremote")


# --- what no target is written ---------------------------------------------


@pytest.mark.parametrize("form", sorted(FORMS))
@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_no_target_is_written_the_account(target: str, form: str) -> None:
    lines, login = FORMS[form]
    job = _job(target, _config("zqremote", *lines))
    assert wrong(target, job.rendered, job.warnings, "zqremote") == []
    assert job.status == MigrationJobStatus.partial
    assert REMOTE_LOGIN in {u.path for u in job.validation.unsupported_paths}
    told = [
        s for s in [*_comments(job.rendered), *job.warnings]
        if "zqremote" in s and "remote server" in s
    ]
    assert len(told) == 2
    backup = f"set password {BACKUP}" in lines
    kind = {"radius": "RADIUS", "ldap": "LDAP", "tacacs+": "TACACS+", "": ""}[login.server_kind]
    for sentence in told:
        assert ("is a backup" in sentence) is backup, sentence
        assert (f'"{login.group}"' in sentence) is bool(login.group), sentence
        assert (f"remote server ({kind})" in sentence) is bool(kind), sentence
        assert ("any member of" in sentence) is login.any_member, sentence


def test_every_committed_input_onto_every_target() -> None:
    """Every committed input that holds such an account, onto every codec
    that writes local users."""
    found: list[str] = []
    asked: Counter[str] = Counter()
    for source, label, path in _captures():
        raw = path.read_text(encoding="utf-8")
        try:
            users = get_codec(source).parse(raw).local_users
        except Exception:  # an input the parser refuses
            continue
        names = {user.name for user in users if user.remote_login is not None}
        for target in _USER_RENDERING_TARGETS if names else ():
            job = run_plan_with_checked_names(
                get_codec(source), get_codec(target), raw, port_rename_map={},
            )
            assert job.rendered is not None
            asked[source] += len(names)
            found += [
                f"{label} -> {target}: {said}" for name in sorted(names)
                for said in wrong(target, job.rendered, job.warnings, name)
            ]
            if job.status != MigrationJobStatus.partial:
                found.append(f"{label} -> {target}: {job.status.value}")
    assert found == []
    # The two administrators of one FortiOS input.
    assert asked == {"fortigate_cli": 2 * len(_USER_RENDERING_TARGETS)}


#: Secrets of three kinds, one of which each target takes.
_TAKEN = ("Typed-pw1", "$6$s$h", "$2y$10$" + "a" * 53)


@pytest.mark.parametrize("vendor", ["", "fortigate"])
@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_a_password_the_target_takes_changes_nothing(target: str, vendor: str) -> None:
    """A FortiOS blob is refused by most targets for itself.  A password
    the target would have written is the case that shows the login is
    asked for first; the local account beside it is written."""
    secret = next(s for s in _TAKEN if is_migratable(s, target))
    tree = CanonicalIntent(
        hostname="sw1", source_vendor=vendor,
        local_users=[
            CanonicalLocalUser(
                name="zqremote", privilege_level=15, hashed_password=secret,
                remote_login=CanonicalRemoteLogin(group="g1"),
            ),
            CanonicalLocalUser(name="zqlocal", privilege_level=15, hashed_password=secret),
        ],
    )
    codec = get_codec(target)
    text = codec.render(tree)
    assert wrong(target, text, codec.render_warnings(tree), "zqremote") == []
    assert _accounts(target, text, "zqlocal")
    assert [u.name for u in codec.parse(text).local_users] == ["zqlocal"]


def test_every_codec_says_the_path_is_not_written() -> None:
    for name in list_public_codecs():
        declared = {u.path for u in get_codec(name).capabilities.unsupported}
        assert REMOTE_LOGIN in declared, name


# --- the lines a FortiGate is given ------------------------------------------


def _own_lines(text: str) -> list[str]:
    """The comment lines of *text* that are statements, uncommented."""
    return [
        line.strip()[1:].strip() for line in text.splitlines()
        if line.strip().startswith("#") and "review:" not in line
        and re.match(r"(?:edit|set|next)\b", line.strip()[1:].strip())
    ]


@pytest.mark.parametrize("form", sorted(FORMS))
def test_a_fortigate_is_given_the_admins_own_lines_as_comments(form: str) -> None:
    """Uncommented they are the source's admin, with no password."""
    lines, login = FORMS[form]
    text = _job("fortigate_cli", _config("zqremote", *lines)).rendered
    own = _own_lines(text)
    assert own[0] == 'edit "zqremote"' and own[-1] == "next"
    assert set(own[1:-1]) == {line for line in lines if not line.startswith("set password")}
    again = "config system admin\n" + "\n".join(own) + "\nend\n" + SERVERS
    (user,) = get_codec("fortigate_cli").parse(again).local_users
    assert user == CanonicalLocalUser(
        name="zqremote", privilege_level=15, role="super_admin", remote_login=login,
    )


def test_an_admin_beside_it_is_written_whole() -> None:
    """The comment ends where it ends: the next admin is read back."""
    text = _config("zqremote", *FORMS["a backup password"][0]).replace(
        "config system admin\n",
        'config system admin\n    edit "zqfirst"\n        set accprofile "super_admin"\n'
        f"        set password {BACKUP}\n    next\n",
    ).replace(
        "    next\nend\nconfig user radius",
        '    next\n    edit "zqlast"\n        set accprofile "super_admin"\n'
        f"        set password {BACKUP}\n    next\nend\nconfig user radius",
    )
    out = _job("fortigate_cli", text).rendered
    assert [u.name for u in get_codec("fortigate_cli").parse(out).local_users] == [
        "zqfirst", "zqlast",
    ]


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
@pytest.mark.parametrize("group", ['a"b', "it's", "a\\", "--> <user>", "*/ x", "a # b"])
def test_a_group_name_ends_no_comment(target: str, group: str) -> None:
    """A group's name is free text, and each target's comment ends its
    own way; the account after it is still read back."""
    secret = next(s for s in _TAKEN if is_migratable(s, target))
    tree = CanonicalIntent(hostname="sw1", local_users=[
        CanonicalLocalUser(
            name="zqremote", privilege_level=15, hashed_password=secret,
            remote_login=CanonicalRemoteLogin(group=group),
        ),
        CanonicalLocalUser(name="zqlocal", privilege_level=15, hashed_password=secret),
    ])
    codec = get_codec(target)
    assert [u.name for u in codec.parse(codec.render(tree)).local_users] == ["zqlocal"]


# --- a rename that makes one account of two ----------------------------------


@pytest.mark.parametrize("remote_first", [True, False])
@pytest.mark.parametrize("backup", ["", "fortios:ENC fakeBackupBlob=="])
def test_a_merge_makes_no_local_account_of_a_backup(remote_first: bool, backup: str) -> None:
    """The first password wins, with the login it belongs to: a local
    account with a password stays a local one, and a backup password is
    never the password of an account that is not remote."""
    remote = CanonicalLocalUser(
        name="a", hashed_password=backup, remote_login=CanonicalRemoteLogin(group="g"),
    )
    local = CanonicalLocalUser(name="b", hashed_password="fortios:ENC fakeLocalBlob==")
    tree = CanonicalIntent(local_users=[remote, local] if remote_first else [local, remote])
    translate_local_user_names(tree, {"a": "one", "b": "one"})
    (user,) = tree.local_users
    if user.hashed_password.endswith("fakeBackupBlob=="):
        assert user.remote_login is not None
    if not remote_first:
        assert user.hashed_password.endswith("fakeLocalBlob==")
        assert user.remote_login is None
    else:
        assert user.remote_login is not None


@pytest.mark.parametrize("backup", ["", "fortios:ENC fakeBackupBlob=="])
def test_a_merge_into_an_account_with_no_password(backup: str) -> None:
    """A local account that holds none, and a remote one: the account is
    the remote one, not a local one with the backup password."""
    tree = CanonicalIntent(local_users=[
        CanonicalLocalUser(name="b"),
        CanonicalLocalUser(
            name="a", hashed_password=backup, remote_login=CanonicalRemoteLogin(group="g"),
        ),
    ])
    translate_local_user_names(tree, {"a": "one", "b": "one"})
    (user,) = tree.local_users
    assert user.hashed_password == backup
    assert user.remote_login == CanonicalRemoteLogin(group="g")


# --- the settings of an administrator that nothing reads ---------------------


def _admin_rows(text: str) -> list[str]:
    return [
        row for row in get_codec("fortigate_cli").parse(text).dropped_tier3_sections
        if row.startswith("config system admin")
    ]


def test_the_settings_not_read_are_one_row_of_names() -> None:
    text = _config(
        "zqone", 'set accprofile "super_admin"', "set two-factor fortitoken",
        'set fortitoken "FTKFAKE0000000"', 'set email-to "ops@example.test"',
        'set schedule "zqworkhours"', "set guest-auth disable", 'set comments ""',
        'set vdom "root"', "set trusthost1 10.9.9.0 255.255.255.0", "set gui-theme jade",
        f"set password {BACKUP}",
    ).replace(
        "    next\nend\nconfig user radius",
        '    next\n    edit "zqtwo"\n        set two-factor email\n'
        '        set vdom "zqtenant"\n    next\nend\nconfig user radius',
    )
    assert _admin_rows(text) == [
        "config system admin: set two-factor (2), set schedule (1), set vdom (1), "
        "set fortitoken (1), set email-to (1) -- settings of an administrator that are "
        "not translated, each with how many administrators state it"
    ]


def test_an_admin_with_nothing_unread_has_no_row() -> None:
    assert _admin_rows(_config("zqone", *FORMS["a backup password"][0])) == []
    assert _admin_rows(_config(
        "zqone", 'set accprofile "super_admin"', "set two-factor disable", 'set vdom "root"',
        "set schedule ''", f"set password {BACKUP}",
    )) == []


def test_a_row_shows_no_text_the_config_made_up() -> None:
    (row,) = _admin_rows(_config(
        "zqone", "set Zq_made.up/setting 1", *(f"set zq{i} 1" for i in range(2000)),
    ))
    assert "made" not in row
    assert "a setting of another form (1), set zq0 (1), set zq1 (1) and 1998 more" in row
    assert len(row) < 300


# --- the check is not blind --------------------------------------------------


class TestTheCheckFails:
    """The check above is handed each defect it is for, and fails."""

    TARGET = "fortigate_cli"

    def _good(self) -> tuple[str, list[str]]:
        job = _job(self.TARGET, _config("zqremote", *FORMS["a backup password"][0]))
        return job.rendered, job.warnings

    def test_it_passes_the_good_output(self) -> None:
        text, warnings = self._good()
        assert wrong(self.TARGET, text, warnings, "zqremote") == []

    def test_a_live_account(self) -> None:
        """The admin written live, its group line and all."""
        text, warnings = self._good()
        live = re.sub(r"(?m)^    # (?=(?:edit|    set|next)\b)", "    ", text)
        assert live != text
        said = wrong(self.TARGET, live, warnings, "zqremote")
        assert any("written as" in s for s in said), said
        assert any("reads the account back" in s for s in said), said

    def test_a_plain_local_account_with_the_backup_password(self) -> None:
        """What the job wrote before the tree held the login."""
        text, warnings = self._good()
        text += _admin("zqremote", 'set accprofile "super_admin"', f"set password {BACKUP}")
        said = wrong(self.TARGET, text, warnings, "zqremote")
        assert any("written as" in s for s in said), said
        assert any("backup password is in it" in s for s in said), said

    def test_the_password_in_a_comment(self) -> None:
        text, warnings = self._good()
        said = wrong(self.TARGET, text + f"#  set password {BACKUP}\n", warnings, "zqremote")
        assert said == ["the backup password is in it"]

    def test_no_review_line_and_no_warning(self) -> None:
        text, _warnings = self._good()
        text = "\n".join(line for line in text.splitlines() if "review:" not in line) + "\n"
        assert wrong(self.TARGET, text, [], "zqremote") == [
            "0 review lines, not 1", "0 warnings, not 1",
        ]

    def test_said_to_have_no_password(self) -> None:
        text, warnings = self._good()
        assert wrong(
            self.TARGET, text, [w.replace("a backup", "a backup, or no password") for w in warnings],
            "zqremote",
        ) == ["said to have no password"]

    def test_said_a_second_time_for_another_reason(self) -> None:
        text, warnings = self._good()
        more = empty_hash_warnings([CanonicalLocalUser(name="zqremote")], "FortiOS")
        assert len(more) == 1
        assert wrong(self.TARGET, text, warnings + more, "zqremote") == ["another warning names it"]

    def test_the_group_line_is_missing(self) -> None:
        """The FortiGate's comment lines without the group: uncommented,
        they are not the source's admin."""
        text, _warnings = self._good()
        own = [line for line in _own_lines(text) if "remote-group" not in line]
        assert len(own) == len(_own_lines(text)) - 1
        again = "config system admin\n" + "\n".join(own) + "\nend\n" + SERVERS
        (user,) = get_codec(self.TARGET).parse(again).local_users
        assert user.remote_login != FORMS["a backup password"][1]
