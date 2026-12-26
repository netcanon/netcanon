"""An account is what the last line of the text leaves of it.

A text may add an account and limit it further down.  Read by its ``add``
line alone, the target had it with its first group, password and hosts,
in force, in a job that said nothing.  Each way a RouterOS line selects
is here by hand, with what it leaves; and each limit through the plan
onto every target.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

HEAD = "# 2026-01-01 00:00:00 by RouterOS 7.14\n/system identity\nset name=r1\n/user\n"
OPS = "add group=full name=ops password=fakePass1\n"
JOE = 'add comment=night group=write name="joe b" password=fakePass2\n'
TARGETS = sorted(c if isinstance(c, str) else c.name for c in list_public_codecs())


def _read(lines: str) -> tuple[dict[str, tuple], list[str]]:
    tree = get_codec("mikrotik_routeros").parse(HEAD + lines)
    users = {
        u.name: (u.privilege_level, u.hashed_password, list(u.allowed_from), u.disabled)
        for u in tree.local_users
    }
    return users, [r for r in tree.dropped_tier3_sections if r.startswith("/user:")]


OPS_IS = (15, "fakePass1", [], False)
JOE_IS = (10, "fakePass2", [], False)


@pytest.mark.parametrize(("line", "ops", "joe"), [
    # each way to select
    ("set ops group=read", (1, *OPS_IS[1:]), JOE_IS),
    ('set "joe b" group=read', OPS_IS, (1, *JOE_IS[1:])),
    ("set numbers=ops group=read", (1, *OPS_IS[1:]), JOE_IS),
    ('set ops,"joe b" group=read', (1, *OPS_IS[1:]), (1, *JOE_IS[1:])),
    ("set [ find name=ops ] group=read", (1, *OPS_IS[1:]), JOE_IS),
    ('set [find where name="joe b"] group=read', OPS_IS, (1, *JOE_IS[1:])),
    ("set [ find comment=night ] group=read", OPS_IS, (1, *JOE_IS[1:])),
    ("set [ find ] group=read", (1, *OPS_IS[1:]), (1, *JOE_IS[1:])),
    # each command, and each thing a line can limit
    ("disable ops", (*OPS_IS[:3], True), JOE_IS),
    ("set ops disabled=yes", (*OPS_IS[:3], True), JOE_IS),
    ("remove ops", None, JOE_IS),
    ("set ops password=fakeNew", (15, "fakeNew", [], False), JOE_IS),
    ("set ops address=192.0.2.0/24", (15, "fakePass1", ["192.0.2.0/24"], False), JOE_IS),
    # the last line wins, whichever way it goes
    ("disable ops\nenable ops", OPS_IS, JOE_IS),
    ("set ops group=read\nset ops group=full", OPS_IS, JOE_IS),
    ("set ops address=192.0.2.0/24\nset ops address=\"\"", OPS_IS, JOE_IS),
    # a name the text adds to nobody is the router's own account
    ("disable admin", OPS_IS, JOE_IS),
    ("set admin name=boss password=fakeNew", OPS_IS, JOE_IS),
    # nothing is taken from an account the line does not tell
    ("set 0 comment=x", OPS_IS, JOE_IS),
    ("enable 0", OPS_IS, JOE_IS),
    ("set 0 group=full", OPS_IS, JOE_IS),
    ("print", OPS_IS, JOE_IS),
])
def test_what_a_later_line_leaves(line: str, ops: tuple | None, joe: tuple | None) -> None:
    users, rows = _read(OPS + JOE + line + "\n")
    assert users == {k: v for k, v in (("ops", ops), ("joe b", joe)) if v is not None}
    assert rows == []


def test_a_rename_changes_what_later_lines_select() -> None:
    users, rows = _read(OPS + "set ops name=boss\nset ops group=read\nset boss address=192.0.2.0/24\n")
    assert users == {"boss": (15, "fakePass1", ["192.0.2.0/24"], False)}
    assert rows == []


@pytest.mark.parametrize(("line", "how"), [
    ("disable 0", "`disable` selects its account by number"),
    ("remove 1", "`remove` selects its account by number"),
    ("remove 0-1", "`remove` selects its account by number"),
    ("disable ops,1", "`disable` selects its account by number"),
    ("set 0 password=fakeNew", "`set` selects its account by number"),
    ("set 0 address=192.0.2.1", "`set` selects its account by number"),
    ("set 0 group=read", "`set` selects its account by number"),
    ('disable [ find name~"o" ]', "`disable` selects its account by a search that is not read"),
    ("disable [ find name=ops or comment=night ]",
     "`disable` selects its account by a search that is not read"),
    ("set [ find last-logged-in=x ] disabled=yes",
     "`set` selects its account by a search that is not read"),
    ("disable $who", "`disable` selects its account by a form that is not read"),
    ("set 0 name=z\ndisable z",
     "`disable` selects its account by a name a line gave to a record by number or search"),
    ("set 0 name=z\ndisable [ find name=z ]",
     "`disable` selects its account by a name a line gave to a record by number or search"),
])
def test_a_limit_that_cannot_be_tied_to_an_account_closes(line: str, how: str) -> None:
    users, rows = _read(OPS + JOE + line + "\n")
    assert users == {}
    assert rows == [
        f"/user: a later {how}, so the text does not say which account it limits; "
        "not translated: the 2 account(s) added before it.  No account of the text "
        "is in the output: add one before you use it"
    ]


def test_an_account_added_after_such_a_line_stays() -> None:
    """The line cannot have changed an account that was not there yet."""
    users, rows = _read(OPS + "set 0 password=fakeNew\n" + JOE)
    assert users == {"joe b": JOE_IS}
    assert rows == [
        "/user: a later `set` selects its account by number, so the text does not say "
        "which account it limits; not translated: the 1 account(s) added before it"
    ]


def test_such_a_line_with_no_account_says_nothing() -> None:
    assert _read("set 0 password=fakeNew\n") == ({}, [])


def test_the_lines_of_two_sections_are_one_menu() -> None:
    users, _rows = _read(OPS + "/system clock\nset time-zone-name=UTC\n/user\ndisable ops\n")
    assert users["ops"] == (*OPS_IS[:3], True)


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("line", [
    "disable ops", "remove ops", "disable 0", "set 0 password=fakeNew", "set ops password=fakeNew",
])
def test_the_first_password_opens_no_target(target: str, line: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target), HEAD + OPS + line + "\n",
        port_rename_map={},
    )
    held_disabled = target == "mikrotik_routeros" and line == "disable ops"
    assert ("fakePass1" in job.rendered) is held_disabled
    if held_disabled:
        assert "disabled=yes" in job.rendered


@pytest.mark.parametrize("target", TARGETS)
def test_a_lower_group_is_the_one_written(target: str) -> None:
    """The output is the one of the text that adds the account so."""
    def job(lines: str) -> str:
        return run_plan_with_checked_names(
            get_codec("mikrotik_routeros"), get_codec(target), HEAD + lines, port_rename_map={},
        ).rendered

    assert job(OPS + "set ops group=read\n") == job(OPS.replace("full", "read"))


@pytest.mark.parametrize("target", TARGETS)
def test_with_no_account_left_the_output_is_that_of_a_text_with_none(target: str) -> None:
    """Nothing in it asks for a local login that has no account."""
    def job(text: str) -> str:
        return run_plan_with_checked_names(
            get_codec("mikrotik_routeros"), get_codec(target), text, port_rename_map={},
        ).rendered

    assert job(HEAD + OPS + "disable 0\n") == job(HEAD.removesuffix("/user\n"))


OPS_OFF = (*OPS_IS[:3], True)
OPS_READ = (1, *OPS_IS[1:])


@pytest.mark.parametrize(("line", "ops", "joe"), [
    # the menu on the line, as either version prints it
    ("/user disable ops", OPS_OFF, JOE_IS),
    ("/user/disable ops", OPS_OFF, JOE_IS),
    ("/user set ops group=read", OPS_READ, JOE_IS),
    ("/user/set ops group=read", OPS_READ, JOE_IS),
    ("/user remove [ find name=ops ]", None, JOE_IS),
    ("/ip address\n/user disable ops", OPS_OFF, JOE_IS),
    # several commands on one line
    ("disable ops;", OPS_OFF, JOE_IS),
    ('disable ops; remove "joe b"', OPS_OFF, None),
    ('/user disable ops; /user remove "joe b"', OPS_OFF, None),
    ('/user disable ops; remove "joe b"', OPS_OFF, None),
    ("/ip address print; /user disable ops", OPS_OFF, JOE_IS),
    ("/ip address print; print", OPS_IS, JOE_IS),
    ("/ip address\n/user; disable ops", OPS_OFF, JOE_IS),
    ("set ops address=192.0.2.0/24; print", (15, "fakePass1", ["192.0.2.0/24"], False), JOE_IS),
    ('set ops comment="a; disable ops"', OPS_IS, JOE_IS),
    # a command or a key cut short
    ("dis ops", OPS_OFF, JOE_IS),
    ("rem ops", None, JOE_IS),
    ("/user dis ops", OPS_OFF, JOE_IS),
    ("/user/rem ops", None, JOE_IS),
    ("disable ops\nena ops", OPS_IS, JOE_IS),
    ("set ops gr=read", OPS_READ, JOE_IS),
    ("set ops disab=yes", OPS_OFF, JOE_IS),
    ("set [ find na=ops ] gr=read", OPS_READ, JOE_IS),
    # nothing here changes an account
    ("pri", OPS_IS, JOE_IS),
    ("export file=x", OPS_IS, JOE_IS),
    ("/user active print", OPS_IS, JOE_IS),
    ("/user group set read comment=x", OPS_IS, JOE_IS),
    ("/user ssh-keys remove 0", OPS_IS, JOE_IS),
])
def test_a_line_as_it_is_typed(line: str, ops: tuple | None, joe: tuple | None) -> None:
    users, rows = _read(OPS + JOE + line + "\n")
    assert users == {k: v for k, v in (("ops", ops), ("joe b", joe)) if v is not None}
    assert rows == []


NOT_READ = "a later line is in a form that is not read"


@pytest.mark.parametrize(("line", "how"), [
    # `enable` or `export`, `set` or the menu `settings`
    ("e ops", NOT_READ),
    ("/user s ops group=read", NOT_READ),
    ("edit ops password", NOT_READ),
    ("Disable ops", NOT_READ),
    ("/user DISABLE ops", NOT_READ),
    # in `/user` or in the menu of the command before the `;`
    ("/ip address print; disable ops", NOT_READ),
    ("/ip address\n/user print; disable ops", NOT_READ),
    # a part of a script
    (":do { disable ops }", NOT_READ),
    ("{ dis ops }", NOT_READ),
    ("/user { disable ops }", NOT_READ),
    # more on the line than is read, or a key that is not known
    ("set ops group read", NOT_READ),
    ("set ops rights=none", NOT_READ),
    ("set ops inactivity=1m", NOT_READ),
    ("disable ops now", NOT_READ),
    # what stands for a name is no plain one
    ("disable $u", "a later `disable` selects its account by a form that is not read"),
    ('disable "$u"', "a later `disable` selects its account by a form that is not read"),
    ("disable (ops)", "a later `disable` selects its account by a form that is not read"),
    ("disable", "a later `disable` selects its account by a form that is not read"),
    # no page says that the router tells one letter case from another
    ("disable Ops", "a later `disable` selects its account by a name in another letter case"),
    ("remove [ find name=OPS ]",
     "a later `remove` selects its account by a name in another letter case"),
    # one value written in two ways
    ("disable [ find group=Full ]",
     "a later `disable` selects its account by a search that is not read"),
    ("disable [ find disabled=false ]",
     "a later `disable` selects its account by a search that is not read"),
    ("disable [ find address=192.0.2.1 ]",
     "a later `disable` selects its account by a search that is not read"),
])
def test_a_form_that_is_not_read_closes(line: str, how: str) -> None:
    users, rows = _read(OPS + JOE + line + "\n")
    assert users == {}
    assert len(rows) == 1
    assert rows[0].startswith(f"/user: {how}, so the text does not say which account it limits;")


def test_an_account_added_after_a_semicolon_is_read() -> None:
    users, rows = _read(OPS + "/ip address\n/user print; add group=read name=new\n")
    assert users == {"ops": OPS_IS, "new": (1, "", [], False)}
    assert rows == []


def test_a_name_an_account_had_before_is_nobodys() -> None:
    users, rows = _read(OPS + "set ops name=OPS\ndisable ops\n")
    assert users == {"OPS": OPS_IS}
    assert rows == []


@pytest.mark.parametrize("text", [
    '/system identity set name="a;b"; /system note set note=x\n',
    "/system identity\nset name=\"a;b\"\n",
])
def test_a_semicolon_in_quotes_parts_nothing(text: str) -> None:
    assert get_codec("mikrotik_routeros").parse(HEAD + text).hostname == "a;b"


def test_an_unknown_menu_below_keeps_its_lines() -> None:
    """A path alone is a menu, whatever its name: its lines are not the accounts'."""
    users, rows = _read(OPS + "/user keyring\nremove ops\n")
    assert users == {"ops": OPS_IS}
    assert rows == []
