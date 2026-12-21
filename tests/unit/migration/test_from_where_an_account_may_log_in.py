"""An account that may log in from some networks only.

A FortiOS administrator's trusted hosts (``set trusthost1`` to ``10``,
``set ip6-trusthost1`` to ``10``) are the networks it may log in from.
The parser read neither, so the account came out open to any host, on a
FortiGate as well, in a job that said nothing of it.

The tree holds them (``CanonicalLocalUser.allowed_from``).  A FortiGate
is given them back; no other target is given the limit, and its job has
one warning an account that says so, with how many networks and none of
them (:func:`netcanon.migration._logins.login_hosts_warnings`).
"""

from __future__ import annotations

import json
import re

import pytest

import netcanon.migration.codecs  # noqa: F401  (registers the codecs)
from netcanon.migration._logins import ALLOWED_FROM
from netcanon.migration._user_secrets import is_migratable
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalLocalUser,
)
from netcanon.migration.canonical.local_user_names import translate_local_user_names
from netcanon.migration.codecs.base import RenderError
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_remote_login_is_not_a_local_account import STORED
from tests.unit.migration.test_an_account_with_no_password import _accounts
from tests.unit.migration.test_secret_fail_open import _USER_RENDERING_TARGETS

pytestmark = pytest.mark.unit

PASSWORD = "ENC fakeAdminBlob=="

#: The lines of an administrator, and the networks they are (typed by
#: hand).
FORMS: dict[str, tuple[tuple[str, ...], list[str]]] = {
    "one network": (
        ("set trusthost1 10.9.8.0 255.255.255.0",), ["10.9.8.0/24"],
    ),
    "one host": (
        ("set trusthost1 10.9.8.7 255.255.255.255",), ["10.9.8.7/32"],
    ),
    "a host's address with its network's mask": (
        ("set trusthost1 10.9.8.7 255.255.255.0",), ["10.9.8.0/24"],
    ),
    "both families": (
        ("set trusthost1 10.9.8.0 255.255.255.0",
         "set ip6-trusthost1 2001:db8:9::/48"),
        ["10.9.8.0/24", "2001:db8:9::/48"],
    ),
    "the last of ten": (
        (*(f"set trusthost{n} 0.0.0.0 0.0.0.0" for n in range(1, 10)),
         "set trusthost10 10.9.8.0 255.255.255.0"),
        ["10.9.8.0/24"],
    ),
    "one beside those nobody set": (
        ("set trusthost1 10.9.8.0 255.255.255.0",
         "set trusthost2 10.9.7.0 255.255.255.0",
         *(f"set trusthost{n} 0.0.0.0 0.0.0.0" for n in range(3, 11)),
         *(f"set ip6-trusthost{n} ::/0" for n in range(1, 11))),
        ["10.9.8.0/24", "10.9.7.0/24"],
    ),
}

#: No limit at all.
OPEN: dict[str, tuple[str, ...]] = {
    "none stated": (),
    "every address": ("set trusthost1 0.0.0.0 0.0.0.0", "set ip6-trusthost1 ::/0"),
    "ten of every address": tuple(
        f"set trusthost{n} 0.0.0.0 0.0.0.0" for n in range(1, 11)
    ),
}


def _config(name: str, *lines: str) -> str:
    body = "".join(
        f"        {line}\n"
        for line in ('set accprofile "super_admin"', *lines, f"set password {PASSWORD}")
    )
    return (
        'config system global\n    set hostname "fw1"\nend\n'
        f'config system admin\n    edit "{name}"\n{body}    next\nend\n'
    )


def _parse(text: str) -> CanonicalIntent:
    return get_codec("fortigate_cli").parse(text)


def _job(target: str, text: str):
    return run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec(target), text, port_rename_map={},
    )


def _trusted(text: str) -> list[str]:
    return [
        line.strip() for line in text.splitlines()
        if re.match(r"\s*(?:#\s*)?set (?:ip6-)?trusthost", line)
    ]


def _limits(warnings: list[str], name: str) -> list[str]:
    return [w for w in warnings if f'"{name}"' in w and "may log in from" in w]


# --- what is read ----------------------------------------------------------


@pytest.mark.parametrize("form", sorted(FORMS))
def test_the_networks_are_read(form: str) -> None:
    lines, networks = FORMS[form]
    (user,) = _parse(_config("zqadmin", *lines)).local_users
    assert user.allowed_from == networks


