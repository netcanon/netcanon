"""An administrator of the target is an account with every right on the source.

Privilege level 15 is written on every platform as that platform's
administrator, so what a config says to limit an account has to reach the
level.  Up to 0.8.1 nine parsers or the step between two platforms missed
one: a VyOS user of ``level operator``, whose shell has the operational
commands only, an OS10 ``role netoperator priv-lvl 15`` and an IOS-XE
account held to one ``autocommand`` each came out as an administrator of
every other platform, in a job that said ``completed``.

Two things hold it now.  What a config says beside the level and is a
ROLE is asked for where a tree goes to another platform
(:func:`netcanon.migration._roles.with_admins_only_where_the_role_is_one`):
a role that is not known to hold every right is level 1, and a row counts
such accounts.  What is no role only the parser sees: it reads the
account at level 1, or leaves it out with a row where the tree has no
form for the limit.

Each limit of :data:`LIMITS` is a config with the words that limit the
account and what stands there for an administrator.  Both are written for
every target that writes accounts, and the output is read as text
(:func:`is_administrator`), never by the target's parser: the first is an
administrator of none, and the second is one of each, so that a check
that reads nothing fails.
"""

from __future__ import annotations

import re
from typing import NamedTuple

import pytest

import netcanon.migration.codecs  # noqa: F401  (registers the codecs)
from netcanon.migration import _roles
from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalLocalUser
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_role_is_the_platforms_own import (
    BUILT_IN,
    FULL_RIGHTS,
    KEEPS_ITS_OWN,
    _a_hash_it_takes,
    roles_written,
)
from tests.unit.migration.test_an_account_with_no_password import _accounts
from tests.unit.migration.test_secret_fail_open import _USER_RENDERING_TARGETS

pytestmark = pytest.mark.unit

_NAME = "zqa"
#: Not the hash of anything: the shape of a crypt(3) SHA-512 one, and of
#: a bcrypt one.
_SHA512 = "$6$fakesaltfakesalt$" + "fakeHash" * 10 + "abcdef"
_BCRYPT = "$2y$10$" + "fakeHash" * 6 + "abcde"
_TYPED = "Typed-pw1"


class Limit(NamedTuple):
    """A config of *codec* whose account *_NAME* is held to less than
    every right by *words*, which stand in it once; with *instead* in
    their place the account is an administrator."""

    codec: str
    config: str
    words: str
    instead: str = ""


def _vyos_set(*lines: str) -> str:
    return "".join(f"{line}\n" for line in (
        "set system host-name r1",
        *lines,
        f"set system login user {_NAME} authentication encrypted-password '{_SHA512}'",
    ))


def _vyos_braces(*lines: str) -> str:
    return (
        "system {\n    host-name r1\n    login {\n"
        f"        user {_NAME} {{\n"
        "            authentication {\n"
        f"                encrypted-password {_SHA512}\n"
        "            }\n"
        + "".join(f"            {line}\n" for line in lines)
        + "        }\n    }\n}\n"
    )


def _opnsense(user: str, system: str = "") -> str:
    return (
        "<opnsense><system><hostname>fw1</hostname>"
        f"<user><name>{_NAME}</name><uid>2001</uid>{user}"
        f"<password>{_BCRYPT}</password></user>{system}</system></opnsense>"
    )


_IOSXE = f"hostname r1\n!\nusername {_NAME} privilege 15 password 0 {_TYPED}\n"
_AOSS = (
    'hostname "s1"\n'
    'aaa authorization group "Level-15" 10 match-command "command:^configure.*" deny\n'
    f'aaa authentication local-user "{_NAME}" group "Level-15" password plaintext "{_TYPED}"\n'
)
_GROUP = (
    "<group><name>zqg</name><gid>2000</gid>{members}"
    "<priv>page-all</priv><priv>user-config-readonly</priv></group>"
)
_DENY = "<priv>user-config-readonly</priv>"

