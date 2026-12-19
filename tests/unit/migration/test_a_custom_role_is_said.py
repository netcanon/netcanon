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

Pinned here for each platform, from a config typed by hand: the row,
and the account's line in the output of a job onto its own platform.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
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
    job = run_plan_with_checked_names(get_codec(codec), get_codec(codec), text, port_rename_map={})
    written = [written.strip() for written in (job.rendered or "").splitlines()]
    if line is None:
        assert not any("bob" in written_line and not written_line.startswith("#") for written_line in written)
    else:
        assert line in written
    assert row in job.dropped_tier3_sections
