"""A role a config defines for itself is not translated, and is said.

The tree holds a local user's role as a NAME (``_roles.py``): an
account onto its own platform names the role it named, and onto
another is given a built-in role chosen from its privilege level.  What
a role ALLOWS -- a Junos login class, an EOS or NX-OS role, an AOS-CX
user group, an OS10 userrole, a FortiOS admin profile, an IOS XR task
and user group, a RouterOS user group -- the tree does not hold, so the
definition is not in any output.  It is one of the sections each job
lists as not translated (AOS-CX: a line the parser does not read), and
onto its own platform the account still names it, so the operator makes
the role on the device before the account is loaded.

That was said only in the list of sections, and a job onto its own
platform said ``completed`` over an account a device refuses to load:
it names a role the output does not define.  The parser now names the
roles its config defines (``CanonicalIntent.roles_defined``: names
only; what a role grants stays a row), and onto its own platform the
account is written under a review line that names the role, and the
job is ``partial``.  Onto another platform the account is given a
built-in role, and no line is written.  RouterOS writes only its
built-in groups, from its own configs too, so its parser names none.

Pinned here for each platform, from a config typed by hand: the row,
the names, the line and the account's line in the output of a job onto
its own platform, no line onto another or for a built-in role, and a
tree stored before the names were kept.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: Codec: (a config that defines the role ``ops`` and an account
#: ``bob`` that names it; the row its parser gives the definition; the
#: account's line in a job onto its own platform, or None where the
#: account is not written).
FORMS: dict[str, tuple[str, str, str | None]] = {
    "juniper_junos": (
        "set system host-name r1\n"
        "set system login class ops permissions view\n"
        "set system login user bob class ops\n"
        'set system login user bob authentication encrypted-password "$6$fakesalt$fakehashfakehash"\n',
        "set system login class",
        "set system login user bob class ops",
    ),
    "arista_eos": (
        "hostname s1\n!\nrole ops\n   10 permit command show .*\n!\n"
        "username bob privilege 1 role ops secret sha512 $6$fakesalt$fakehashfakehash\n!\n",
        "role",
        "username bob role ops secret sha512 $6$fakesalt$fakehashfakehash",
    ),
    "cisco_nxos": (
        "hostname n1\n!\nrole name ops\n  rule 1 permit read\n!\n"
        "username bob password 5 $5$fakesalt$fakehashfakehash role ops\n!\n",
        "role name",
        "username bob password 5 $5$fakesalt$fakehashfakehash role ops",
    ),
    "aruba_aoscx": (
        'hostname c1\n!\nuser-group ops\n    10 permit cli command "show .*"\n'
        "user bob group ops password ciphertext AQBapfakeEncodedHash==\n!\n",
        "a line in column 0 that begins with no command this parser knows (line 3)",
        "user bob group ops password ciphertext AQBapfakeEncodedHash==",
    ),
    "dell_os10": (
        "hostname d1\n!\nuserrole ops inherit netoperator\n"
        "username bob password $6$fakesalt$fakehashfakehash role ops\n!\n",
        "userrole",
        "username bob password $6$fakesalt$fakehashfakehash role ops priv-lvl 1",
    ),
    "fortigate_cli": (
        'config system global\n    set hostname "fw1"\nend\n'
        'config system accprofile\n    edit "ops"\n        set sysgrp read\n    next\nend\n'
        'config system admin\n    edit "bob"\n        set accprofile "ops"\n'
        "        set password ENC SH2fakeEncodedHash==\n    next\nend\n",
        "config system accprofile",
        'set accprofile "ops"',
    ),
    "cisco_iosxr": (
        "hostname x1\n!\ntaskgroup ops\n task read interface\n!\nusergroup ops\n taskgroup ops\n!\n"
        "username bob\n group ops\n secret 10 $6$fakesalt$fakehashfakehash\n!\n",
        "usergroup",
        "group ops",
    ),
    # A RouterOS export prints no password, so its accounts are left out
    # under a review line of their own; the group is said all the same.
    "mikrotik_routeros": (
        "/system identity\nset name=r1\n/user group\nadd name=ops policy=read,test,!write\n"
        "/user\nadd name=bob group=ops\n",
        "/user group",
        None,
    ),
}

#: The platforms whose parser names the roles its config defines.
DEFINES = sorted(set(FORMS) - {"mikrotik_routeros"})

#: Codec: (the account's role in FORMS, a built-in role of the platform
#: in its place).  The config still defines ``ops``.
BUILT_IN: dict[str, tuple[str, str]] = {
    "juniper_junos": ("user bob class ops", "user bob class super-user"),
    "arista_eos": ("privilege 1 role ops", "privilege 15 role network-admin"),
    "cisco_nxos": ("$5$fakesalt$fakehashfakehash role ops", "$5$fakesalt$fakehashfakehash role network-admin"),
    "aruba_aoscx": ("user bob group ops", "user bob group administrators"),
    "dell_os10": ("role ops\n", "role sysadmin priv-lvl 15\n"),
    "fortigate_cli": ('set accprofile "ops"', 'set accprofile "super_admin"'),
    "cisco_iosxr": ("username bob\n group ops", "username bob\n group root-lr"),
}

#: The words of the line, as the account ``bob`` in the role ``ops``
#: has them.
LINE = 'user "bob" -- review: the role "ops" is defined by the source config'
SAID = 'Review: user "bob" -- the role "ops" is defined by the source config'

#: A tree of a Junos config that defines a login class, stored by the
#: code as it was before ``roles_defined`` (dev main ``2601d3e1``).
STORED = Path(__file__).resolve().parents[2] / "fixtures" / "stored_trees" / "junos_login_class_2601d3e1.json"


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(get_codec(source), get_codec(target), text, port_rename_map={})


def _written(job) -> list[str]:
    return [line.strip() for line in (job.rendered or "").splitlines()]


def _with_built_in(codec: str) -> str:
    text = FORMS[codec][0]
    old, new = BUILT_IN[codec]
    assert text.count(old) == 1
    return text.replace(old, new)


@pytest.mark.parametrize("codec", sorted(FORMS))
def test_the_account_names_the_role(codec: str) -> None:
    text, _row, _line = FORMS[codec]
    tree = get_codec(codec).parse(text)
    assert [(user.name, user.role) for user in tree.local_users] == [("bob", "ops")]


@pytest.mark.parametrize("codec", sorted(FORMS))
def test_the_definition_is_a_row(codec: str) -> None:
    text, row, _line = FORMS[codec]
    assert row in get_codec(codec).parse(text).dropped_tier3_sections


@pytest.mark.parametrize("codec", sorted(FORMS))
def test_onto_its_own_platform_the_account_still_names_it(codec: str) -> None:
    text, row, line = FORMS[codec]
    job = _job(codec, codec, text)
    written = _written(job)
    if line is None:
        assert not any("bob" in written_line and not written_line.startswith("#") for written_line in written)
    else:
        assert line in written
    assert row in job.dropped_tier3_sections


@pytest.mark.parametrize("codec", DEFINES)
def test_the_parser_names_the_role_its_config_defines(codec: str) -> None:
    """The name, and nothing of what the role grants."""
    assert get_codec(codec).parse(FORMS[codec][0]).roles_defined == ["ops"]


def test_a_routeros_group_is_not_named() -> None:
    """RouterOS writes only its built-in groups, from its own configs
    too: no account of its output names a group the config defines."""
    assert get_codec("mikrotik_routeros").parse(FORMS["mikrotik_routeros"][0]).roles_defined == []


@pytest.mark.parametrize("codec", DEFINES)
def test_onto_its_own_platform_a_line_says_the_role_is_not_made(codec: str) -> None:
    text, _row, line = FORMS[codec]
    job = _job(codec, codec, text)
    written = _written(job)
    notes = [i for i, written_line in enumerate(written) if LINE in written_line]
    assert len(notes) == 1
    assert line is not None
    assert notes[0] < written.index(line)
    assert sum(warning.startswith(SAID) for warning in job.warnings) == 1
    assert job.status == MigrationJobStatus.partial


@pytest.mark.parametrize("codec", DEFINES)
def test_onto_another_platform_no_line_names_it(codec: str) -> None:
    """The account is given a built-in role of the target, which the
    target has."""
    other = "juniper_junos" if codec == "arista_eos" else "arista_eos"
    job = _job(codec, other, FORMS[codec][0])
    assert "is defined by the source config" not in (job.rendered or "")
    assert not any("is defined by the source config" in warning for warning in job.warnings)


@pytest.mark.parametrize("codec", DEFINES)
def test_an_account_in_a_built_in_role_has_no_line(codec: str) -> None:
    text = _with_built_in(codec)
    assert get_codec(codec).parse(text).roles_defined == ["ops"]
    job = _job(codec, codec, text)
    assert "is defined by the source config" not in (job.rendered or "")
    assert not any("is defined by the source config" in warning for warning in job.warnings)


def test_a_fortigate_factory_profile_is_no_role_the_config_defines() -> None:
    """A FortiGate prints its factory ``prof_admin`` among its profiles,
    and every FortiGate has it."""
    text = (
        'config system accprofile\n    edit "prof_admin"\n        set sysgrp read-write\n    next\nend\n'
        'config system admin\n    edit "bob"\n        set accprofile "prof_admin"\n'
        "        set password ENC SH2fakeEncodedHash==\n    next\nend\n"
    )
    tree = get_codec("fortigate_cli").parse(text)
    assert tree.roles_defined == []
    assert "is defined by the source config" not in (_job("fortigate_cli", "fortigate_cli", text).rendered or "")


def test_an_nxos_feature_group_is_no_role() -> None:
    text = "hostname n1\n!\nrole feature-group name grp1\n  feature ping\n!\n"
    assert get_codec("cisco_nxos").parse(text).roles_defined == []


def test_a_role_stated_on_many_lines_is_named_once() -> None:
    text = FORMS["juniper_junos"][0] + "set system login class ops idle-timeout 10\n"
    assert get_codec("juniper_junos").parse(text).roles_defined == ["ops"]


def test_a_role_only_indented_is_not_a_role_the_config_defines() -> None:
    """``role`` in column 0 opens the stanza; the same word indented is
    a line of another stanza."""
    text = "hostname s1\n!\nmanagement api http-commands\n   role ops\n!\n"
    assert get_codec("arista_eos").parse(text).roles_defined == []


def test_a_tree_stored_before_the_names_were_kept_loads_with_none() -> None:
    data = json.loads(STORED.read_text(encoding="utf-8"))
    assert "roles_defined" not in data
    tree = CanonicalIntent.model_validate(data)
    assert tree.roles_defined == []
    assert [(user.name, user.role) for user in tree.local_users] == [("bob", "ops")]
    assert "is defined by the source config" not in get_codec("juniper_junos").render(tree)