LIMITS: dict[str, Limit] = {
    # ``level`` of VyOS up to 1.2, and the operators of the rolling release.
    "vyos-level": Limit(
        "vyos", _vyos_set(f"set system login user {_NAME} level 'operator'"),
        "'operator'", "'admin'",
    ),
    "vyos-level-braces": Limit(
        "vyos", _vyos_braces("level operator"), "level operator", "level admin",
    ),
    "vyos-operator-group": Limit(
        "vyos",
        _vyos_set(
            "set system login operator-group zqg command-policy allow 'show *'",
            f"set system login user {_NAME} operator group zqg",
        ),
        f"set system login user {_NAME} operator group zqg\n",
    ),
    "vyos-operator-group-braces": Limit(
        "vyos",
        _vyos_braces("operator {", "    group zqg", "}"),
        "            operator {\n                group zqg\n            }\n",
    ),
    # A role below every right, at the level of an administrator.
    "os10-secadmin": Limit(
        "dell_os10",
        f"hostname s1\n!\nusername {_NAME} password {_SHA512} role secadmin\n",
        "secadmin", "sysadmin",
    ),
    "os10-secadmin-15": Limit(
        "dell_os10",
        f"hostname s1\n!\nusername {_NAME} password {_SHA512} role secadmin priv-lvl 15\n",
        "secadmin", "sysadmin",
    ),
    "os10-netadmin": Limit(
        "dell_os10",
        f"hostname s1\n!\nusername {_NAME} password {_SHA512} role netadmin\n",
        "netadmin", "sysadmin",
    ),
    "os10-netadmin-15": Limit(
        "dell_os10",
        f"hostname s1\n!\nusername {_NAME} password {_SHA512} role netadmin priv-lvl 15\n",
        "netadmin", "sysadmin",
    ),
    "os10-netoperator-15": Limit(
        "dell_os10",
        f"hostname s1\n!\nusername {_NAME} password {_SHA512} role netoperator priv-lvl 15\n",
        "netoperator", "sysadmin",
    ),
    "eos-network-operator": Limit(
        "arista_eos",
        f"hostname s1\n!\nusername {_NAME} privilege 15 role network-operator secret 0 {_TYPED}\n",
        "network-operator", "network-admin",
    ),
    "eos-a-role-of-its-own": Limit(
        "arista_eos",
        "hostname s1\n!\nrole zqr\n   10 permit mode exec command show .*\n!\n"
        f"username {_NAME} privilege 15 role zqr secret 0 {_TYPED}\n",
        "15 role zqr", "15 role network-admin",
    ),
    # No role on the line, where the switch asks one of each command.
    "eos-default-role": Limit(
        "arista_eos",
        "hostname s1\n!\naaa authorization commands all default local\n!\n"
        f"username {_NAME} privilege 15 secret 0 {_TYPED}\n",
        "aaa authorization commands all default local\n",
    ),
    "eos-default-role-after-a-server": Limit(
        "arista_eos",
        f"hostname s1\n!\nusername {_NAME} privilege 15 secret 0 {_TYPED}\n!\n"
        "aaa authorization commands all default group tacacs+ local\n",
        " local\n", "\n",
    ),
    "eos-default-role-stated": Limit(
        "arista_eos",
        "hostname s1\n!\naaa authorization policy local default-role zqr\n"
        "aaa authorization commands all default local\n!\n"
        f"username {_NAME} privilege 15 secret 0 {_TYPED}\n",
        "zqr", "network-admin",
    ),
    "nxos-network-operator": Limit(
        "cisco_nxos",
        f"hostname s1\nusername {_NAME} password 0 {_TYPED} role network-operator\n",
        "network-operator", "network-admin",
    ),
    "iosxr-operator": Limit(
        "cisco_iosxr",
        f"hostname r1\nusername {_NAME}\n group operator\n secret 0 {_TYPED}\n!\nend\n",
        "group operator", "group root-lr",
    ),
    "aoscx-auditors": Limit(
        "aruba_aoscx",
        f"hostname s1\nuser {_NAME} group auditors password plaintext {_TYPED}\n",
        "auditors", "administrators",
    ),
    "junos-a-later-class": Limit(
        "juniper_junos",
        "set system host-name r1\n"
        f"set system login user {_NAME} class super-user\n"
        f"set system login user {_NAME} class read-only\n"
        f'set system login user {_NAME} authentication encrypted-password "{_SHA512}"\n',
        f"set system login user {_NAME} class read-only\n",
    ),
    "junos-a-class-of-its-own": Limit(
        "juniper_junos",
        "set system host-name r1\n"
        "set system login class zqc permissions all\n"
        'set system login class zqc deny-configuration "system login"\n'
        f"set system login user {_NAME} class zqc\n"
        f'set system login user {_NAME} authentication encrypted-password "{_SHA512}"\n',
        f"user {_NAME} class zqc", f"user {_NAME} class super-user",
    ),
    # A shipped group the config takes rights from.
    "routeros-full-narrowed": Limit(
        "mikrotik_routeros",
        "/user group\nset full policy=local,ssh,read,test,!write,!policy\n"
        f"/user\nadd group=full name={_NAME} password={_TYPED}\n/system identity\nset name=r1\n",
        "local,ssh,read,test,!write,!policy", "local,ssh,read,test,write,policy,!ftp,!dude",
    ),
    "routeros-full-narrowed-by-find": Limit(
        "mikrotik_routeros",
        f"/user\nadd group=full name={_NAME} password={_TYPED}\n"
        '/user group\nset [ find name="full" ] policy=read,write,policy,!sensitive\n',
        "!sensitive", "sensitive",
    ),
    "routeros-narrowed-by-number": Limit(
        "mikrotik_routeros",
        "/user group\nset 2 policy=read,write,!policy\n"
        f"/user\nadd group=full name={_NAME} password={_TYPED}\n",
        "!policy", "policy",
    ),
    "routeros-several-narrowed": Limit(
        "mikrotik_routeros",
        "/user group\nset read,full policy=read,policy,!write\n"
        f"/user\nadd group=full name={_NAME} password={_TYPED}\n",
        "!write", "write",
    ),
    "routeros-narrowed-by-what-is-not-listed": Limit(
        "mikrotik_routeros",
        "/user group\nset full policy=local,ssh,read,test\n"
        f"/user\nadd group=full name={_NAME} password={_TYPED}\n",
        "read,test\n", "read,test,write,policy\n",
    ),
    # "Deny config write", on the account and on a group it is in.
    "opnsense-deny-config-write": Limit(
        "opnsense", _opnsense(f"<priv>page-all</priv>{_DENY}"), _DENY,
    ),
    "opnsense-deny-config-write-of-the-system-user": Limit(
        "opnsense", _opnsense(f"<scope>system</scope>{_DENY}"), _DENY,
    ),
    "opnsense-deny-config-write-of-a-group": Limit(
        "opnsense",
        _opnsense(
            "<priv>page-all</priv>",
            _GROUP.format(members="<member>2000</member><member>2001</member>"),
        ),
        _DENY,
    ),
    "opnsense-deny-config-write-of-a-group-with-commas": Limit(
        "opnsense",
        _opnsense("<priv>page-all</priv>", _GROUP.format(members="<member>2000,2001</member>")),
        _DENY,
    ),
    # What another ``username`` line holds the account to.
    "iosxe-autocommand": Limit(
        "cisco_iosxe_cli", _IOSXE + f"username {_NAME} autocommand show running-config\n",
        f"username {_NAME} autocommand show running-config\n",
    ),
    "iosxe-autocommand-before": Limit(
        "cisco_iosxe_cli",
        _IOSXE.replace("!\n", f"!\nusername {_NAME} noescape autocommand show clock\n"),
        f"username {_NAME} noescape autocommand show clock\n",
    ),
    "iosxe-access-class": Limit(
        "cisco_iosxe_cli", _IOSXE + f"username {_NAME} access-class 10\n",
        f"username {_NAME} access-class 10\n",
    ),
    "iosxe-view": Limit(
        "cisco_iosxe_cli", _IOSXE + f"username {_NAME} view ZQV\n",
        f"username {_NAME} view ZQV\n",
    ),
    "iosxe-one-time": Limit(
        "cisco_iosxe_cli", _IOSXE + f"username {_NAME} one-time\n",
        f"username {_NAME} one-time\n",
    ),
    "iosxe-attribute-list": Limit(
        "cisco_iosxe_cli", _IOSXE + f"username {_NAME} aaa attribute list ZQL\n",
        f"username {_NAME} aaa attribute list ZQL\n",
    ),
    "iosxe-a-lower-level": Limit(
        "cisco_iosxe_cli", _IOSXE + f"username {_NAME} privilege 3\n",
        f"username {_NAME} privilege 3\n",
    ),
    "fortios-guest-accounts-only": Limit(
        "fortigate_cli",
        'config system admin\n    edit "zqa"\n        set guest-auth enable\n'
        '        set accprofile "super_admin"\n        set password ENC fakeEncodedHash==\n'
        "    next\nend\n",
        "guest-auth enable", "guest-auth disable",
    ),
    "aoss-a-rule-on-the-group": Limit(
        "aruba_aoss", _AOSS, _AOSS.splitlines(keepends=True)[1],
    ),
}

