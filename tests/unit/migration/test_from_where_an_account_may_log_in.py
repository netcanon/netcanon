"""An account that may log in from some networks only.

A FortiOS administrator's trusted hosts (``set trusthost1`` to ``10``,
``set ip6-trusthost1`` to ``10``) are the networks it may log in from.
The parser read neither, so the account came out open to any host, on a
FortiGate as well, in a job that said nothing of it.  A RouterOS user
has one (``/user`` ``address=``), which was read by nothing either.

The tree holds them (``CanonicalLocalUser.allowed_from``).  A FortiGate
is given all of them and RouterOS a list of one: an account with more is
left out there, since neither one of them nor a wider one is the limit
the source has.  No other target is given the limit.  Each account whose limit is not in the output has one
warning that says so, with how many networks and none of them
(:func:`netcanon.migration._logins.login_hosts_warnings`) -- an account
left out under a review line too, since somebody adds that one by hand.
"""

from __future__ import annotations

import json
import re

import pytest

import netcanon.migration.codecs  # noqa: F401  (registers the codecs)
from netcanon.migration._logins import ALLOWED_FROM, ALLOWED_FROM_SEVERAL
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


def _job(target: str, text: str, source: str = "fortigate_cli"):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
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
    wanted = {ALLOWED_FROM} | ({ALLOWED_FROM_SEVERAL} if count > 1 else set())
    if target == "mikrotik_routeros":
        # It writes one network, for an account it writes: not one whose
        # password is a FortiGate's.
        wanted -= {ALLOWED_FROM}
        assert ("has room for 1 in an account, so it is not written" in told) == (count > 1)
    else:
        assert "room for" not in told
    paths = {u.path for u in job.validation.unsupported_paths}
    assert paths & {ALLOWED_FROM, ALLOWED_FROM_SEVERAL} == wanted


#: How many networks an account may have on each codec that writes the
#: limit, typed by hand; the rest write none.
_ROOM = {"fortigate_cli": None, "mikrotik_routeros": 1}

