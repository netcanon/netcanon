"""What an SNMPv3 user's group grants it is declared with the group.

The tree held a user's group by its NAME and nothing of the group.  A
user whose group restricts it is left out at the parse
(``test_a_v3_user_in_a_restricted_group.py``); one that was kept was
written into its group on every target that has groups, and the group
was declared nowhere in the output.  On IOS-XE, EOS, OS10, Junos and
VyOS that is a group the device does not have, so what the user may
read was not what the source granted it, in jobs that said
``completed``.  On NX-OS a group is a role, and a group named as a role
NX-OS has built in (``network-admin``) gave the user the role's access,
whatever the source's group granted.

The tree now holds what the group grants a user
(``CanonicalSNMPv3User.group_access``): ``read`` where the entry of the
group the user meets reads every object, ``read-write`` where it writes
every object as well, and nothing where the source states no grant the
tree can carry.  The entry a user meets is the one of the strongest
level the user's own level reaches (RFC 3415: an entry's level is the
weakest a message may have).  Each parser states the grant from its own
grammar, and each target that has groups declares one that grants it,
with a view of every object of its own; where the tree states none, a
line asks for a check.  What is checked here:

* each form, typed by hand in each source grammar, with the grant it
  states written beside it;
* each target's output, read as TEXT by a reader written here for its
  grammar: the user's group grants what the tree says, a write view
  only where the user writes, and a line that asks for a check where
  the tree states no grant;
* each target's output parsed again by its own parser;
* every source onto every target that declares groups, through the plan
  path;
* each check handed the defect it is for;
* the committed inputs: how many users each source states each grant
  for, compared for equality.
"""

from __future__ import annotations

import functools
import itertools
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs._helpers import v3_group_not_declared
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import render as vyos_render
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: The user every form states, and its group.
USER = "mon1"
GROUP = "G"

# ---------------------------------------------------------------------------
# (a) What each source grammar states
# ---------------------------------------------------------------------------

#: The user's line at the privacy level and at the authentication level
#: alone, in the grammar IOS-XE, EOS and OS10 share (made-up keys).
_CISCO_USERS = {
    "cisco_iosxe_cli": {
        "priv": f"snmp-server user {USER} {GROUP} v3 auth sha fakeAuthWord1 priv aes 128 fakePrivWord1",
        "auth": f"snmp-server user {USER} {GROUP} v3 auth sha fakeAuthWord1",
    },
    "arista_eos": {
        "priv": f"snmp-server user {USER} {GROUP} v3 auth sha fakeAuthWord1 priv aes fakePrivWord1",
        "auth": f"snmp-server user {USER} {GROUP} v3 auth sha fakeAuthWord1",
    },
    "dell_os10": {
        "priv": f"snmp-server user {USER} {GROUP} 3 auth sha fakeAuthWord1 priv aes fakePrivWord1",
        "auth": f"snmp-server user {USER} {GROUP} 3 auth sha fakeAuthWord1",
    },
}

#: The word for v3 and for v2c on a group line.
_CISCO_VERSIONS = {
    "cisco_iosxe_cli": ("v3", "v2c"),
    "arista_eos": ("v3", "v2c"),
    "dell_os10": ("3", "2c"),
}

_VIEW = "snmp-server view ALL iso included"

#: Each form of the shared grammar: the lines above the user's (``{v3}``
#: and ``{v2c}`` are the grammar's words), the user's level, and the
#: grant, typed by hand.
CISCO_FORMS: dict[str, tuple[list[str], str, str]] = {
    "read every object": ([_VIEW, "snmp-server group G {v3} priv read ALL"], "priv", "read"),
    "read and write every object": (
        [_VIEW, "snmp-server group G {v3} priv read ALL write ALL"], "priv", "read-write",
    ),
    # A view to write and none to read: the user reads the platform's
    # default view, which the tree cannot say.
    "write and no read view": ([_VIEW, "snmp-server group G {v3} priv write ALL"], "priv", ""),
    "no read view": (["snmp-server group G {v3} priv"], "priv", ""),
    # No entry the user meets: RFC 3415 refuses it every object.
    "no group line": ([], "priv", "none"),
    # An entry of a weaker level is met by a stronger user.
    "an entry of a weaker level": ([_VIEW, "snmp-server group G {v3} auth read ALL"], "priv", "read"),
    # An entry of a stronger level is met by no weaker user.
    "an entry of a stronger level alone": (
        [_VIEW, "snmp-server group G {v3} priv read ALL"], "auth", "none",
    ),
    "the strongest entry a user at privacy meets": ([
        _VIEW,
        "snmp-server group G {v3} auth read ALL",
        "snmp-server group G {v3} priv read ALL write ALL",
    ], "priv", "read-write"),
    "the strongest entry a user at authentication meets": ([
        _VIEW,
        "snmp-server group G {v3} auth read ALL",
        "snmp-server group G {v3} priv read ALL write ALL",
    ], "auth", "read"),
    # A v2c line of the group is a community's: it grants a USM user
    # nothing.
    "a v2c line that writes": ([
        _VIEW,
        "snmp-server group G {v2c} read ALL write ALL",
        "snmp-server group G {v3} priv read ALL",
    ], "priv", "read"),
}


def _cisco_text(codec: str, form: str) -> str:
    lines, level, _grant = CISCO_FORMS[form]
    v3, v2c = _CISCO_VERSIONS[codec]
    return "\n".join([
        "hostname r1",
        *(line.format(v3=v3, v2c=v2c) for line in lines),
        _CISCO_USERS[codec][level],
    ]) + "\n"


#: NX-OS: the group is a role.  ``network-admin`` reads and writes every
#: object, ``network-operator`` reads it (Cisco, "Configuring User
#: Accounts and RBAC", the predefined roles); another role is one the
#: config defines, which the tree cannot say.
NXOS_FORMS = {
    "network-admin": "read-write",
    "network-operator": "read",
    "G": "",
}


def _nxos_text(role: str) -> str:
    return "\n".join([
        "hostname r1",
        f"snmp-server user {USER} {role} auth sha fakeAuthWord1 priv aes-128 fakePrivWord1",
    ]) + "\n"


_JUNOS_USERS = {
    "priv": [
        f'set snmp v3 usm local-engine user {USER} authentication-sha '
        'authentication-password "fakeAuthWord1"',
        f'set snmp v3 usm local-engine user {USER} privacy-aes128 '
        'privacy-password "fakePrivWord1"',
    ],
    "auth": [
        f'set snmp v3 usm local-engine user {USER} authentication-sha '
        'authentication-password "fakeAuthWord1"',
    ],
}
_JUNOS_GROUP = f"set snmp v3 vacm security-to-group security-model usm security-name {USER} group G"
_JUNOS_VIEW = "set snmp view ALL oid .1 include"


def _access(model: str, level: str, what: str) -> str:
    return (
        f"set snmp v3 vacm access group G default-context-prefix "
        f"security-model {model} security-level {level} {what}"
    )