#: The limits the tree has no form for, whose account is left out where
#: it is read: each with a word of the row that says so.
LEFT_OUT_BY_THE_PARSER = {
    "iosxe-autocommand": "autocommand",
    "iosxe-autocommand-before": "autocommand",
    "iosxe-access-class": "access-class",
    "iosxe-view": "view",
    "iosxe-one-time": "one-time",
    "iosxe-attribute-list": "aaa",
    "fortios-guest-accounts-only": "guest-auth",
}

#: The limits that are a role beside level 15: the tree keeps both, and
#: the level goes where the tree does.
A_ROLE_BESIDE_THE_LEVEL = {
    "os10-secadmin": "secadmin",
    "os10-secadmin-15": "secadmin",
    "os10-netadmin": "netadmin",
    "os10-netadmin-15": "netadmin",
    "os10-netoperator-15": "netoperator",
    "eos-network-operator": "network-operator",
    "eos-a-role-of-its-own": "zqr",
    "eos-default-role": "network-operator",
    "eos-default-role-after-a-server": "network-operator",
    "eos-default-role-stated": "zqr",
}

_ROW = "at privilege level 15 in a role that does not hold every right"


def limited(name: str) -> str:
    """The config of the limit *name*, whose words stand in it once."""
    limit = LIMITS[name]
    assert limit.config.count(limit.words) == 1, name
    return limit.config


