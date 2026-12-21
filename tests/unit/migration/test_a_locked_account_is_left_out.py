"""An account the source holds disabled is on no other platform.

RouterOS (``/user add ... disabled=yes``) and VyOS (``system login user
<name> disable``) lock an account and keep it, password and all.  Up to
0.8.1 neither parser read the flag, so the account came out live on every
target that takes its password, in a job that said ``completed``: a
login the source refuses, open on the device it was moved to.

It is left out now, and said in a row of ``dropped_tier3_sections`` that
counts such accounts and names none.  The output of every public codec of
another platform is read as TEXT for the account's name, and the check is
handed the defect: the same text with the flag taken out has to bring the
account back, on at least one target.  Onto its own platform the account
is written, disabled there too: ``test_a_disabled_account_stays_disabled.py``.
An OPNsense account whose ``<disabled>`` is set has tests of its own
(``codecs/opnsense/test_what_is_turned_off.py``).
"""

from __future__ import annotations

import pytest

import netcanon.migration  # noqa: F401  (registers the codecs)
from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: Not the hash of anything: the shape of a crypt(3) SHA-512 one.
_HASH = "$6$fakesaltfakesalt$" + "fakeHash" * 10 + "abcdef"

_WHY = "an account the source holds disabled, so no one logs in with it; not translated"

#: Each source form: the codec, the text -- ``{flag}`` where the lock of
#: the account ``zqlocked`` goes, and beside it ``zqopen``, which has
#: none -- what locks it there, and the row.
FORMS: dict[str, tuple[str, str, str, str]] = {
    "RouterOS": (
        "mikrotik_routeros",
        "/system identity\nset name=r1\n/user\n"
        "add {flag}group=full name=zqlocked password=Typed-pw1\n"
        "add disabled=no group=full name=zqopen password=Typed-pw2\n",
        "disabled=yes ",
        f"disabled: user ({_WHY})",
    ),
    "RouterOS, the flag last on a line of its own section": (
        "mikrotik_routeros",
        "/system identity set name=r1\n"
        "/user add group=full name=zqlocked password=Typed-pw1{flag}\n"
        "/user add group=full name=zqopen password=Typed-pw2\n",
        " disabled=yes",
        f"disabled: user ({_WHY})",
    ),
    "VyOS, as printed": (
        "vyos",
        "system {{\n    host-name r1\n    login {{\n"
        "        user zqlocked {{\n            authentication {{\n"
        "                encrypted-password " + _HASH + "\n            }}\n{flag}        }}\n"
        "        user zqopen {{\n            authentication {{\n"
        "                encrypted-password " + _HASH + "\n            }}\n        }}\n"
        "    }}\n}}\n",
        "            disable\n",
        f"disabled: system login user ({_WHY})",
    ),
    "VyOS, as set commands": (
        "vyos",
        "{flag}set system host-name 'r1'\n"
        "set system login user zqlocked authentication encrypted-password '" + _HASH + "'\n"
        "set system login user zqopen authentication encrypted-password '" + _HASH + "'\n",
        "set system login user zqlocked disable\n",
        f"disabled: system login user ({_WHY})",
    ),
}


def _text(form: str, *, locked: bool) -> str:
    _source, text, flag, _row = FORMS[form]
    return text.format(flag=flag if locked else "")


def _job(form: str, target: str, *, locked: bool = True):
    return run_plan_with_checked_names(
        get_codec(FORMS[form][0]), get_codec(target), _text(form, locked=locked),
        port_rename_map={},
    )


@pytest.mark.parametrize("form", sorted(FORMS))
def test_a_locked_account_is_read_as_one(form: str) -> None:
    source = FORMS[form][0]
    for locked in (True, False):
        tree = get_codec(source).parse(_text(form, locked=locked))
        assert [(user.name, user.disabled) for user in tree.local_users] == [
            ("zqlocked", locked), ("zqopen", False),
        ]
        assert not any(is_left_out_row(r) for r in tree.dropped_tier3_sections)


@pytest.mark.parametrize(("form", "target"), [
    (form, target) for form in sorted(FORMS) for target in list_public_codecs()
    if target != FORMS[form][0]
])
def test_no_output_of_another_platform_has_a_locked_account(form: str, target: str) -> None:
    job = _job(form, target)
    assert job.rendered is not None
    assert "zqlocked" not in job.rendered
    assert not any("zqlocked" in told for told in job.warnings)
    assert [r for r in job.dropped_tier3_sections if is_left_out_row(r)] == [FORMS[form][3]]


@pytest.mark.parametrize("form", sorted(FORMS))
def test_the_check_sees_the_flag_unread(form: str) -> None:
    """Handed the defect: with the flag gone the account is back, written
    on some target and named in every output that has accounts."""
    named = {
        target for target in list_public_codecs()
        if "zqlocked" in (_job(form, target, locked=False).rendered or "")
    }
    assert named >= {"cisco_iosxe_cli", "arista_eos", "vyos", FORMS[form][0]}


def test_two_locked_accounts_are_one_row_that_counts_them() -> None:
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec("arista_eos"),
        "/system identity\nset name=r1\n/user\nadd name=a disabled=yes group=full\n"
        "add name=b disabled=yes group=read\n",
        port_rename_map={},
    )
    assert job.dropped_tier3_sections == [f"disabled: user ({_WHY}; 2 statements)"]


def test_a_router_of_locked_accounts_alone_is_not_completed() -> None:
    """The row is no sign that anything was read."""
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec("arista_eos"),
        "/user\nadd name=zqlocked disabled=yes group=full password=Typed-pw1\n",
        port_rename_map={},
    )
    assert job.status != MigrationJobStatus.completed
    assert "zqlocked" not in (job.rendered or "")


@pytest.mark.parametrize("target", list_public_codecs())
def test_a_vyos_user_that_is_only_locked_makes_no_account(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("vyos"), get_codec(target),
        "set system host-name r1\nset system login user zqlocked disable\n",
        port_rename_map={},
    )
    assert "zqlocked" not in job.rendered
    assert FORMS["VyOS, as printed"][3] in job.dropped_tier3_sections


@pytest.mark.parametrize(
    "line",
    [
        "set interfaces ethernet eth1 disable",
        "set system login radius server 192.0.2.9 disable",
        "set system login user zqopen authentication otp disable",
    ],
)
def test_another_disable_locks_no_account(line: str) -> None:
    tree = get_codec("vyos").parse(
        f"set system login user zqopen authentication encrypted-password '{_HASH}'\n{line}\n"
    )
    assert [(user.name, user.disabled) for user in tree.local_users] == [("zqopen", False)]
