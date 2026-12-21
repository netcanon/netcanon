"""An account at a privilege level from 2 to 14 may change nothing.

Up to 0.8.1 a target made a role of the number: an IOS-XE account at
``privilege 10`` was a RouterOS user of the group ``write``, which
changes the configuration, one at ``privilege 5`` a Junos user of the
class ``operator``, which clears, restarts and traces, and one of either
an OS10 ``role netoperator priv-lvl 5``, a level Dell's User Guide does
not have the switch take for that role.  On the source none of them had
those rights: a level between holds what level 1 does until the config
moves a command to it (IOS-XE, OS10), and on EOS the role decides
(``netcanon.migration._roles``, "A level between").

Every source is a config text, and the output is read as text
(``roles_written``), never by the target's parser.  The one level between
that IS a role, a RouterOS user of the group ``write``, is a source too,
so that a check that took ``write`` for wrong everywhere fails.

See also ``test_a_role_is_the_platforms_own.py`` and
``test_an_administrator_has_every_right.py``.
"""

from __future__ import annotations

import re

import pytest

import netcanon.migration.codecs  # noqa: F401  (registers the codecs)
from netcanon.migration._roles import LEVEL_BETWEEN
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_validate import validate_against
from tests.unit.migration.test_a_role_is_the_platforms_own import (
    LEFT_OUT,
    _a_hash_it_takes,
    roles_written,
)
from tests.unit.migration.test_an_account_with_no_password import _accounts
from tests.unit.migration.test_secret_fail_open import _USER_RENDERING_TARGETS

pytestmark = pytest.mark.unit

_NAME = "zqa"
#: Not the hash of anything: the shape of a crypt(3) SHA-512 one.
_SHA512 = "$6$fakesaltfakesalt$" + "fakeHash" * 10 + "abcdef"

#: A config whose one account is at the level ``{level}``.
SOURCES = {
    "iosxe": (
        "cisco_iosxe_cli",
        f"hostname r1\n!\nusername {_NAME} privilege {{level}} password 0 Typed-pw1\n",
    ),
    "iosxe-with-commands-moved-to-the-level": (
        "cisco_iosxe_cli",
        "hostname r1\n!\n"
        f"username {_NAME} privilege {{level}} password 0 Typed-pw1\n!\n"
        "privilege exec level {level} show running-config\n",
    ),
    "eos": (
        "arista_eos",
        f"hostname s1\n!\nusername {_NAME} privilege {{level}} secret 0 Typed-pw1\n",
    ),
    "eos-with-a-role": (
        "arista_eos",
        f"hostname s1\n!\nusername {_NAME} privilege {{level}} role network-operator "
        "secret 0 Typed-pw1\n",
    ),
    "os10": (
        "dell_os10",
        f"hostname s1\n!\nusername {_NAME} password {_SHA512} role netoperator "
        "priv-lvl {level}\n",
    ),
    "aoss-group": (
        "aruba_aoss",
        f"hostname s1\naaa authentication local-user {_NAME} group Level-{{level}} "
        "password plaintext Typed-pw1\n",
    ),
}
BETWEEN = (2, 5, 9, 10, 14)

#: The role each target writes for an account that only looks, typed from
#: its grammar; none for IOS-XE, which writes the level.
LOOKS_ONLY: dict[str, object] = {
    "arista_eos": "network-operator",
    "aruba_aoscx": "operators",
    "aruba_aoss": "operator",
    "cisco_iosxe_cli": "",
    "cisco_iosxr": "operator",
    "cisco_nxos": "network-operator",
    "dell_os10": "netoperator",
    "fortigate_cli": LEFT_OUT,
    "juniper_junos": "read-only",
    "mikrotik_routeros": "read",
    "opnsense": "users",
    "vyos": LEFT_OUT,
}

#: The targets whose output holds the level as a number.
KEEPS_THE_NUMBER = frozenset({"arista_eos", "cisco_iosxe_cli"})


def output(target: str, codec: str, config: str) -> str:
    """What *target* writes for the tree *codec* reads of *config*, its
    account with a secret *target* takes; for AOS-S, which writes no
    operator account alone, beside a manager."""
    return get_codec(target).render(_tree(target, codec, config))


def _tree(target: str, codec: str, config: str):
    tree = get_codec(codec).parse(config)
    (user,) = tree.local_users
    user.hashed_password = _a_hash_it_takes(target)
    if target == "aruba_aoss":
        tree.local_users.insert(0, user.model_copy(
            update={"name": "zqadm", "privilege_level": 15, "role": ""},
        ))
    return tree


def wrong(target: str, codec: str, text: str) -> list[str]:
    """What is wrong with *text*, written for *target* from a config of
    *codec* whose account may only look."""
    want = LOOKS_ONLY[target]
    got = roles_written(target, text, _NAME)
    if want is LEFT_OUT:
        return [f"written as {got}"] if got else []
    if target == codec == "arista_eos":
        want = got[0] if got and got[0] in ("", "network-operator") else want
    said = [] if got == [want] else [f"role {got}, not [{want!r}]"]
    if target == "dell_os10" and codec != "dell_os10":
        for line in _accounts(target, text, _NAME):
            level = re.search(r"[ \t]priv-lvl[ \t]+(\d+)", line)
            if level and int(level.group(1)) > 1:
                said.append(f"a level OS10 does not take for the role: {level.group(1)}")
    return said