def unlimited(name: str) -> str:
    limit = LIMITS[name]
    return limited(name).replace(limit.words, limit.instead)


def is_administrator(target: str, text: str, name: str = _NAME) -> bool:
    """Whether *text*, written for *target*, makes *name* an
    administrator: by its role where the target has one for an
    administrator, by the level on IOS-XE and beside no role on EOS, and
    on VyOS, whose every login user is one, by being there."""
    if target == "cisco_iosxe_cli" or (
        target == "arista_eos" and roles_written(target, text, name) == [""]
    ):
        return any(
            re.search(r"[ \t]privilege[ \t]+15(?![0-9])", line)
            for line in _accounts(target, text, name)
        )
    if target == "vyos":
        return bool(_accounts(target, text, name))
    return BUILT_IN[target](15) in roles_written(target, text, name)


def _tree_for(target: str, codec: str, config: str) -> CanonicalIntent:
    """The tree *codec* reads of *config*, each account of it with a
    secret *target* takes, so that no account is left out for its."""
    tree = get_codec(codec).parse(config)
    for user in tree.local_users:
        user.hashed_password = _a_hash_it_takes(target)
    return tree


def _same_platform(codec: str, target: str) -> bool:
    return _roles.same_platform(get_codec(codec).capabilities.vendor_id, target)


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
@pytest.mark.parametrize("name", LIMITS)
def test_a_limited_account_is_an_administrator_of_no_other_platform(name, target) -> None:
    codec = LIMITS[name].codec
    limited_out = get_codec(target).render(_tree_for(target, codec, limited(name)))
    full_out = get_codec(target).render(_tree_for(target, codec, unlimited(name)))
    assert is_administrator(target, full_out), full_out
    if _same_platform(codec, target) and name in A_ROLE_BESIDE_THE_LEVEL:
        # The device reads the role beside the level, so both are written.
        role = A_ROLE_BESIDE_THE_LEVEL[name]
        assert roles_written(target, limited_out, _NAME) == [role], limited_out
    else:
        assert not is_administrator(target, limited_out), limited_out