@pytest.mark.parametrize("form", sorted(OPEN))
@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_no_limit_is_said_of_an_admin_that_has_none(target: str, form: str) -> None:
    text = _config("zqadmin", *OPEN[form])
    (user,) = _parse(text).local_users
    assert user.allowed_from == []
    job = _job(target, text)
    assert _limits(job.warnings, "zqadmin") == []
    assert _trusted(job.rendered) == []
    assert ALLOWED_FROM not in {u.path for u in job.validation.unsupported_paths}


@pytest.mark.parametrize(
    "line",
    [
        "set trusthost1 10.9.8.0 255.0.255.0",
        "set trusthost1 10.9.8.0 0.0.0.255",
        "set trusthost1 10.9.8",
        "set trusthost1 2001:db8::/32",
        "set ip6-trusthost1 10.9.8.0/24",
        'set trusthost1 "zq.example.test"',
        "set trusthost1 10.9.8.0 255.255.255.0 10.9.7.0",
    ],
)
def test_a_trusted_host_that_is_no_network_lets_nobody_in(line: str) -> None:
    """The account is not made without its limit; with another trusted
    host, it is held to that one.  A row counts them and quotes none."""
    alone = _parse(_config("zqadmin", line))
    assert alone.local_users == []
    (row,) = [r for r in alone.dropped_tier3_sections if "trusted hosts" in r]
    assert row == (
        "config system admin: 1 trusted hosts (set trusthost, set ip6-trusthost) that "
        "are no network are not read; 1 administrators with no other are not translated, "
        "since without a limit each could log in from any host"
    )
    beside = _parse(_config("zqadmin", line, "set trusthost2 10.9.7.0 255.255.255.0"))
    assert [u.allowed_from for u in beside.local_users] == [["10.9.7.0/24"]]
    (row,) = [r for r in beside.dropped_tier3_sections if "trusted hosts" in r]
    assert row.endswith("that are no network are not read")


def test_a_tree_stored_before_the_field_loads_with_none() -> None:
    data = json.loads(STORED.read_text(encoding="utf-8"))
    assert ["allowed_from" in user for user in data["local_users"]] == [False]
    tree = CanonicalIntent.model_validate(data)
    assert [user.allowed_from for user in tree.local_users] == [[]]


# --- what a target is given ------------------------------------------------


@pytest.mark.parametrize("form", sorted(FORMS))
def test_a_fortigate_is_given_the_limit_back(form: str) -> None:
    lines, networks = FORMS[form]
    job = _job("fortigate_cli", _config("zqadmin", *lines))
    assert _accounts("fortigate_cli", job.rendered, "zqadmin")
    assert _limits(job.warnings, "zqadmin") == []
    (user,) = _parse(job.rendered).local_users
    assert user.allowed_from == networks
    assert not any("0.0.0.0" in line or "::/0" in line for line in _trusted(job.rendered))


def test_the_lines_are_fortios_own() -> None:
    lines, _networks = FORMS["one beside those nobody set"]
    text = _config("zqadmin", *lines, "set ip6-trusthost4 2001:db8:9::/48")
    assert _trusted(_job("fortigate_cli", text).rendered) == [
        "set trusthost1 10.9.8.0 255.255.255.0",
        "set trusthost2 10.9.7.0 255.255.255.0",
        "set ip6-trusthost1 2001:db8:9::/48",
    ]


@pytest.mark.parametrize("form", sorted(FORMS))
@pytest.mark.parametrize("target", [t for t in _USER_RENDERING_TARGETS if t != "fortigate_cli"])
def test_another_target_is_said_to_lose_the_limit(target: str, form: str) -> None:
    lines, networks = FORMS[form]
    job = _job(target, _config("zqadmin", *lines))
    assert job.status == MigrationJobStatus.partial
    (told,) = _limits(job.warnings, "zqadmin")
    count = len(networks)
    assert f"from {count} network{'' if count == 1 else 's'} only" in told
    # How many, and none of them: neither here nor in the output.
    for place in (told, job.rendered):
        assert "10.9." not in place and "2001:db8:9" not in place
    assert ALLOWED_FROM in {u.path for u in job.validation.unsupported_paths}