def test_the_table_names_every_target_that_writes_accounts() -> None:
    assert set(LOOKS_ONLY) == set(_USER_RENDERING_TARGETS)


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
@pytest.mark.parametrize("name", SOURCES)
def test_an_account_at_a_level_between_only_looks(name, target) -> None:
    codec, config = SOURCES[name]
    for level in BETWEEN:
        text = output(target, codec, config.format(level=level))
        assert wrong(target, codec, text) == [], (level, text)


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
@pytest.mark.parametrize("name", SOURCES)
def test_the_report_says_so_for_such_an_account_alone(name, target) -> None:
    """The path is in the report of a tree with an account between, and
    not of one with an account at 15 or at 1; it is a caveat wherever the
    number is not in the output."""
    codec, config = SOURCES[name]
    source, to = get_codec(codec), get_codec(target)
    for level in (1, *BETWEEN, 15):
        report = validate_against(source.parse(config.format(level=level)), to, source)
        said = {
            "supported": LEVEL_BETWEEN in report.supported_paths,
            "lossy": LEVEL_BETWEEN in {p.path for p in report.lossy_paths},
            "unsupported": LEVEL_BETWEEN in {p.path for p in report.unsupported_paths},
        }
        if level in (1, 15):
            want = None
        elif target in KEEPS_THE_NUMBER:
            want = "supported"
        else:
            want = "unsupported" if LOOKS_ONLY[target] is LEFT_OUT else "lossy"
        assert [kind for kind, there in said.items() if there] == ([want] if want else []), level


@pytest.mark.parametrize("target", sorted(KEEPS_THE_NUMBER))
def test_the_number_is_in_the_output_of_the_two_that_keep_it(target) -> None:
    codec, config = SOURCES["os10"]
    for level in BETWEEN:
        (line,) = _accounts(target, output(target, codec, config.format(level=level)), _NAME)
        assert re.search(rf"[ \t]privilege[ \t]+{level}[ \t]", line), line


def test_os10_writes_its_own_level_as_it_stands() -> None:
    codec, config = SOURCES["os10"]
    for level in BETWEEN:
        (line,) = _accounts(codec, output(codec, codec, config.format(level=level)), _NAME)
        assert line.rstrip().endswith(f"role netoperator priv-lvl {level}"), line


_WRITE = f"/user\nadd group={{group}} name={_NAME} password=Typed-pw1\n"


def test_a_routeros_user_of_the_group_write_keeps_what_the_group_may_do() -> None:
    """The group is a role that may do more than look, and the parser
    reads it at a level between: RouterOS writes it back, and Junos its
    ``operator``."""
    want = {"mikrotik_routeros": "write", "juniper_junos": "operator"}
    for target, role in want.items():
        text = output(target, "mikrotik_routeros", _WRITE.format(group="write"))
        assert roles_written(target, text, _NAME) == [role], text
        text = output(target, "mikrotik_routeros", _WRITE.format(group="read"))
        assert roles_written(target, text, _NAME) == [LOOKS_ONLY[target]], text


def test_os10_gives_a_role_the_level_dell_does() -> None:
    """With no ``priv-lvl`` on the line: 15 for three of the roles OS10
    ships and 1 for ``netoperator`` (Dell's User Guide, ``username
    password role``); a role the config defines is not one of them."""
    levels = {
        role: get_codec("dell_os10").parse(
            f"username {_NAME} password {_SHA512} role {role}\n",
        ).local_users[0].privilege_level
        for role in ("sysadmin", "secadmin", "netadmin", "netoperator", "zqrole")
    }
    assert levels == {
        "sysadmin": 15, "secadmin": 15, "netadmin": 15, "netoperator": 1, "zqrole": 1,
    }


class TestTheCheckFails:
    """Handed the output of 0.8.1 the check says what is wrong with it."""

    @pytest.mark.parametrize("target", ["juniper_junos", "mikrotik_routeros"])
    def test_a_number_taken_for_a_role(self, target, monkeypatch) -> None:
        monkeypatch.setattr(
            f"netcanon.migration.codecs.{target}.render.may_operate",
            lambda user, _source_vendor: 1 < user.privilege_level < 15,
        )
        codec, config = SOURCES["iosxe"]
        assert wrong(target, codec, output(target, codec, config.format(level=10)))

    def test_a_level_os10_does_not_take(self) -> None:
        codec, config = SOURCES["iosxe"]
        text = output("dell_os10", codec, config.format(level=5))
        assert wrong("dell_os10", codec, text) == []
        assert text.count("priv-lvl 1") == 1
        assert wrong("dell_os10", codec, text.replace("priv-lvl 1", "priv-lvl 5"))

    @pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
    def test_an_administrator(self, target) -> None:
        """An account at level 15 is not one that only looks."""
        codec, config = SOURCES["iosxe"]
        text = output(target, codec, config.format(level=15))
        if target == "cisco_iosxe_cli":
            assert "privilege 15" in text  # no role: the level says it
        elif target != "aruba_aoss":  # a second manager is a comment
            assert wrong(target, codec, text), text