@pytest.mark.parametrize("name", LIMITS)
def test_what_the_parser_reads(name) -> None:
    """The tree of each limit: no account, with a row; the role beside
    the level; or a level below an administrator's."""
    codec = get_codec(LIMITS[name].codec)
    full = codec.parse(unlimited(name))
    assert [(u.name, u.privilege_level) for u in full.local_users] == [(_NAME, 15)]
    tree = codec.parse(limited(name))
    if name in LEFT_OUT_BY_THE_PARSER:
        assert tree.local_users == []
        word = LEFT_OUT_BY_THE_PARSER[name]
        rows = [
            row for row in tree.dropped_tier3_sections
            if word in row and "not translated" in row
        ]
        assert len(rows) == 1, tree.dropped_tier3_sections
        assert " 1 a" in rows[0] and _NAME not in rows[0], rows
        return
    (user,) = tree.local_users
    if name in A_ROLE_BESIDE_THE_LEVEL:
        assert (user.privilege_level, user.role) == (15, A_ROLE_BESIDE_THE_LEVEL[name])
    else:
        assert user.privilege_level < 15


def test_the_tables_name_limits() -> None:
    assert set(LEFT_OUT_BY_THE_PARSER) | set(A_ROLE_BESIDE_THE_LEVEL) <= set(LIMITS)
    # Every platform whose config states accounts has a limit.
    assert {limit.codec for limit in LIMITS.values()} == set(_USER_RENDERING_TARGETS)


@pytest.mark.parametrize("name", A_ROLE_BESIDE_THE_LEVEL)
def test_the_job_counts_the_accounts_it_lowers(name) -> None:
    """The row is on the job of another platform, once, and on none of
    the account's own; the count is of accounts, and no name is in it."""
    codec = LIMITS[name].codec
    for target in ("cisco_nxos", "juniper_junos", codec):
        for config, rows in ((limited(name), 1), (unlimited(name), 0)):
            job = run_plan_with_checked_names(get_codec(codec), get_codec(target), config)
            said = [row for row in job.dropped_tier3_sections if _ROW in row]
            want = 0 if target == codec else rows
            assert len(said) == want, (target, job.dropped_tier3_sections)
            assert all(row.startswith("local users: 1 at") for row in said)
            assert all(_NAME not in row for row in said)


@pytest.mark.parametrize("name", LIMITS)
def test_through_the_pipeline(name) -> None:
    """The same with the secret the config states, wherever the target
    takes it: the job of the limited config makes no administrator."""
    codec = LIMITS[name].codec
    asked = 0
    for target in _USER_RENDERING_TARGETS:
        if _same_platform(codec, target) and name in A_ROLE_BESIDE_THE_LEVEL:
            continue
        source, to = get_codec(codec), get_codec(target)
        if not is_administrator(target, run_plan_with_checked_names(
            source, to, unlimited(name),
        ).rendered or ""):
            continue  # the target does not take the secret
        asked += 1
        job = run_plan_with_checked_names(source, to, limited(name))
        assert not is_administrator(target, job.rendered or ""), (target, job.rendered)
    # FortiOS and OPNsense secrets go to their own platform and to VyOS.
    assert asked >= 1


class TestTheRolesWithEveryRight:
    def test_the_table_is_the_typed_one(self) -> None:
        assert {v: set(r) for v, r in _roles.FULL_RIGHTS_ROLES.items()} == {
            v: set(r) for v, r in FULL_RIGHTS.items()
        }

    def test_every_platform_is_in_it(self) -> None:
        assert set(_roles.FULL_RIGHTS_ROLES) == {
            get_codec(name).capabilities.vendor_id for name in list_public_codecs()
        }

    @pytest.mark.parametrize(
        ("codec", "config", "vendor"),
        [
            ("arista_eos", "username zqa privilege 15 role {role} secret 0 Typed-pw1\n", "arista_eos"),
            ("aruba_aoscx", "user zqa group {role} password plaintext Typed-pw1\n", "aruba_aoscx"),
            ("aruba_aoss", 'password {role} user-name "zqa" plaintext "Typed-pw1"\n', "aruba_aoss"),
            ("cisco_iosxr", "username zqa\n group {role}\n secret 0 Typed-pw1\n!\n", "cisco_iosxr"),
            ("cisco_nxos", "username zqa password 0 Typed-pw1 role {role}\n", "cisco_nxos"),
            ("dell_os10", "username zqa password Typed-pw1 role {role}\n", "dell_os10"),
            (
                "fortigate_cli",
                'config system admin\n    edit "zqa"\n        set accprofile "{role}"\n'
                "        set password ENC fakeEncodedHash==\n    next\nend\n",
                "fortigate",
            ),
            (
                "juniper_junos",
                "set system login user zqa class {role}\n"
                f'set system login user zqa authentication encrypted-password "{_SHA512}"\n',
                "juniper_junos",
            ),
            ("mikrotik_routeros", "/user\nadd group={role} name=zqa password=Typed-pw1\n", "mikrotik_routeros"),
        ],
    )
    def test_each_of_them_is_an_administrator_everywhere(self, codec, config, vendor) -> None:
        """The closed default is no refusal of what a platform ships."""
        assert FULL_RIGHTS[vendor]
        for role in FULL_RIGHTS[vendor]:
            text = config.replace("{role}", role)
            for target in _USER_RENDERING_TARGETS:
                out = get_codec(target).render(_tree_for(target, codec, text))
                if _same_platform(codec, target) and target in KEEPS_ITS_OWN:
                    assert roles_written(target, out, _NAME) == [role], out
                else:
                    assert is_administrator(target, out), (role, target, out)