#: Each Junos form: the access entries and views, the user's level, and
#: the grant, typed by hand (Juniper, "Access Privileges for an SNMP
#: Group").
JUNOS_FORMS: dict[str, tuple[list[str], str, str]] = {
    "read every object": ([_JUNOS_VIEW, _access("usm", "privacy", "read-view ALL")], "priv", "read"),
    "read and write every object": ([
        _JUNOS_VIEW,
        _access("usm", "privacy", "read-view ALL"),
        _access("usm", "privacy", "write-view ALL"),
    ], "priv", "read-write"),
    "a notify view and no read view": (
        [_JUNOS_VIEW, _access("usm", "privacy", "notify-view ALL")], "priv", "",
    ),
    "no access entry": ([], "priv", "none"),
    "an entry of a weaker level": (
        [_JUNOS_VIEW, _access("usm", "authentication", "read-view ALL")], "priv", "read",
    ),
    "an entry of a stronger level alone": (
        [_JUNOS_VIEW, _access("usm", "privacy", "read-view ALL")], "auth", "none",
    ),
    "the strongest entry a user meets": ([
        _JUNOS_VIEW,
        _access("usm", "authentication", "read-view ALL"),
        _access("usm", "privacy", "read-view ALL"),
        _access("usm", "privacy", "write-view ALL"),
    ], "priv", "read-write"),
    # ``any`` takes USM.
    "a model of any": ([_JUNOS_VIEW, _access("any", "privacy", "read-view ALL")], "priv", "read"),
    # Of two entries of one level, the one of the user's own model is
    # the one met (RFC 3415, ``vacmAccessTable``: a specific model is
    # preferred to ``any``).
    "usm over any at one level": ([
        _JUNOS_VIEW,
        _access("any", "privacy", "read-view ALL"),
        _access("any", "privacy", "write-view ALL"),
        _access("usm", "privacy", "read-view ALL"),
    ], "priv", "read"),
    # An entry of v2c is a community's.
    "an entry of v2c": ([_JUNOS_VIEW, _access("v2c", "none", "read-view ALL")], "priv", "none"),
}


def _junos_text(form: str) -> str:
    lines, level, _grant = JUNOS_FORMS[form]
    return "\n".join([
        "set system host-name r1", *_JUNOS_USERS[level], _JUNOS_GROUP, *lines,
    ]) + "\n"


_VYOS_USERS = {
    "priv": [
        f"set service snmp v3 user {USER} auth plaintext-password fakeAuthWord1",
        f"set service snmp v3 user {USER} auth type sha",
        f"set service snmp v3 user {USER} privacy plaintext-password fakePrivWord1",
        f"set service snmp v3 user {USER} privacy type aes",
    ],
    "auth": [
        f"set service snmp v3 user {USER} auth plaintext-password fakeAuthWord1",
        f"set service snmp v3 user {USER} auth type sha",
    ],
}
_VYOS_VIEW = "set service snmp v3 view ALL oid 1"

#: Each VyOS form: the group's statements and views, the user's level,
#: and the grant, typed by hand.  A group reads its one view, writes it
#: in ``mode rw``, and is met by a user of its ``seclevel`` or stronger
#: (VyOS documentation, "SNMP").
VYOS_FORMS: dict[str, tuple[list[str], str, str]] = {
    "read every object": ([
        "set service snmp v3 group G mode ro",
        "set service snmp v3 group G view ALL",
        _VYOS_VIEW,
    ], "priv", "read"),
    "read and write every object": ([
        "set service snmp v3 group G mode rw",
        "set service snmp v3 group G seclevel priv",
        "set service snmp v3 group G view ALL",
        _VYOS_VIEW,
    ], "priv", "read-write"),
    "a seclevel a user at privacy meets": ([
        "set service snmp v3 group G mode ro",
        "set service snmp v3 group G seclevel auth",
        "set service snmp v3 group G view ALL",
        _VYOS_VIEW,
    ], "priv", "read"),
    "a seclevel a user at authentication does not meet": ([
        "set service snmp v3 group G mode ro",
        "set service snmp v3 group G seclevel priv",
        "set service snmp v3 group G view ALL",
        _VYOS_VIEW,
    ], "auth", "none"),
    "no group statement": ([], "priv", "none"),
}


def _vyos_text(form: str) -> str:
    lines, level, _grant = VYOS_FORMS[form]
    return "\n".join([
        "set system host-name r1",
        *_VYOS_USERS[level],
        f"set service snmp v3 user {USER} group G",
        *lines,
    ]) + "\n"


#: Every form of every source: ``(codec, text, grant)``.
PARSE_CASES: dict[str, tuple[str, str, str]] = {
    **{
        f"{codec}: {form}": (codec, _cisco_text(codec, form), CISCO_FORMS[form][2])
        for codec in _CISCO_USERS for form in CISCO_FORMS
    },
    **{
        f"cisco_nxos: {role}": ("cisco_nxos", _nxos_text(role), grant)
        for role, grant in NXOS_FORMS.items()
    },
    **{
        f"juniper_junos: {form}": ("juniper_junos", _junos_text(form), JUNOS_FORMS[form][2])
        for form in JUNOS_FORMS
    },
    **{
        f"vyos: {form}": ("vyos", _vyos_text(form), VYOS_FORMS[form][2])
        for form in VYOS_FORMS
    },
}


def _users(codec: str, text: str) -> list[tuple[str, str]]:
    tree = get_codec(codec).parse(text)
    return [(u.name, u.group_access) for u in (tree.snmp.v3_users if tree.snmp else [])]


@pytest.mark.parametrize("case", sorted(PARSE_CASES))
def test_each_form_states_its_grant(case: str) -> None:
    codec, text, grant = PARSE_CASES[case]
    assert _users(codec, text) == [(USER, grant)]


# ---------------------------------------------------------------------------
# (b) What each target writes, read as text
# ---------------------------------------------------------------------------

#: What a grant gives a user, as the readers below give it.
KINDS = {"read": {"read"}, "read-write": {"read", "write"}}

_EVERY = {"iso", "1", ".1"}

#: The numbers under ``iso`` (ISO/IEC 9834-1 gives it these four): the
#: view of every object on OS10, whose guide has a subtree as a number
#: in dotted form and shows no name there.
_IN_NUMBERS = {"1.0", "1.1", "1.2", "1.3"}


def _cisco_reader(v3: str) -> Callable[[str], tuple[str, dict[str, set[str]]]]:
    """A reader of the grammar IOS-XE, EOS and OS10 share: the group the
    user's line names, and what each group's line at the privacy level
    grants, counting only a view of the root, included: the word for it,
    or on OS10 (``3``) the four numbers under it."""

    def read(text: str) -> tuple[str, dict[str, set[str]]]:
        held: dict[str, set[str]] = {}
        for m in re.finditer(r"^snmp-server view (\S+) (\S+) included$", text, re.M):
            held.setdefault(m.group(1), set()).add(m.group(2))
        views = {
            name for name, subtrees in held.items()
            if (subtrees == _IN_NUMBERS if v3 == "3" else subtrees <= _EVERY)
        }
        grants: dict[str, set[str]] = {}
        for m in re.finditer(rf"^snmp-server group (\S+) {v3} priv(.*)$", text, re.M):
            words = m.group(2).split()
            kinds = grants.setdefault(m.group(1), set())
            for kind, view in itertools.pairwise(words):
                if kind in ("read", "write") and view in views:
                    kinds.add(kind)
        m = re.search(rf"^snmp-server user {USER} (\S+) {v3} ", text, re.M)
        return (m.group(1) if m else "", grants)

    return read


#: NX-OS's built-in roles, and what each grants (as :data:`NXOS_FORMS`).
_ROLES = {"network-admin": {"read", "write"}, "network-operator": {"read"}}


def _nxos_reader(text: str) -> tuple[str, dict[str, set[str]]]:
    m = re.search(rf"^snmp-server user {USER} (\S+) auth ", text, re.M)
    return (m.group(1) if m else "", dict(_ROLES))


def _junos_reader(text: str) -> tuple[str, dict[str, set[str]]]:
    views = {
        m.group(1) for m in re.finditer(r"^set snmp view (\S+) oid (\S+) include$", text, re.M)
        if m.group(2) in _EVERY
    }
    grants: dict[str, set[str]] = {}
    for m in re.finditer(
        r"^set snmp v3 vacm access group (\S+) default-context-prefix "
        r"security-model usm security-level privacy (read|write)-view (\S+)$",
        text, re.M,
    ):
        kinds = grants.setdefault(m.group(1), set())
        if m.group(3) in views:
            kinds.add(m.group(2))
    m = re.search(
        rf"^set snmp v3 vacm security-to-group security-model usm security-name {USER} group (\S+)$",
        text, re.M,
    )
    return (m.group(1) if m else "", grants)