#: Secrets of three kinds, one of which each target takes.
_TAKEN = ("Typed-pw1", "$6$s$h", "$2y$10$" + "a" * 53)


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_an_account_that_is_written_is_said_too(target: str) -> None:
    """A FortiOS blob is refused by most targets, and the account with it.
    One that is written is the case the warning is for."""
    secret = next(s for s in _TAKEN if is_migratable(s, target))
    # RouterOS writes an account of one network, and leaves out one of
    # more (test_no_account_of_several_networks_is_live_on_routeros).
    networks = ["10.9.8.0/24", "2001:db8:9::/48"][:_ROOM.get(target)]
    tree = CanonicalIntent(hostname="sw1", local_users=[
        CanonicalLocalUser(
            name="zqheld", privilege_level=15, hashed_password=secret,
            allowed_from=networks,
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
    elif target == "mikrotik_routeros":
        assert told == []
        assert "add address=10.9.8.0/24 group=full name=zqheld" in text
    else:
        assert len(told) == 1 and "from 2 networks only" in told[0]
        assert "10.9." not in text and "2001:db8:9" not in text
    assert _limits(codec.render_warnings(tree), "zqopen") == []


@pytest.mark.parametrize("name", list_public_codecs())
def test_each_codec_says_what_it_has_room_for(name: str) -> None:
    room = _ROOM.get(name, 0)
    codec = get_codec(name)
    assert type(codec).login_hosts_held == room
    for path, count in ((ALLOWED_FROM, 1), (ALLOWED_FROM_SEVERAL, 2)):
        wanted = "supported" if room is None or room >= count else "unsupported"
        assert codec.capabilities.classify(path) == wanted, path


#: The targets of :data:`_ROOM` that leave out an account of any
#: privilege level below an administrator's (15), typed by hand.  The
#: other, RouterOS, has a group for every level.
_NO_RIGHT_BELOW_ADMIN = {"fortigate_cli"}


@pytest.mark.parametrize("level", range(16))
def test_which_targets_have_a_right_for_each_level(level: int) -> None:
    """Measured, so that the cases below are all there are."""
    written = set()
    for target in _ROOM:
        taken = next(s for s in _TAKEN if is_migratable(s, target))
        tree = CanonicalIntent(local_users=[CanonicalLocalUser(
            name="zqheld", privilege_level=level, hashed_password=taken,
        )])
        if _accounts(target, get_codec(target).render(tree), "zqheld"):
            written.add(target)
    assert written == set(_ROOM) - (_NO_RIGHT_BELOW_ADMIN if level < 15 else set())


@pytest.mark.parametrize(("target", "why"), [
    *((target, why) for target in sorted(_ROOM) for why in ("no password", "a foreign hash")),
    *((target, "no right below an admin's") for target in sorted(_NO_RIGHT_BELOW_ADMIN)),
])
def test_an_account_left_out_is_said_to_lose_its_limit(target: str, why: str) -> None:
    """The target writes the limit, and not this account: the review line
    in its place says to add it on the device, and nothing of a limit."""
    foreign = next(s for s in _TAKEN if not is_migratable(s, target))
    taken = next(s for s in _TAKEN if is_migratable(s, target))
    secret = {"no password": "", "a foreign hash": foreign}.get(why, taken)
    level = 1 if why == "no right below an admin's" else 15
    tree = CanonicalIntent(local_users=[CanonicalLocalUser(
        name="zqheld", privilege_level=level, hashed_password=secret,
        allowed_from=["10.9.8.0/24"],
    )])
    codec = get_codec(target)
    assert _accounts(target, codec.render(tree), "zqheld") == []
    (told,) = _limits(codec.render_warnings(tree), "zqheld")
    assert "from 1 network only" in told and "room for" not in told


def test_an_admin_a_remote_server_checks_keeps_its_limit_in_its_lines() -> None:
    text = _config(
        "zqremote", "set remote-auth enable", 'set remote-group "zqgroup"',
        "set trusthost1 10.9.8.0 255.255.255.0",
    )
    job = _job("fortigate_cli", text)
    assert _accounts("fortigate_cli", job.rendered, "zqremote") == []
    assert _trusted(job.rendered) == ["#     set trusthost1 10.9.8.0 255.255.255.0"]
    assert _limits(job.warnings, "zqremote") == []
    # Elsewhere both are said: who checks the login, and from where.
    # RouterOS has room for the network, and no lines for such an account.
    for target in ("arista_eos", "mikrotik_routeros"):
        warnings = _job(target, text).warnings
        assert len(_limits(warnings, "zqremote")) == 1, target
        assert len([
            w for w in warnings if '"zqremote"' in w and "remote server" in w
        ]) == 1, target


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


# --- RouterOS ---------------------------------------------------------------

#: ``address=`` as a line may hold it, and the networks it is (typed by
#: hand).  MikroTik documents one address and mask or one IPv6 prefix.
ROUTEROS_FORMS: dict[str, tuple[str, list[str]]] = {
    "a network": ("address=10.9.8.0/24", ["10.9.8.0/24"]),
    "a host": ("address=10.9.8.7", ["10.9.8.7/32"]),
    "a host and its length": ("address=10.9.8.7/32", ["10.9.8.7/32"]),
    "a host's address with its network's mask": ("address=10.9.8.7/24", ["10.9.8.0/24"]),
    "a mask in dots": ("address=10.9.8.0/255.255.255.0", ["10.9.8.0/24"]),
    "in quotes": ('address="10.9.8.0/24"', ["10.9.8.0/24"]),
    "an IPv6 prefix": ("address=2001:db8:9::/48", ["2001:db8:9::/48"]),
    "a list, which no page documents": (
        "address=10.9.8.0/24,2001:db8:9::/48", ["10.9.8.0/24", "2001:db8:9::/48"],
    ),
    "none stated": ("", []),
    "none, as a verbose export prints it": ('address=""', []),
    "every address": ("address=0.0.0.0/0", []),
    "every IPv6 address": ("address=::/0", []),
    "every address beside a network": ("address=10.9.8.0/24,0.0.0.0/0", []),
}


def _users(*lines: str) -> str:
    return "/system identity\nset name=r1\n/user\n" + "".join(f"{line}\n" for line in lines)


def _user(name: str, address: str) -> str:
    return f"add {address} group=full name={name} password=Typed-pw1"


def _ros(text: str) -> CanonicalIntent:
    return get_codec("mikrotik_routeros").parse(text)


@pytest.mark.parametrize("form", sorted(ROUTEROS_FORMS))
def test_a_routeros_users_network_is_read(form: str) -> None:
    address, networks = ROUTEROS_FORMS[form]
    (user,) = _ros(_users(_user("zqadmin", address))).local_users
    assert user.allowed_from == networks


@pytest.mark.parametrize("form", sorted(ROUTEROS_FORMS))
def test_routeros_is_given_one_network_back(form: str) -> None:
    address, networks = ROUTEROS_FORMS[form]
    job = _job("mikrotik_routeros", _users(_user("zqadmin", address)), "mikrotik_routeros")
    (line,) = [text for text in job.rendered.splitlines() if "zqadmin" in text]
    told = _limits(job.warnings, "zqadmin")
    if len(networks) == 1:
        assert line == f"add address={networks[0]} group=full name=zqadmin password=Typed-pw1"
        assert _ros(job.rendered).local_users[0].allowed_from == networks
    elif not networks:
        assert line == "add group=full name=zqadmin password=Typed-pw1"
    else:
        # Not written: neither open to any host, nor with one network of
        # several, nor with one that holds them all.
        assert line.startswith('# user "zqadmin" -- review: ')
        assert f"from {len(networks)} networks only" in line and "add it on the device" in line
        assert "10.9." not in job.rendered and "2001:db8:9" not in job.rendered
        assert _ros(job.rendered).local_users == []
    assert len(told) == (1 if len(networks) > 1 else 0)
    assert job.status == (
        MigrationJobStatus.partial if told else MigrationJobStatus.completed
    )


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_a_routeros_users_limit_is_written_or_said(target: str) -> None:
    job = _job(target, _users(_user("zqadmin", "address=10.9.8.7/24")), "mikrotik_routeros")
    told = _limits(job.warnings, "zqadmin")
    if target in _ROOM:
        assert told == []
        assert {
            "fortigate_cli": "        set trusthost1 10.9.8.0 255.255.255.0",
            "mikrotik_routeros":
                "add address=10.9.8.0/24 group=full name=zqadmin password=Typed-pw1",
        }[target] in job.rendered.splitlines()
    else:
        assert len(told) == 1 and "from 1 network only" in told[0]
        assert "10.9.8" not in job.rendered + told[0]
        assert job.status == MigrationJobStatus.partial


@pytest.mark.parametrize(
    "address",
    [
        "address=zq.example.test", "address=10.9.8", "address=10.9.8.0/0.0.0.255",
        "address=10.9.8.0/255.0.255.0", "address=10.9.8.1-10.9.8.9", "address=10.9.8.0/33",
        "address=,",
    ],
)
def test_a_routeros_user_whose_limit_is_no_network_is_not_made(address: str) -> None:
    tree = _ros(_users(_user("zqheld", address), _user("zqopen", "")))
    assert [user.name for user in tree.local_users] == ["zqopen"]
    (row,) = [r for r in tree.dropped_tier3_sections if r.startswith("/user:")]
    count = 2 if address == "address=," else 1
    assert row == (
        f"/user: {count} networks to log in from (address=) that are no network are "
        f"not read; 1 users with no other are not translated, since without a limit "
        f"each could log in from any host"
    )
    beside = _ros(_users(_user("zqheld", f"{address},10.9.7.0/24")))
    assert [user.allowed_from for user in beside.local_users] == [["10.9.7.0/24"]]
    (row,) = [r for r in beside.dropped_tier3_sections if r.startswith("/user:")]
    assert row.endswith("that are no network are not read")


@pytest.mark.parametrize(
    ("networks", "wider"),
    [
        (["10.9.8.0/25", "10.9.8.128/25"], "10.9.8.0/24"),
        (["10.9.8.0/24", "10.9.8.7/32"], "10.9.8.0/24"),
        (["10.9.8.0/24", "10.9.8.0/24"], "10.9.8.0/24"),
        (["10.9.8.0/24", "2001:db8:9::/48"], ""),
        (["10.9.8.0/24", "10.9.7.0/24", "10.9.6.0/24"], ""),
    ],
)
def test_no_account_of_several_networks_is_live_on_routeros(
    networks: list[str], wider: str,
) -> None:
    """Whatever the networks are, two that make one among them: a password
    RouterOS takes, so that nothing else leaves the account out."""
    tree = CanonicalIntent(local_users=[
        CanonicalLocalUser(name="zqheld", privilege_level=15, hashed_password="Typed-pw1",
                           allowed_from=networks),
        CanonicalLocalUser(name="zqopen", privilege_level=15, hashed_password="Typed-pw1"),
    ])
    codec = get_codec("mikrotik_routeros")
    text = codec.render(tree)
    assert [user.name for user in _ros(text).local_users] == ["zqopen"]
    assert not any(network in text for network in [*networks, wider] if network)
    (told,) = _limits(codec.render_warnings(tree), "zqheld")
    assert f"from {len(networks)} networks only" in told and "it is not written" in told
    assert _limits(codec.render_warnings(tree), "zqopen") == []


def test_a_limit_that_is_no_network_is_not_left_off_routeros() -> None:
    """No parser makes such a tree; a caller of the library can."""
    tree = CanonicalIntent(local_users=[CanonicalLocalUser(
        name="a", privilege_level=15, hashed_password="Typed-pw1",
        allowed_from=["zq-not-a-network"],
    )])
    with pytest.raises(RenderError, match="no network") as refused:
        get_codec("mikrotik_routeros").render(tree)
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
    monkeypatch.setattr(type(get_codec("arista_eos")), "login_hosts_held", None)
    monkeypatch.setattr(type(get_codec("arista_eos")), "takes_password", lambda self, hashed: True)
    with pytest.raises((AssertionError, ValueError)):
        test_another_target_is_said_to_lose_the_limit("arista_eos", "one network")


def test_the_check_sees_a_limit_a_remote_admin_loses(monkeypatch: pytest.MonkeyPatch) -> None:
    from netcanon.migration.codecs.fortigate_cli import render as fortios
    monkeypatch.setattr(fortios, "_trusted_host_lines", lambda user: [])
    with pytest.raises(AssertionError):
        test_an_admin_a_remote_server_checks_keeps_its_limit_in_its_lines()
    with pytest.raises((AssertionError, ValueError)):
        test_a_fortigate_is_given_the_limit_back("one network")