class TestTheStepBetweenPlatforms:
    def _tree(self, vendor: str, **more) -> CanonicalIntent:
        return CanonicalIntent(
            hostname="s1", source_vendor=vendor,
            local_users=[
                CanonicalLocalUser(name="a", privilege_level=15, role="secadmin"),
                CanonicalLocalUser(name="b", privilege_level=15, role="sysadmin"),
                CanonicalLocalUser(name="c", privilege_level=15),
                CanonicalLocalUser(name="d", privilege_level=10, role="netadmin"),
            ],
            **more,
        )

    def _levels(self, tree) -> list[int]:
        return [user.privilege_level for user in tree.local_users]

    def test_the_tree_it_is_handed_is_left_as_it_was(self) -> None:
        tree = self._tree("dell_os10", dropped_tier3_sections=["ip acl"])
        out = _roles.with_admins_only_where_the_role_is_one(tree, get_codec("vyos"))
        assert self._levels(out) == [1, 15, 15, 10]
        assert out.dropped_tier3_sections[0] == "ip acl"
        assert len(out.dropped_tier3_sections) == 2
        assert [user.role for user in out.local_users] == ["secadmin", "sysadmin", "", "netadmin"]
        assert self._levels(tree) == [15, 15, 15, 10]
        assert tree.dropped_tier3_sections == ["ip acl"]

    def test_a_second_time_changes_nothing(self) -> None:
        vyos = get_codec("vyos")
        once = _roles.with_admins_only_where_the_role_is_one(self._tree("dell_os10"), vyos)
        assert _roles.with_admins_only_where_the_role_is_one(once, vyos) is once

    @pytest.mark.parametrize(
        ("vendor", "target"),
        [("dell_os10", "dell_os10"), ("", "vyos")],
        ids=["its own platform", "a tree of no platform"],
    )
    def test_the_same_tree(self, vendor, target) -> None:
        tree = self._tree(vendor)
        assert _roles.with_admins_only_where_the_role_is_one(tree, get_codec(target)) is tree

    def test_what_is_no_tree(self) -> None:
        for other in (None, "text", {"local_users": []}):
            assert _roles.with_admins_only_where_the_role_is_one(
                other, get_codec("vyos"),
            ) is other

    def test_a_role_the_config_defines_itself(self) -> None:
        """A shipped name the config gives a meaning of its own."""
        tree = self._tree("dell_os10", roles_defined=["sysadmin"])
        out = _roles.with_admins_only_where_the_role_is_one(tree, get_codec("vyos"))
        assert self._levels(out) == [1, 1, 15, 10]
        assert out.dropped_tier3_sections[-1].startswith("local users: 2 at ")

    def test_a_platform_with_no_row_in_the_table(self) -> None:
        tree = self._tree("zq_platform")
        out = _roles.with_admins_only_where_the_role_is_one(tree, get_codec("vyos"))
        assert self._levels(out) == [1, 1, 15, 10]