def _vyos_reader(text: str) -> tuple[str, dict[str, set[str]]]:
    """VyOS prints a node's children in order of their names: a group's
    ``mode``, ``seclevel`` and ``view``; a view's ``oid`` nodes."""
    views = {
        m.group(1) for m in re.finditer(r"^\s*view (\S+) \{\n\s*oid 1 \{\n\s*\}\n\s*\}$", text, re.M)
    }
    grants: dict[str, set[str]] = {}
    for m in re.finditer(
        r"^\s*group (\S+) \{\n\s*mode (ro|rw)\n\s*seclevel priv\n\s*view (\S+)\n\s*\}$",
        text, re.M,
    ):
        kinds = grants.setdefault(m.group(1), set())
        if m.group(3) in views:
            kinds |= {"read", "write"} if m.group(2) == "rw" else {"read"}
    m = re.search(rf"^\s*user {USER} \{{\n(?:\s*[^}}\n]*\n)*?\s*group (\S+)\n", text, re.M)
    return (m.group(1) if m else "", grants)


#: The targets that declare groups, each with its reader.
READERS: dict[str, Callable[[str], tuple[str, dict[str, set[str]]]]] = {
    "cisco_iosxe_cli": _cisco_reader("v3"),
    "arista_eos": _cisco_reader("v3"),
    "dell_os10": _cisco_reader("3"),
    "cisco_nxos": _nxos_reader,
    "juniper_junos": _junos_reader,
    "vyos": _vyos_reader,
}
TARGETS = sorted(READERS)


def _said(text: str, user: str = USER) -> list[str]:
    """The lines that name *user* and ask for a check."""
    alone = re.compile(r"(?<![\w.-])" + re.escape(user) + r"(?![\w.-])")
    return [line.strip() for line in text.splitlines() if alone.search(line) and "review:" in line]


def _problems(target: str, text: str, grant: str, group: str = GROUP) -> list[str]:
    """What is wrong with *text*, a target's output for a user in
    *group* whose group grants it *grant*."""
    named, grants = READERS[target](text)
    said = _said(text)
    problems = []
    if grant == "none" and target != "cisco_nxos":
        # In its group, of which the output declares nothing: refused
        # every object there as on the source, and nothing to check.
        if named != group:
            problems.append(f"the user is in {named!r}")
        if named in grants:
            problems.append(f"the group {named!r} is declared, granting {grants[named]}")
        if said:
            problems.append(f"a line asks for a check: {said}")
    elif grant in KINDS:
        if named != (group if target != "cisco_nxos" else named):
            problems.append(f"the user is in {named!r}")
        if grants.get(named) != KINDS[grant]:
            problems.append(f"its group grants {grants.get(named)}, not {KINDS[grant]}")
        if said:
            problems.append(f"a line asks for a check: {said}")
    else:
        if target != "cisco_nxos" and named in grants:
            problems.append(f"the group {named!r} is declared, granting {grants[named]}")
        if target == "cisco_nxos" and named in _ROLES:
            problems.append(f"the user is in the built-in role {named!r}")
        if len(said) != 1:
            problems.append(f"the lines that ask for a check are {said}")
    return problems


def _tree(grant: str, group: str = GROUP, source: str = "cisco_iosxe_cli") -> CanonicalIntent:
    return CanonicalIntent(hostname="r1", source_vendor=source, snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name=USER, group=group, group_access=grant,
            auth_protocol="sha", auth_passphrase="fakeAuthWord1", auth_kind="plaintext",
            priv_protocol="aes", priv_passphrase="fakePrivWord1", priv_kind="plaintext",
        ),
    ]))


@functools.cache
def _rendered(target: str, grant: str, group: str = GROUP) -> str:
    return get_codec(target).render(_tree(grant, group))


@pytest.mark.parametrize("grant", ["read", "read-write", "none", ""])
@pytest.mark.parametrize("target", TARGETS)
def test_each_target_declares_the_grant_or_says_it_cannot(target: str, grant: str) -> None:
    assert _problems(target, _rendered(target, grant), grant) == []


@pytest.mark.parametrize("grant", ["read", "read-write", "none"])
@pytest.mark.parametrize("target", TARGETS)
def test_each_target_reads_its_own_output_back(target: str, grant: str) -> None:
    """NX-OS's group is a role, and a role the config does not define
    states no grant: a user that meets no entry comes back as that."""
    back = "" if (target, grant) == ("cisco_nxos", "none") else grant
    assert _users(target, _rendered(target, grant)) == [(USER, back)]


@pytest.mark.parametrize("role", sorted(_ROLES))
def test_a_group_named_as_a_role_with_no_grant_is_no_user_on_nxos(role: str) -> None:
    """Written in it, the user would have the role's access."""
    text = _rendered("cisco_nxos", "", role)
    assert _users("cisco_nxos", text) == []
    assert len(_said(text)) == 1


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "juniper_junos", "vyos"])
def test_two_users_of_one_group_and_level_are_given_the_narrower_grant(target: str) -> None:
    """One group at one level is one declaration: a user that writes
    and one that only reads are both given read, and the one that writes
    loses it -- the narrower side."""
    tree = _tree("read")
    tree.snmp.v3_users.append(tree.snmp.v3_users[0].model_copy(
        update={"name": "mon2", "group_access": "read-write"},
    ))
    named, grants = READERS[target](get_codec(target).render(tree))
    assert (named, grants.get(named)) == (GROUP, {"read"})


def test_vyos_declares_a_group_once_at_the_weaker_level() -> None:
    """A VyOS group has one ``seclevel``: a group whose users are at two
    levels is declared at the weaker, which each of them meets."""
    priv = _tree("read").snmp.v3_users[0]
    auth = priv.model_copy(update={"name": "mon2", "priv_protocol": "", "priv_passphrase": ""})
    assert vyos_render._v3_groups([priv, auth]) == {GROUP: ("auth", "read")}


@pytest.mark.parametrize(("target", "source"), [("juniper_junos", "juniper_junos"), ("vyos", "vyos")])
def test_between_two_configs_of_one_platform_no_line_is_written(target: str, source: str) -> None:
    """From Junos or VyOS, a user whose group's grant the tree does not
    state is in a group that grants it nothing to read (or, on Junos, in
    none), and is written as it was."""
    tree = _tree("", source=source)
    assert _said(get_codec(target).render(tree)) == []
    tree.snmp.v3_users[0].group = ""
    if target == "juniper_junos":
        assert _said(get_codec(target).render(tree)) == []


def test_onto_junos_a_user_in_no_group_is_said() -> None:
    tree = _tree("", group="")
    assert len(_said(get_codec("juniper_junos").render(tree))) == 1


def _user(name: str, grant: str, level: str, group: str = GROUP) -> CanonicalSNMPv3User:
    keys = {"auth_protocol": "sha", "auth_passphrase": "fakeAuthWord1", "auth_kind": "plaintext"}
    if level == "priv":
        keys |= {"priv_protocol": "aes", "priv_passphrase": "fakePrivWord1", "priv_kind": "plaintext"}
    return CanonicalSNMPv3User(name=name, group=group, group_access=grant, **keys)


def _of(*users: CanonicalSNMPv3User) -> CanonicalIntent:
    return CanonicalIntent(
        hostname="r1", source_vendor="cisco_iosxe_cli",
        snmp=CanonicalSNMP(v3_users=list(users)),
    )


