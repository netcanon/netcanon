"""What a source says of an account's login, besides its password.

**A remote server checks it.**  FortiOS states such an administrator
with ``set remote-auth enable`` and the user group it logs in through
(``set remote-group``), whose members are RADIUS, LDAP or TACACS+
servers; with ``set wildcard enable`` the one entry is every member of
that group.  A password on it is a BACKUP: Fortinet's administration
guide ("Remote authentication for administrators") has it used when the
server cannot be reached.

The tree had the password and nothing of the rest, so up to this module
the account was written to a FortiGate as a plain local one, in a job
that said ``completed``: the backup password had become the password of
every day, and whoever the server would have refused could log in with
it.  So the tree says it (``CanonicalLocalUser.remote_login``), and no
target is written such an account:

* every renderer of local users asks for the field BEFORE it asks for the
  password, and writes :func:`format_remote_login_comment` in the
  account's place, whatever the password is;
* a FortiGate is given the account's own lines too, each behind a ``#``
  (:attr:`CodecBase.gives_remote_login_lines`).  They are not written
  live: ``config user group`` is not translated, so the group is not in
  the output, and what FortiOS makes of an account whose ``set
  remote-group`` it refuses is not established -- if it keeps the rest,
  the result is the plain local account this module is about;
* the job says each such account (:func:`remote_login_warnings`) and is
  ``partial``, and the validation report lists :data:`REMOTE_LOGIN`,
  which every codec declares unsupported.

What is said names the account, the kind of server where the source's
own config settles it, and the group.  It says THAT there is a backup
password, and nothing else of it: not the value, nor its form.

Junos has a template account for the users a server lets in (``login
user remote``), which holds no password and is an account with none
here; its parser does not fill the field.

**It may come from some hosts only.**  FortiOS gives an administrator
trusted hosts (``set trusthost1`` to ``10``, ``set ip6-trusthost1`` to
``10``): networks it may log in from, and any host where each is the
default, every address.  RouterOS gives a user one network (``/user``
``address=``).  The tree holds them (``CanonicalLocalUser.allowed_from``);
a FortiGate is given all of them and RouterOS a list of one: an account
with more is a review line there (:func:`format_login_hosts_comment`),
since one of its networks alone, or a wider one that holds them all, is
not the limit the source has.  No other target is given the list, and
what would be lost is a limit: an account written without it is let in
from anywhere.  So the job says so for each account that has one and is
not in the output with it (:meth:`CodecBase.keeps_login_hosts`,
:func:`login_hosts_warnings`) -- the account left out under a review
line too, since whoever adds it by hand has to be told -- with how many
networks the source names and none of them, and is ``partial``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ..models.migration import UnsupportedPath
from ._comments import comment
from ._user_secrets import holds_no_secret

#: The path the validation report walks for an account whose login a
#: remote server checks.
REMOTE_LOGIN = "/local-users/user/remote-login"

#: The declaration of every codec: none writes such an account.
REMOTE_LOGIN_NOT_WRITTEN = (
    UnsupportedPath(
        path=REMOTE_LOGIN,
        reason=(
            "Not written: the source has a remote server check this "
            "account's login (a FortiOS admin with `set remote-auth "
            "enable`), and the servers' user group is not translated.  The "
            "account is a review comment, never a local account: the "
            "password the source holds for it is a backup, for when that "
            "server cannot be reached."
        ),
    ),
)

#: The path the validation report walks for an account that may log in
#: from some hosts only.
ALLOWED_FROM = "/local-users/user/allowed-from"

#: Walked beside :data:`ALLOWED_FROM` for more than one network.
ALLOWED_FROM_SEVERAL = f"{ALLOWED_FROM}/more-than-one"

#: The declarations of a codec that writes no such list.
ALLOWED_FROM_NOT_WRITTEN = (
    UnsupportedPath(
        path=ALLOWED_FROM,
        reason=(
            "Not written: the source lets this account log in from some "
            "networks only (a FortiOS admin's trusted hosts, a RouterOS "
            "user's `address`), and no such limit is in the output, so an "
            "account made from it could log in from any host.  The job "
            "names each such account and says how many networks the source "
            "gives it."
        ),
    ),
    UnsupportedPath(
        path=ALLOWED_FROM_SEVERAL,
        reason=(
            "Not written: the source lets this account log in from several "
            "networks (a FortiOS admin's trusted hosts), and this renderer "
            "writes no such limit."
        ),
    ),
)

#: The servers' names in a sentence, by ``CanonicalRemoteLogin.server_kind``.
_KIND = {"radius": "RADIUS", "ldap": "LDAP", "tacacs+": "TACACS+"}


def _who_checks(login: Any) -> str:
    """``a remote server (RADIUS) checks its login, through the user group
    "<g>"``, with what the tree does not hold left out."""
    kind = _KIND.get(login.server_kind, "")
    server = f"a remote server ({kind})" if kind else "a remote server"
    if not login.group:
        return f"{server} checks its login"
    whose = "for any member of" if login.any_member else "through"
    return f'{server} checks its login, {whose} the user group "{login.group}"'


def _backup(user: Any) -> str:
    """The clause for an account the source holds a password for; ``""``
    for one it does not."""
    if holds_no_secret(user.hashed_password):
        return ""
    return (
        "the password the source holds for it is a backup, for when that "
        "server cannot be reached, and is not written"
    )


def why_not_local(user: Any) -> str:
    """Why the account is not written as a local one, for a renderer with
    a comment line of its own (AOS-S): who checks the login, and that a
    password the source holds is a backup.

    Args:
        user: An account whose ``remote_login`` is not ``None``.

    Returns:
        A clause with no full stop.  It holds no secret, and says nothing
        of the form of one.
    """
    backup = _backup(user)
    return _who_checks(user.remote_login) + (f"; {backup}" if backup else "")


def format_remote_login_comment(
    user: Any,
    comment_syntax: str = "hash",
    target_label: str = "this target",
    *,
    lines_follow: bool = False,
) -> str:
    """The review line written in place of an account whose login a remote
    server checks::

        user "<name>" -- review: a remote server (RADIUS) checks its
        login, through the user group "<g>"; the password the source
        holds for it is a backup, for when that server cannot be reached,
        and is not written; the account is left out, since <target_label>
        would be given a local one: set up remote login for it on the
        device

    Args:
        user: An account whose ``remote_login`` is not ``None``.
        comment_syntax: A key of ``_comments.DELIMITERS``; the separator
            is one hyphen for ``xml``, as in
            :func:`netcanon.migration._user_secrets.format_review_comment`.
        target_label: The target's name in the sentence.
        lines_follow: The renderer writes the account's own lines below,
            as comments (FortiOS): the line then says what to do with
            them.

    Returns:
        One comment, which no name in it can end early.
    """
    separator = "-" if comment_syntax == "xml" else "--"
    if lines_follow:
        todo = (
            "this output does not make that group, so the account is a "
            "comment: make the group first, then add the account from the "
            "lines below"
        )
        if not user.remote_login.any_member:
            todo += ", with a backup password of its own"
    else:
        todo = (
            f"the account is left out, since {target_label} would be given "
            f"a local one: set up remote login for it on the device"
        )
    return comment(
        f'user "{user.name}" {separator} review: {why_not_local(user)}; {todo}',
        comment_syntax,
    )


def remote_login_warnings(
    users: Iterable[Any], target_label: str, *, lines_given: bool = False,
) -> list[str]:
    """The job's warning for each of *users* whose login a remote server
    checks: the account :func:`format_remote_login_comment` stands in for.

    Args:
        users: The tree's ``local_users``.
        target_label: The target's name in the sentence.
        lines_given: The output holds the account's own lines as comments
            (:attr:`CodecBase.gives_remote_login_lines`).

    Returns:
        One sentence an account, naming it, and no secret of it.
    """
    todo = (
        "its lines are in the output as a comment: make that user group "
        "first, then add the account from them"
        if lines_given else
        "it is a review comment; set up remote login for it on the device"
    )
    return [
        f'Local user "{user.name}" is not written for {target_label}: '
        f"{why_not_local(user)}.  {todo[0].upper()}{todo[1:]}."
        for user in users
        if user.remote_login is not None
    ]


def _networks(count: int) -> str:
    """``1 network only``, ``3 networks only``."""
    return f"{count} network{'' if count == 1 else 's'} only"


def format_login_hosts_comment(
    user: Any, held: int, comment_syntax: str, target_label: str,
) -> str:
    """The review line written in place of an account that may log in
    from more networks than the target has room for::

        user "<name>" -- review: the source lets this account log in from
        3 networks only, and RouterOS has room for 1 in an account; it is
        left out, since without its limit it could log in from any host:
        add it on the device with a limit

    Args:
        user: An account with more than *held* ``allowed_from`` entries.
        held: How many networks the target has room for
            (:attr:`CodecBase.login_hosts_held`).
        comment_syntax: A key of ``_comments.DELIMITERS``.
        target_label: The target's name in the sentence.

    Returns:
        One comment, which no name in it can end early.  It says how many
        networks there are, and none of them.
    """
    return comment(
        f'user "{user.name}" -- review: the source lets this account log in '
        f"from {_networks(len(user.allowed_from))}, and {target_label} has "
        f"room for {held} in an account; it is left out, since without its "
        f"limit it could log in from any host: add it on the device with a "
        f"limit",
        comment_syntax,
    )


def login_hosts_warnings(
    users: Iterable[Any], target_label: str, held: int | None = 0,
) -> list[str]:
    """The job's warning for each of *users* that may log in from some
    hosts only, for a target that is given no such limit.

    Args:
        users: The accounts whose limit is not in the output (one with
            no limit is passed over).
        target_label: The target's name in the sentence.
        held: How many networks the target has room for in one account
            (:attr:`CodecBase.login_hosts_held`).  Where it has room for
            some, an account that has more is not written
            (:func:`format_login_hosts_comment`), and the sentence says
            that.

    Returns:
        One sentence an account, with how many networks the source gives
        it and no address: those are in the source's own configuration.
    """
    warnings = []
    for user in users:
        count = len(user.allowed_from)
        if not count:
            continue
        if held and count > held:
            rest = (
                f"{target_label} has room for {held} in an account, so it is "
                f"not written: add it on the device with a limit."
            )
        else:
            rest = (
                f"{target_label} is given no such limit: set it on the device "
                f"before the account is used."
            )
        warnings.append(
            f'Local user "{user.name}" may log in from {_networks(count)} at '
            f"the source, and {rest}"
        )
    return warnings