#: Secrets of three kinds, one of which each target takes.
_TAKEN = ("Typed-pw1", "$6$s$h", "$2y$10$" + "a" * 53)


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_an_account_that_is_written_is_said_too(target: str) -> None:
    """A FortiOS blob is refused by most targets, and the account with it.
    One that is written is the case the warning is for."""
    secret = next(s for s in _TAKEN if is_migratable(s, target))
    tree = CanonicalIntent(hostname="sw1", local_users=[
        CanonicalLocalUser(
            name="zqheld", privilege_level=15, hashed_password=secret,
            allowed_from=["10.9.8.0/24", "2001:db8:9::/48"],
        ),
        CanonicalLocalUser(name="zqopen", privilege_level=15, hashed_password=secret),
    ])
    codec = get_codec(target)
    text = codec.render(tree)
    assert _accounts(target, text, "zqheld")
    told = _limits(codec.render_warnings(tree), "zqheld")
    if target == "fortigate_cli":
        assert told == []
        assert _trusted(text) == [
            "set trusthost1 10.9.8.0 255.255.255.0", "set ip6-trusthost1 2001:db8:9::/48",
        ]
    else:
        assert len(told) == 1 and "from 2 networks only" in told[0]
    assert _limits(codec.render_warnings(tree), "zqopen") == []


def test_one_codec_writes_the_limit_and_the_others_say_not() -> None:
    writes = {n for n in list_public_codecs() if type(get_codec(n)).writes_login_hosts}
    assert writes == {"fortigate_cli"}
    for name in list_public_codecs():
        found = get_codec(name).capabilities.classify(ALLOWED_FROM)
        assert found == ("supported" if name in writes else "unsupported"), name


def test_an_admin_a_remote_server_checks_keeps_its_limit_in_its_lines() -> None:
    text = _config(
        "zqremote", "set remote-auth enable", 'set remote-group "zqgroup"',
        "set trusthost1 10.9.8.0 255.255.255.0",
    )
    job = _job("fortigate_cli", text)
    assert _accounts("fortigate_cli", job.rendered, "zqremote") == []
    assert _trusted(job.rendered) == ["#     set trusthost1 10.9.8.0 255.255.255.0"]
    # Elsewhere both are said: who checks the login, and from where.
    warnings = _job("arista_eos", text).warnings
    assert len(_limits(warnings, "zqremote")) == 1
    assert len([w for w in warnings if '"zqremote"' in w and "remote server" in w]) == 1


@pytest.mark.parametrize(
    ("allowed_from", "why"),
    [
        (["zq-not-a-network"], "no network"),
        ([f"10.9.{n}.0/24" for n in range(11)], "more than ten"),
    ],
)
def test_a_limit_fortios_cannot_hold_is_not_written_short(allowed_from: list[str], why: str) -> None:
    """No parser makes such a tree; a caller of the library can."""
    tree = CanonicalIntent(local_users=[CanonicalLocalUser(
        name="a", privilege_level=15, hashed_password=f"fortios:{PASSWORD}",
        allowed_from=allowed_from,
    )])
    with pytest.raises(RenderError, match=why) as refused:
        get_codec("fortigate_cli").render(tree)
    assert "zq-not-a-network" not in str(refused.value)


# --- a rename that makes one account of two --------------------------------


@pytest.mark.parametrize("limited_first", [True, False])
def test_a_merge_keeps_a_limit(limited_first: bool) -> None:
    limited = CanonicalLocalUser(
        name="a", hashed_password="fortios:ENC fakeA==", allowed_from=["10.9.8.0/24"],
    )
    free = CanonicalLocalUser(name="b", hashed_password="fortios:ENC fakeB==")
    tree = CanonicalIntent(local_users=[limited, free] if limited_first else [free, limited])
    translate_local_user_names(tree, {"a": "one", "b": "one"})
    (user,) = tree.local_users
    assert user.allowed_from == ["10.9.8.0/24"]


# --- the check is handed the defect it is for ------------------------------


def test_the_check_sees_a_target_that_says_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(type(get_codec("arista_eos")), "writes_login_hosts", True)
    with pytest.raises((AssertionError, ValueError)):
        test_another_target_is_said_to_lose_the_limit("arista_eos", "one network")


def test_the_check_sees_a_limit_a_remote_admin_loses(monkeypatch: pytest.MonkeyPatch) -> None:
    from netcanon.migration.codecs.fortigate_cli import render as fortios
    monkeypatch.setattr(fortios, "_trusted_host_lines", lambda user: [])
    with pytest.raises(AssertionError):
        test_an_admin_a_remote_server_checks_keeps_its_limit_in_its_lines()
    with pytest.raises((AssertionError, ValueError)):
        test_a_fortigate_is_given_the_limit_back("one network")