#: The text of a declaration of the group at the authentication level,
#: in each grammar that keys a group by its level.
_AT_AUTH = {
    "cisco_iosxe_cli": f"snmp-server group {GROUP} v3 auth",
    "arista_eos": f"snmp-server group {GROUP} v3 auth",
    "dell_os10": f"snmp-server group {GROUP} 3 auth",
    "juniper_junos": f"access group {GROUP} default-context-prefix security-model usm "
                     "security-level authentication",
    "vyos": "seclevel auth",
}


@pytest.mark.parametrize("grant", ["", "none"])
@pytest.mark.parametrize("target", sorted(_AT_AUTH))
def test_no_entry_is_declared_that_a_user_of_no_grant_meets(target: str, grant: str) -> None:
    """A user that writes at the privacy level, one at the
    authentication level whose grant the tree does not state, or states
    as none, and one at the authentication level that writes, in one
    group: an entry at the authentication level would grant the second
    what the source did not.  It is not declared; the first keeps its
    own, the second is said where its grant is not stated, and the third
    meets nothing, and says so.  VyOS writes no user without privacy
    and says each in its place."""
    text = get_codec(target).render(_of(
        _user("w1", "read-write", "priv"), _user("u1", grant, "auth"), _user("w2", "read-write", "auth"),
    ))
    assert _AT_AUTH[target] not in text
    u1_said = 1 if grant == "" or target == "vyos" else 0
    assert [len(_said(text, name)) for name in ("w1", "u1", "w2")] == [0, u1_said, 1]
    expected = {"w1": "read-write"} if target == "vyos" else {"w1": "read-write", "u1": "none", "w2": "none"}
    assert dict(_users(target, text)) == expected


@pytest.mark.parametrize("target", sorted(_AT_AUTH))
def test_a_group_of_two_levels_and_two_grants(target: str) -> None:
    """A user that writes at the privacy level and one that reads at
    the authentication level: where a group is keyed by its level both
    are declared.  VyOS keys a group by one level, and writes no user
    without privacy (the second is said in its place), so its groups
    are at the privacy level."""
    text = get_codec(target).render(_of(_user("w1", "read-write", "priv"), _user("r1", "read", "auth")))
    back = dict(_users(target, text))
    if target == "vyos":
        assert back == {"w1": "read-write"}
        assert [len(_said(text, name)) for name in ("w1", "r1")] == [0, 1]
    else:
        assert back == {"w1": "read-write", "r1": "read"}
        assert [len(_said(text, name)) for name in ("w1", "r1")] == [0, 0]


def test_a_user_that_meets_a_narrower_grant_says_so() -> None:
    """What a user meets is checked against its grant on every target
    (:func:`v3_group_not_declared`): handed entries that fold two
    levels into the narrower grant, as a grammar that keys a group by
    one level would, the user that writes is said."""
    writer = _user("w1", "read-write", "priv")
    assert v3_group_not_declared(writer, GROUP, "VyOS", declared=[(GROUP, "auth", "read")])
    assert v3_group_not_declared(writer, GROUP, "VyOS", declared=[(GROUP, "priv", "read-write")]) is None
    assert v3_group_not_declared(writer, GROUP, "VyOS", declared=[(GROUP + "2", "priv", "read-write")])


def test_a_user_that_meets_no_entry_is_said_only_where_it_would_meet_one() -> None:
    """A user whose group grants it no access is written with no line
    into a group of which the output declares nothing it meets; handed
    an entry it would meet, or a target whose group is not a VACM
    group, or no group to be written into, a line says so."""
    nobody = _user("n1", "none", "priv")
    assert v3_group_not_declared(nobody, GROUP, "VyOS", declared=[]) is None
    assert v3_group_not_declared(nobody, GROUP, "VyOS", declared=[(GROUP + "2", "priv", "read")]) is None
    met = v3_group_not_declared(nobody, GROUP, "VyOS", declared=[(GROUP, "auth", "read")])
    assert met and "grants it no access" in met and "read access to every object" in met
    assert v3_group_not_declared(nobody, GROUP, "Cisco NX-OS", no_entry_is_no_access=False)
    assert v3_group_not_declared(nobody, "", "VyOS", declared=[])


@pytest.mark.parametrize(("grant", "said"), [("", 1), ("none", 0)])
def test_onto_junos_a_user_in_no_group(grant: str, said: int) -> None:
    """Junos writes a user of no group in none (no ``vacm
    security-to-group`` line), which meets no entry: a user whose group
    grants it no access is as the source had it, and one whose grant the
    tree does not state is said."""
    text = get_codec("juniper_junos").render(_of(_user("u1", grant, "priv", group="")))
    assert len(_said(text, "u1")) == said
    assert not re.search(r"^set snmp v3 vacm security-to-group ", text, re.M)


@pytest.mark.parametrize(("source", "said"), [("cisco_iosxe_cli", 1), ("cisco_nxos", 0)])
def test_onto_nxos_a_user_in_no_group_is_said(source: str, said: int) -> None:
    """NX-OS writes a user of no group in no role, and NX-OS gives such
    a user a role of its own: from another platform, where the user's
    group grants it nothing the tree can say, a line says so; between
    two NX-OS configs the user is as the source had it."""
    tree = _of(_user("u1", "", "priv", group="")).model_copy(update={"source_vendor": source})
    text = get_codec("cisco_nxos").render(tree)
    assert len(_said(text, "u1")) == said
    assert re.search(r"^snmp-server user u1 auth ", text, re.M)


#: A protocol each target refuses a user for: ``(field, value)``.
_REFUSED_FOR = {
    "cisco_iosxe_cli": ("auth_protocol", "sha224"),
    "dell_os10": ("auth_protocol", "sha256"),
    "juniper_junos": ("priv_protocol", "aes192"),
}


@pytest.mark.parametrize("target", sorted(_REFUSED_FOR))
def test_what_is_declared_is_what_each_user_is_checked_against(target: str) -> None:
    """A user that writes and one that reads, in one group at one
    level, and the second refused by the target for its protocol: the
    entry is decided over both, as each user is checked against it, so
    the output declares the narrower grant, and the user that writes
    says that it meets it.  Decided over the written users alone, the
    output declared what the first was granted while its line said it
    met less."""
    field, value = _REFUSED_FOR[target]
    refused = _user("r1", "read", "priv").model_copy(update={field: value})
    text = get_codec(target).render(_of(_user("w1", "read-write", "priv"), refused))
    back = dict(_users(target, text))
    assert back == {"w1": "read"}
    assert len(_said(text, "w1")) == 1
    assert "read access to every object" in _said(text, "w1")[0]


@pytest.mark.parametrize(("target", "default"), [
    ("cisco_iosxe_cli", "v3group"), ("arista_eos", "v3group"), ("dell_os10", "netadmin"),
])
def test_a_user_of_no_group_is_counted_in_the_group_it_is_written_into(
    target: str, default: str,
) -> None:
    """A target writes a user of no group into a group of its own name;
    a user of the source's group of that name is not declared a grant
    the other would meet."""
    text = get_codec(target).render(_of(
        _user("r1", "read", "priv", group=default), _user("u1", "", "priv", group=""),
    ))
    assert f"snmp-server group {default} " not in text
    assert [len(_said(text, name)) for name in ("r1", "u1")] == [1, 1]


# ---------------------------------------------------------------------------
# (c) Every source onto every target that declares groups
# ---------------------------------------------------------------------------