class TestWhatIsNoLimit:
    """Words like the ones above that take no right."""

    @pytest.mark.parametrize(
        ("codec", "config"),
        [
            # A policy that says how a user may log in; the factory's own
            # ``write`` with no right to manage users.
            ("mikrotik_routeros",
             "/user group\nset full policy=local,read,write,policy,!telnet,!web,!romon\n"
             "set full policy=!telnet\nset full comment=zq\n"
             "set write policy=read,write,!policy,!ftp\nset read policy=read,!write,!policy\n"
             "add name=zqg policy=read,!write,!policy\n"
             "/user\nadd group=full name=zqa password=Typed-pw1\n"),
            # Another account's line, and a password that is such a word.
            ("cisco_iosxe_cli", _IOSXE + "username zqb autocommand show clock\n"),
            ("cisco_iosxe_cli", "username zqa privilege 15 password 0 autocommand\n"),
            ("cisco_iosxe_cli", _IOSXE + "username zqa privilege 15\n"),
            # A rule of another group.
            ("aruba_aoss", _AOSS.replace('group "Level-15" 10', 'group "zqg" 10')),
            # Servers alone are asked, and of the shell alone.
            ("arista_eos",
             "aaa authorization exec default local\n"
             "aaa authorization commands all default group tacacs+\n"
             "aaa authorization policy local default-role zqr\n"
             "username zqa privilege 15 secret 0 Typed-pw1\n"),
            # A group whose members are others.
            ("opnsense", _opnsense(
                "<priv>page-all</priv>", _GROUP.format(members="<member>20011</member>"),
            )),
            # A group that denies nothing.
            ("opnsense", _opnsense(
                "<priv>page-all</priv>",
                _GROUP.format(members="<member>2001</member>").replace(_DENY, ""),
            )),
        ],
    )
    def test_the_account_is_an_administrator(self, codec, config) -> None:
        users = {u.name: u for u in get_codec(codec).parse(config).local_users}
        assert users[_NAME].privilege_level == 15

    def test_the_write_group_of_a_router(self) -> None:
        """``write`` ships without ``policy``: only another right taken
        from it narrows it."""
        config = "/user group\nset write policy=read,{more}!policy\n/user\nadd group=write name=zqa\n"
        for more, level in (("write,", 10), ("write,!sniff,", 1), ("!write,", 1), ("", 1)):
            tree = get_codec("mikrotik_routeros").parse(config.replace("{more}", more))
            assert [u.privilege_level for u in tree.local_users] == [level]


def test_a_quoted_wildcard_of_a_set_form_is_no_comment() -> None:
    """``allow 'show *'`` is written as two blocks, one of which begins
    with the asterisk a comment's line begins with; skipped as one, its
    block was never closed and every line after it was lost."""
    config = (
        "set system login operator-group zqg command-policy allow 'show *'\n"
        "set system login operator-group zqg command-policy allow '/* x'\n"
        f"set system login user {_NAME} authentication encrypted-password '{_SHA512}'\n"
        "set system host-name r1\n"
        "set interfaces ethernet eth0 address '192.0.2.1/24'\n"
    )
    tree = get_codec("vyos").parse(config)
    assert [u.name for u in tree.local_users] == [_NAME]
    assert tree.hostname == "r1"
    assert [i.name for i in tree.interfaces] == ["eth0"]


class TestTheReaderSees:
    """The reader of the output is handed each way an account is an
    administrator, and is not."""

    @pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
    def test_both(self, target) -> None:
        def out(level: int) -> str:
            return get_codec(target).render(CanonicalIntent(
                hostname="s1",
                local_users=[CanonicalLocalUser(
                    name=_NAME, privilege_level=level,
                    hashed_password=_a_hash_it_takes(target),
                )],
            ))
        assert is_administrator(target, out(15))
        assert not is_administrator(target, out(15), "zqother")
        # And no target makes an administrator of any level below one.
        for level in range(15):
            assert not is_administrator(target, out(level)), out(level)

    def test_an_account_left_out_is_said(self) -> None:
        """The two targets with nothing below an administrator say so
        in the output and in the job."""
        for target in ("vyos", "fortigate_cli"):
            job = run_plan_with_checked_names(
                get_codec("cisco_iosxe_cli"), get_codec(target),
                _IOSXE.replace("privilege 15", "privilege 1"),
            )
            assert f'user "{_NAME}" -- review:' in job.rendered
            assert job.status == "partial"
            assert any(_NAME in warning for warning in job.warnings)