#: A user whose group reads every object, and one whose group reads and
#: writes it, in each source's grammar: ``(text, the group's name)``.
SOURCE_TEXTS: dict[str, dict[str, tuple[str, str]]] = {
    **{
        codec: {
            "read": (_cisco_text(codec, "read every object"), GROUP),
            "read-write": (_cisco_text(codec, "read and write every object"), GROUP),
        }
        for codec in _CISCO_USERS
    },
    "cisco_nxos": {
        "read": (_nxos_text("network-operator"), "network-operator"),
        "read-write": (_nxos_text("network-admin"), "network-admin"),
    },
    "juniper_junos": {
        "read": (_junos_text("read every object"), GROUP),
        "read-write": (_junos_text("read and write every object"), GROUP),
    },
    "vyos": {
        "read": (_vyos_text("read every object"), GROUP),
        "read-write": (_vyos_text("read and write every object"), GROUP),
    },
}


@functools.cache
def _plan(source: str, text: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


@pytest.mark.parametrize("grant", ["read", "read-write"])
@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("source", sorted(SOURCE_TEXTS))
def test_every_source_onto_every_target(source: str, target: str, grant: str) -> None:
    text, group = SOURCE_TEXTS[source][grant]
    rendered = _plan(source, text, target).rendered or ""
    assert _problems(target, rendered, grant, group) == []
    assert _users(target, rendered) == [(USER, grant)]


#: A user whose group grants it no access, in each grammar that can say
#: so: a group the config does not declare.  (An NX-OS group is a role,
#: and every role grants something.)
NO_ACCESS_TEXTS = {
    **{codec: _cisco_text(codec, "no group line") for codec in _CISCO_USERS},
    "juniper_junos": _junos_text("no access entry"),
    "vyos": _vyos_text("no group statement"),
}


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("source", sorted(NO_ACCESS_TEXTS))
def test_a_user_that_meets_no_entry_onto_every_target(source: str, target: str) -> None:
    """Written into its group, which the output does not declare, the
    user is refused every object as it was on the source: no line, and
    the job is not held for it.  NX-OS writes it in a role, which
    grants something, and says so."""
    job = _plan(source, NO_ACCESS_TEXTS[source], target)
    rendered = job.rendered or ""
    assert _problems(target, rendered, "none") == []
    back = "" if target == "cisco_nxos" else "none"
    assert _users(target, rendered) == [(USER, back)]


@pytest.mark.parametrize("codec", sorted(_CISCO_USERS))
def test_between_two_configs_of_one_grammar_the_tree_tells_the_two_apart(codec: str) -> None:
    """A user in a group the config does not declare is written as it
    was, with no line; one whose group's entry names no read view reads
    the platform's default view, which the tree cannot say, and is
    still said."""
    for form, said in (("no group line", 0), ("no read view", 1)):
        rendered = _plan(codec, _cisco_text(codec, form), codec).rendered or ""
        assert len(_said(rendered)) == said, form
        assert f"snmp-server user {USER} {GROUP} " in rendered, form


# ---------------------------------------------------------------------------
# (d) Each check, handed what it is for
# ---------------------------------------------------------------------------

#: The line that defines the view of every object, in each grammar that
#: has one.
_VIEW_LINE = {
    "cisco_iosxe_cli": "snmp-server view all-objects iso included",
    "arista_eos": "snmp-server view all-objects iso included",
    "dell_os10": "snmp-server view all-objects 1.3 included",
    "juniper_junos": "set snmp view all-objects oid .1 include",
    "vyos": "oid 1 {",
}

#: An edit that makes a user that reads one that writes as well.
_TO_WRITE = {
    "cisco_iosxe_cli": ("read all-objects", "read all-objects write all-objects"),
    "arista_eos": ("read all-objects", "read all-objects write all-objects"),
    "dell_os10": ("read all-objects", "read all-objects write all-objects"),
    "cisco_nxos": ("network-operator", "network-admin"),
    "juniper_junos": (
        "read-view all-objects",
        "read-view all-objects\nset snmp v3 vacm access group G default-context-prefix "
        "security-model usm security-level privacy write-view all-objects",
    ),
    "vyos": ("mode ro", "mode rw"),
}


def _without(text: str, line: str) -> str:
    return "\n".join(ln for ln in text.splitlines() if ln.strip() != line)


class TestEachCheckFails:
    @pytest.mark.parametrize("target", sorted(_VIEW_LINE))
    def test_the_view_taken_out(self, target: str) -> None:
        text = _rendered(target, "read")
        assert _VIEW_LINE[target] in [ln.strip() for ln in text.splitlines()]
        assert _problems(target, _without(text, _VIEW_LINE[target]), "read")

    @pytest.mark.parametrize("subtree", sorted(_IN_NUMBERS))
    def test_a_line_of_the_os10_view_taken_out_or_named(self, subtree: str) -> None:
        text = _rendered("dell_os10", "read")
        line = f"snmp-server view all-objects {subtree} included"
        assert _problems("dell_os10", _without(text, line), "read")
        named = text.replace(line, "snmp-server view all-objects iso included")
        assert _problems("dell_os10", named, "read")

    @pytest.mark.parametrize("target", TARGETS)
    def test_a_write_given_to_a_user_that_reads(self, target: str) -> None:
        old, new = _TO_WRITE[target]
        text = _rendered(target, "read")
        assert old in text
        assert _problems(target, text.replace(old, new, 1), "read")

    @pytest.mark.parametrize("target", TARGETS)
    def test_a_user_that_writes_given_read(self, target: str) -> None:
        old, new = _TO_WRITE[target]
        text = _rendered(target, "read-write")
        if target == "juniper_junos":
            text = _without(text, new.splitlines()[1])
        else:
            text = text.replace(new.splitlines()[0], old, 1)
        assert _problems(target, text, "read-write")

    @pytest.mark.parametrize("target", TARGETS)
    def test_the_line_that_asks_for_a_check_taken_out(self, target: str) -> None:
        text = _rendered(target, "")
        [line] = _said(text)
        assert _problems(target, _without(text, line), "")

    @pytest.mark.parametrize("target", TARGETS)
    def test_a_line_that_asks_for_a_check_beside_a_grant(self, target: str) -> None:
        text = _rendered(target, "read")
        line = f"! snmpv3 user {USER} -- review: a line no grant needs"
        assert _problems(target, f"{line}\n{text}", "read")

    @pytest.mark.parametrize("target", sorted(set(TARGETS) - {"cisco_nxos"}))
    def test_a_line_beside_a_user_that_meets_no_entry(self, target: str) -> None:
        text = _rendered(target, "none")
        line = f"! snmpv3 user {USER} -- review: a line no grant needs"
        assert _problems(target, f"{line}\n{text}", "none")

    @pytest.mark.parametrize("target", sorted(set(TARGETS) - {"cisco_nxos"}))
    def test_a_group_declared_for_a_user_that_meets_no_entry(self, target: str) -> None:
        assert _problems(target, _rendered(target, "read"), "none")

    @pytest.mark.parametrize("target", sorted(set(TARGETS) - {"cisco_nxos"}))
    def test_a_group_declared_for_a_user_with_no_grant(self, target: str) -> None:
        declared = _rendered(target, "read")
        assert _problems(target, f"{_said(_rendered(target, ''))[0]}\n{declared}", "")

    def test_a_user_in_a_built_in_role_with_no_grant(self) -> None:
        text = _rendered("cisco_nxos", "read")
        line = _said(_rendered("cisco_nxos", ""))[0]
        assert _problems("cisco_nxos", f"{line}\n{text}", "")


# ---------------------------------------------------------------------------
# (e) The committed inputs
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

#: How many users the committed inputs of each source state each grant
#: for ("" where the source does not say).  NX-OS states a role for
#: most of its users (``network-admin``), and no group for the others;
#: two Junos users' group reads the root view, and two are in a group
#: with no access entry; and the other sources' users are in a group
#: the config does not state, which grants them no access.
GRANTS = {
    "arista_eos": {"none": 2},
    "cisco_iosxe_cli": {"read": 2},
    "cisco_nxos": {"read-write": 8, "": 4},
    "dell_os10": {"none": 2},
    "juniper_junos": {"read": 2, "none": 2},
    "vyos": {"none": 2},
}


def _committed() -> list[tuple[str, Path]]:
    found = []
    for directory in sorted((FIXTURES / "real").iterdir()):
        codec = DIR_TO_CODEC_NAME.get(directory.name)
        if codec in READERS and directory.is_dir():
            found += [(codec, path) for path in sorted(directory.iterdir())]
    for codec in READERS:
        directory = FIXTURES / "synthetic" / codec
        if directory.is_dir():
            found += [(codec, path) for path in sorted(directory.iterdir())]
    return [
        (codec, path) for codec, path in found
        if path.suffix.lower() in {".txt", ".cfg", ".conf", ".set"}
    ]


def test_the_committed_inputs() -> None:
    counted: dict[str, Counter[str]] = {}
    read = 0
    for codec, path in _committed():
        read += 1
        tree = get_codec(codec).parse(path.read_text(encoding="utf-8", errors="replace"))
        for user in tree.snmp.v3_users if tree.snmp else []:
            counted.setdefault(codec, Counter())[user.group_access] += 1
    assert read > 20
    assert {codec: dict(grants) for codec, grants in counted.items()} == GRANTS


# ---------------------------------------------------------------------------
# (f) RouterOS: no group and no view
# ---------------------------------------------------------------------------
#
# A RouterOS v3 user is a ``/snmp community`` entry.  It reads every
# object ("All SNMP data will be available to communities configured")
# and writes where it says ``write-access=yes``, ``no`` by default
# (MikroTik, SNMP).  A group of every object is written as that; a user
# whose grant the tree does not state is written under a line, since
# RouterOS would let it read every object.


def _routeros_access(text: str, user: str = USER) -> set[str] | None:
    """What the ``/snmp community`` entry of *user* grants, read from
    *text* by hand, or ``None`` where no entry names it."""
    section = ""
    for line in text.splitlines():
        words = line.split()
        if line.startswith("/"):
            section = line.strip()
            continue
        if section != "/snmp community" or not words or words[0] not in ("add", "set"):
            continue
        said = dict(w.split("=", 1) for w in words if "=" in w)
        if said.get("name", "").strip('"') != user:
            continue
        kinds = set()
        if said.get("read-access", "yes") in ("yes", "true"):
            kinds.add("read")
        if said.get("write-access", "no") in ("yes", "true"):
            kinds.add("write")
        return kinds
    return None


def _routeros_problems(text: str, grant: str) -> list[str]:
    """What is wrong with *text*, RouterOS's output for a user whose
    group grants it *grant*."""
    kinds = _routeros_access(text)
    if kinds is None:
        return ["no entry names the user"]
    said = _said(text)
    problems = []
    if grant in KINDS:
        if kinds != KINDS[grant]:
            problems.append(f"the entry grants {kinds}, not {KINDS[grant]}")
        if said:
            problems.append(f"a line asks for a check: {said}")
    else:
        if "write" in kinds:
            problems.append("the entry writes")
        if len(said) != 1:
            problems.append(f"the lines that ask for a check are {said}")
    return problems


@pytest.mark.parametrize("grant", ["read", "read-write", "none", ""])
def test_onto_routeros_the_entry_grants_what_the_group_did(grant: str) -> None:
    text = _rendered("mikrotik_routeros", grant)
    assert _routeros_problems(text, grant) == []
    back = get_codec("mikrotik_routeros").parse(text)
    assert [u.name for u in back.snmp.v3_users] == [USER]


@pytest.mark.parametrize("grant", ["read", "read-write"])
@pytest.mark.parametrize("source", sorted(SOURCE_TEXTS))
def test_every_source_onto_routeros(source: str, grant: str) -> None:
    text, _ = SOURCE_TEXTS[source][grant]
    rendered = _plan(source, text, "mikrotik_routeros").rendered or ""
    assert _routeros_problems(rendered, grant) == []


def test_between_two_routeros_configs_no_line_is_written() -> None:
    """The RouterOS parser states no grant, so a user from it is
    written as the entry was read, with no line."""
    text = get_codec("mikrotik_routeros").render(_tree("", source="mikrotik_routeros"))
    assert _said(text) == []
    assert _routeros_access(text) == {"read"}


# ---------------------------------------------------------------------------
# (g) FortiOS: no group, and read-only
# ---------------------------------------------------------------------------
#
# A FortiOS v3 user is an entry of ``config system snmp user``.  It
# answers queries unless it says ``set queries disable`` (``enable`` by
# default), and it never writes: "The FortiGate SNMP implementation is
# read-only" (Fortinet, "SNMP").  A group that reads is written as the
# user is; one that could write, or grants no access, or a grant the
# tree does not state, is written under a line.


def _fortios_access(text: str, user: str = USER) -> set[str] | None:
    """What the ``config system snmp user`` entry of *user* grants, read
    from *text* by hand, or ``None`` where no entry names it."""
    inside = False
    kinds: set[str] | None = None
    for line in text.splitlines():
        words = line.split()
        if line == "config system snmp user":
            inside = True
            continue
        if not inside:
            continue
        if line == "end":
            break
        if words == ["edit", f'"{user}"']:
            kinds = {"read"}
        elif kinds is not None:
            if words == ["next"]:
                break
            if words == ["set", "queries", "disable"]:
                kinds = set()
            if words[:2] == ["set", "queries"] and words[2:] not in (["enable"], ["disable"]):
                raise AssertionError(f"a queries line this reader does not know: {line!r}")
    return kinds


def _fortios_problems(text: str, grant: str) -> list[str]:
    """What is wrong with *text*, FortiOS's output for a user whose group
    grants it *grant*."""
    kinds = _fortios_access(text)
    if kinds is None:
        return ["no entry names the user"]
    said = _said(text)
    problems = []
    if kinds != {"read"}:
        problems.append(f"the entry grants {kinds}, not a read")
    if grant == "read":
        if said:
            problems.append(f"a line asks for a check: {said}")
    elif len(said) != 1:
        problems.append(f"the lines that ask for a check are {said}")
    elif grant == "read-write" and "read-only" not in said[0]:
        problems.append(f"the line does not say FortiGate SNMP is read-only: {said[0]}")
    return problems


@pytest.mark.parametrize("grant", ["read", "read-write", "none", ""])
def test_onto_fortios_a_grant_it_cannot_give_is_said(grant: str) -> None:
    text = _rendered("fortigate_cli", grant)
    assert _fortios_problems(text, grant) == []
    back = get_codec("fortigate_cli").parse(text)
    assert [u.name for u in back.snmp.v3_users] == [USER]


@pytest.mark.parametrize("grant", ["read", "read-write"])
@pytest.mark.parametrize("source", sorted(SOURCE_TEXTS))
def test_every_source_onto_fortios(source: str, grant: str) -> None:
    text, _ = SOURCE_TEXTS[source][grant]
    rendered = _plan(source, text, "fortigate_cli").rendered or ""
    assert _fortios_problems(rendered, grant) == []


def test_between_two_fortios_configs_no_line_is_written() -> None:
    """The FortiOS parser states no grant, so a user from it is written
    as the entry was read, with no line."""
    text = get_codec("fortigate_cli").render(_tree("", source="fortigate"))
    assert _said(text) == []
    assert _fortios_access(text) == {"read"}


class TestTheFortiOSCheckFails:
    @pytest.mark.parametrize("grant", ["read-write", "", "none"])
    def test_the_line_that_asks_for_a_check_taken_out(self, grant: str) -> None:
        text = _rendered("fortigate_cli", grant)
        [line] = _said(text)
        assert _fortios_problems(_without(text, line), grant)

    def test_a_line_given_to_a_user_that_reads(self) -> None:
        text = _rendered("fortigate_cli", "read")
        line = f"# snmpv3 user {USER} -- review: check it"
        assert _fortios_problems(text.replace(f'    edit "{USER}"', f'{line}\n    edit "{USER}"', 1), "read")

    def test_the_queries_turned_off(self) -> None:
        text = _rendered("fortigate_cli", "read")
        assert _fortios_problems(
            text.replace(f'    edit "{USER}"', f'    edit "{USER}"\n        set queries disable', 1),
            "read",
        )

    def test_the_entry_taken_out(self) -> None:
        text = _rendered("fortigate_cli", "read")
        assert _fortios_problems(text.replace(f'edit "{USER}"', 'edit "someone-else"', 1), "read")


class TestTheRouterOSCheckFails:
    def test_the_write_taken_out(self) -> None:
        text = _rendered("mikrotik_routeros", "read-write")
        assert " write-access=yes" in text
        assert _routeros_problems(text.replace(" write-access=yes", "", 1), "read-write")

    def test_a_write_given_to_a_user_that_reads(self) -> None:
        text = _rendered("mikrotik_routeros", "read")
        [line] = [ln for ln in text.splitlines() if f"name={USER} " in ln]
        assert _routeros_problems(text.replace(line, f"{line} write-access=yes", 1), "read")

    @pytest.mark.parametrize("grant", ["", "none"])
    def test_the_line_that_asks_for_a_check_taken_out(self, grant: str) -> None:
        text = _rendered("mikrotik_routeros", grant)
        [line] = _said(text)
        assert _routeros_problems(_without(text, line), grant)

    def test_the_entry_taken_out(self) -> None:
        text = _rendered("mikrotik_routeros", "read")
        [line] = [ln for ln in text.splitlines() if f"name={USER} " in ln]
        assert _routeros_problems(_without(text, line.strip()), "read")


# ---------------------------------------------------------------------------
# (h) AOS-CX: no group, and a level
# ---------------------------------------------------------------------------
#
# An AOS-CX v3 user has no group.  Its line ends with ``access-level ro``
# (it reads) or ``access-level rw`` (it reads and writes), and a user
# given no MIB view reaches every object (HPE, AOS-CX SNMP/MIB Guide of
# 10.13 and 10.16, ``snmpv3 user`` and "SNMP MIB view").  No guide says
# which a line that names no level has.  A group that reads is written
# ``ro``, one that writes ``rw``; a group that grants no access, or a
# grant the tree does not state, is written ``ro`` under a line.  Up to
# 0.8.2 no level was written, and a user that could write could not, in
# a job that said nothing.

#: The level written for each grant, typed from the guide.
_AOSCX_LEVEL = {"read": "ro", "read-write": "rw"}


def _aoscx_level(text: str, user: str = USER) -> str | None:
    """The ``access-level`` of *user*'s ``snmpv3 user`` line, read from
    *text* by hand (``""`` for a line that names none), or ``None``
    where no line names the user."""
    found = None
    for line in text.splitlines():
        words = line.split()
        if words[:3] != ["snmpv3", "user", user]:
            continue
        if found is not None:
            raise AssertionError(f"two lines name the user: {line!r}")
        if "view" in words[3:4]:
            raise AssertionError(f"a view this reader does not know: {line!r}")
        found = words[words.index("access-level") + 1] if "access-level" in words else ""
    return found


def _aoscx_problems(text: str, grant: str) -> list[str]:
    """What is wrong with *text*, AOS-CX's output for a user whose group
    grants it *grant*."""
    level = _aoscx_level(text)
    if level is None:
        return ["no line names the user"]
    said = _said(text)
    want = _AOSCX_LEVEL.get(grant, "ro")
    problems = []
    if level != want:
        problems.append(f"the user is written {level!r}, not {want!r}")
    if grant in _AOSCX_LEVEL:
        if said:
            problems.append(f"a line asks for a check: {said}")
    elif len(said) != 1:
        problems.append(f"the lines that ask for a check are {said}")
    return problems


@pytest.mark.parametrize("grant", ["read", "read-write", "none", ""])
def test_onto_aoscx_the_level_is_the_grant(grant: str) -> None:
    text = _rendered("aruba_aoscx", grant)
    assert _aoscx_problems(text, grant) == []
    # Read back as what the output grants: a user written ``ro`` reads.
    assert _users("aruba_aoscx", text) == [(USER, grant if grant in KINDS else "read")]


@pytest.mark.parametrize("grant", ["read", "read-write"])
@pytest.mark.parametrize("source", sorted(SOURCE_TEXTS))
def test_every_source_onto_aoscx(source: str, grant: str) -> None:
    text, _ = SOURCE_TEXTS[source][grant]
    rendered = _plan(source, text, "aruba_aoscx").rendered or ""
    assert _aoscx_problems(rendered, grant) == []


@pytest.mark.parametrize("source", sorted(NO_ACCESS_TEXTS))
def test_a_user_that_meets_no_entry_onto_aoscx(source: str) -> None:
    """AOS-CX has no user that reads nothing: it is written ``ro``, and
    said."""
    job = _plan(source, NO_ACCESS_TEXTS[source], "aruba_aoscx")
    assert _aoscx_problems(job.rendered or "", "none") == []
    assert job.status.value == "partial"


_AOSCX_USER = (
    f"snmpv3 user {USER} auth sha auth-pass plaintext fakeAuthWord1 "
    f"priv aes priv-pass plaintext fakePrivWord1"
)

#: Each AOS-CX form of a user, typed by hand, with the grant it states:
#: a level reads or writes every object, and a user given a view, or a
#: line that names no level (or one the switch has none of), states
#: none the tree can carry.
AOSCX_FORMS = {
    "ro": (f"{_AOSCX_USER} access-level ro", "read"),
    "rw": (f"{_AOSCX_USER} access-level rw", "read-write"),
    "no level": (_AOSCX_USER, ""),
    "a level and a view": (
        f"{_AOSCX_USER} access-level rw\nsnmpv3 user {USER} view fakeView1", "",
    ),
    "an unknown level": (f"{_AOSCX_USER} access-level rx", ""),
}


@pytest.mark.parametrize("form", sorted(AOSCX_FORMS))
def test_each_aoscx_form_states_its_grant(form: str) -> None:
    line, grant = AOSCX_FORMS[form]
    text = f"hostname s1\nsnmp-server vrf default\n{line}\n"
    assert _users("aruba_aoscx", text) == [(USER, grant)]


@pytest.mark.parametrize("form", sorted(AOSCX_FORMS))
def test_between_two_aoscx_configs_no_line_is_written(form: str) -> None:
    """A user from AOS-CX is written at the level it was read with, or
    with none, as it was."""
    line, grant = AOSCX_FORMS[form]
    text = f"hostname s1\nsnmp-server vrf default\n{line}\n"
    rendered = _plan("aruba_aoscx", text, "aruba_aoscx").rendered or ""
    assert _said(rendered) == []
    assert _aoscx_level(rendered) == _AOSCX_LEVEL.get(grant, "")


class TestTheAOSCXCheckFails:
    def test_the_level_taken_out(self) -> None:
        text = _rendered("aruba_aoscx", "read-write")
        assert _aoscx_problems(text.replace(" access-level rw", "", 1), "read-write")

    def test_a_write_given_to_a_user_that_reads(self) -> None:
        text = _rendered("aruba_aoscx", "read")
        assert _aoscx_problems(text.replace(" access-level ro", " access-level rw", 1), "read")

    @pytest.mark.parametrize("grant", ["", "none"])
    def test_the_line_that_asks_for_a_check_taken_out(self, grant: str) -> None:
        text = _rendered("aruba_aoscx", grant)
        [line] = _said(text)
        assert _aoscx_problems(_without(text, line), grant)

    @pytest.mark.parametrize("grant", ["", "none"])
    def test_a_write_given_to_a_user_of_no_grant(self, grant: str) -> None:
        text = _rendered("aruba_aoscx", grant)
        assert _aoscx_problems(text.replace(" access-level ro", " access-level rw", 1), grant)

    def test_the_user_taken_out(self) -> None:
        text = _rendered("aruba_aoscx", "read")
        assert _aoscx_problems(text.replace(f"snmpv3 user {USER} ", "snmpv3 user someone-else ", 1), "read")


# ---------------------------------------------------------------------------
# (i) AOS-S: four groups of its own
# ---------------------------------------------------------------------------
#
# AOS-S has four groups for SNMPv3 users and no way to add or change one
# (Aruba, AOS-S 16.10 and 16.11 Management and Configuration Guide,
# "Group access levels").  ``managerpriv`` (authentication and privacy)
# and ``managerauth`` (authentication) read every object and write every
# object but three VACM tables; ``operatorauth`` (authentication) and
# ``operatornoauth`` (none) read every object but the security MIB, the
# TFTP mode, the USM user table, the community table and the VACM
# tables, and write the samplingProbe MIB.  No group reads every object
# and writes nothing, and no group writes the VACM tables.  A group that
# reads and writes is written as the manager group of the user's level;
# one that reads, as the operator group of its level, under a line; a
# user with no authentication, in ``operatornoauth`` under a line; a
# group that grants no access, or a grant the tree does not state, in no
# group, under a line, since what the switch gives a user in no group is
# not in the guide.  Up to 0.8.2 every user from another platform was in
# no group.

#: Each group of the switch, and the level a user of it must have,
#: typed from the guide's table.
_AOSS_GROUPS = {
    "managerpriv": "priv",
    "managerauth": "auth",
    "operatorauth": "auth",
    "operatornoauth": "noauth",
}

#: For each level of a user and each grant, the group it is written in
#: and whether a line asks for a check, typed by hand.
AOSS_GROUP_OF = {
    ("priv", "read-write"): ("managerpriv", False),
    ("auth", "read-write"): ("managerauth", False),
    ("noauth", "read-write"): ("operatornoauth", True),
    ("priv", "read"): ("operatorauth", True),
    ("auth", "read"): ("operatorauth", True),
    ("noauth", "read"): ("operatornoauth", True),
    **{(level, grant): ("", True) for level in ("priv", "auth", "noauth") for grant in ("none", "")},
}


def _aoss_groups(text: str, user: str = USER) -> list[str]:
    """Each group *text* binds *user* to, read by hand."""
    return [
        m.group(1) for m in re.finditer(
            rf'^snmpv3 group "([^"]+)" user "{re.escape(user)}" sec-model ver3$', text, re.M,
        )
    ]


def _aoss_problems(text: str, grant: str, level: str = "priv") -> list[str]:
    """What is wrong with *text*, AOS-S's output for a user of *level*
    whose group grants it *grant*."""
    if not re.search(rf'^snmpv3 user "{re.escape(USER)}"', text, re.M):
        return ["no line names the user"]
    group, asks = AOSS_GROUP_OF[(level, grant)]
    groups = _aoss_groups(text)
    said = _said(text)
    problems = []
    if groups != ([group] if group else []):
        problems.append(f"the user is in {groups}, not {group or 'none'}")
    for name in groups:
        if name not in _AOSS_GROUPS:
            problems.append(f"{name!r} is no group of the switch")
    if len(said) != asks:
        problems.append(f"the lines that ask for a check are {said}")
    if said and group.startswith("operator") and "samplingProbe" not in said[0]:
        problems.append(f"the line does not say what the operator group writes: {said[0]}")
    return problems


def _aoss_tree(level: str, grant: str) -> CanonicalIntent:
    user = CanonicalSNMPv3User(name=USER, group=GROUP, group_access=grant)
    if level != "noauth":
        user = _user(USER, grant, level)
    return _of(user)


@pytest.mark.parametrize(("level", "grant"), sorted(AOSS_GROUP_OF))
def test_onto_aoss_the_group_is_the_grant_at_the_users_level(level: str, grant: str) -> None:
    text = get_codec("aruba_aoss").render(_aoss_tree(level, grant))
    assert _aoss_problems(text, grant, level) == []


@pytest.mark.parametrize("grant", ["read", "read-write"])
@pytest.mark.parametrize("source", sorted(SOURCE_TEXTS))
def test_every_source_onto_aoss(source: str, grant: str) -> None:
    text, _ = SOURCE_TEXTS[source][grant]
    rendered = _plan(source, text, "aruba_aoss").rendered or ""
    assert _aoss_problems(rendered, grant) == []


@pytest.mark.parametrize("source", sorted(NO_ACCESS_TEXTS))
def test_a_user_that_meets_no_entry_onto_aoss(source: str) -> None:
    job = _plan(source, NO_ACCESS_TEXTS[source], "aruba_aoss")
    assert _aoss_problems(job.rendered or "", "none") == []
    assert job.status.value == "partial"


@pytest.mark.parametrize("group", sorted(_AOSS_GROUPS))
def test_the_aoss_parser_states_no_grant_for_its_groups(group: str) -> None:
    """No group of the switch reads or writes every object, so a user
    from AOS-S is said on another platform rather than given more than
    it had."""
    text = (
        'hostname "s1"\nsnmpv3 enable\n'
        f'snmpv3 user "{USER}" auth sha "fakeAuthWord1" priv aes "fakePrivWord1"\n'
        f'snmpv3 group "{group}" user "{USER}" sec-model ver3\n'
    )
    assert _users("aruba_aoss", text) == [(USER, "")]


class TestTheAOSSCheckFails:
    def test_the_group_taken_out(self) -> None:
        text = get_codec("aruba_aoss").render(_aoss_tree("priv", "read-write"))
        [line] = [ln for ln in text.splitlines() if ln.startswith("snmpv3 group ")]
        assert _aoss_problems(_without(text, line), "read-write")

    def test_a_manager_group_given_to_a_user_that_reads(self) -> None:
        text = get_codec("aruba_aoss").render(_aoss_tree("priv", "read"))
        assert _aoss_problems(text.replace('"operatorauth"', '"managerpriv"', 1), "read")

    def test_a_group_of_another_level(self) -> None:
        text = get_codec("aruba_aoss").render(_aoss_tree("auth", "read-write"))
        assert _aoss_problems(text.replace('"managerauth"', '"managerpriv"', 1), "read-write", "auth")

    def test_a_group_the_switch_does_not_have(self) -> None:
        text = get_codec("aruba_aoss").render(_aoss_tree("priv", "read-write"))
        assert _aoss_problems(text.replace('"managerpriv"', f'"{GROUP}"', 1), "read-write")

    @pytest.mark.parametrize("grant", ["read", "", "none"])
    def test_the_line_that_asks_for_a_check_taken_out(self, grant: str) -> None:
        text = get_codec("aruba_aoss").render(_aoss_tree("priv", grant))
        [line] = _said(text)
        assert _aoss_problems(_without(text, line), grant)

    def test_a_line_that_does_not_say_what_the_operator_group_writes(self) -> None:
        text = get_codec("aruba_aoss").render(_aoss_tree("priv", "read"))
        [line] = _said(text)
        assert _aoss_problems(text.replace(line, line.replace("samplingProbe", "fakeMib"), 1), "read")

    def test_a_group_given_to_a_user_of_no_grant(self) -> None:
        text = get_codec("aruba_aoss").render(_aoss_tree("priv", ""))
        added = f'snmpv3 group "operatorauth" user "{USER}" sec-model ver3'
        assert _aoss_problems(f"{text}\n{added}\n", "")
