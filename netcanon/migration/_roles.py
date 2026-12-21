"""A local user's role crosses only between two codecs of one platform.

A role is a NAME that a device looks up among the roles it has: EOS,
NX-OS and OS10 ``role``, AOS-CX and IOS XR ``group``, Junos ``class``,
FortiOS ``accprofile``.  Another platform's name is a name the target
either does not have (a Junos ``super-user`` on NX-OS, an NX-OS
``network-admin`` on Junos) or has with rights of its own (an IOS-XE
privilege-1 account read as ``operator`` is, on Junos, a class that may
clear, reset and trace).  Up to 2026-11 seven renderers wrote the
source's role as it stood, whatever platform it came from, and over the
committed captures most of the accounts they wrote from another
platform named a role the target does not ship.

The rule
--------
The source's role is written only where the tree was read by a codec of
the TARGET's platform: ``tree.source_vendor`` (the ``vendor_id`` the
parser stamps) is the target codec's ``vendor_id``.  IOS-XE NETCONF and
IOS-XE CLI are one platform.  Everywhere else the target chooses one of
its own built-in roles from ``privilege_level``, as it does for an
account that names no role.  Each target's capability matrix declares
``/local-users/user/role`` lossy, so that the validation report of every
job that holds a role says so.

``privilege_level`` is the one fact about an account's rights that every
parser states in the same terms (15 is an administrator, anything below
is not), so it is the one a target reads.  A target with no built-in
role below an administrator leaves such an account out, with a review
line in its place (:func:`format_below_admin_comment`) and a warning in
the job (:func:`below_admin_warnings`), rather than make it an
administrator:

=================  ===================================================
target             why
=================  ===================================================
``vyos``           Every local login user on VyOS 1.3 to 1.5 has full
                   configuration access and sudo (``level`` was
                   removed in 1.3, vyos.dev T1323).
``fortigate_cli``  FortiOS documents no built-in admin profile below
                   ``super_admin``; the other, ``prof_admin``, is
                   read-write to every permission group.  An account
                   of a FortiGate keeps the profile it names.
=================  ===================================================

A tree built with no ``source_vendor`` (by hand, in a test) has no
platform, so its role is not written either: the safe side.

The parsers record the role their config NAMES, or none.  Four made one
up from the privilege level (IOS-XE, RouterOS, OPNsense and VyOS wrote
``admin`` / ``operator`` / ``user``), and FortiOS wrote such a name back
as the profile of an admin that named none.

A role the config defines
-------------------------
A role written as it stands is a name the device looks up, and the
output does not always define it.  A role the source config DEFINES
for itself (a Junos ``login class``, an EOS ``role``, an AOS-CX
``user-group``, a FortiOS ``accprofile``) is a Tier-3 row of the parse:
what it grants is not translated, and up to 2026-12 an account in such
a role was written into it with nothing beside it, in a job that said
``completed``.  The parsers of the platforms whose renderer writes a
role as it stands keep the NAMES of the roles their config defines
(``CanonicalIntent.roles_defined``), and the renderer writes a
comment line for the operator above such an account
(:func:`role_defined_line`), said as a warning of the job, which is
then ``partial``.  A role the device ships is never in the list: no
platform but FortiOS prints the roles it ships, and the FortiOS parser
leaves out the factory profile it prints (``prof_admin``).

An administrator, on another platform
-------------------------------------
Level 15 is written on another platform as that platform's own
administrator, so it has to be what the account IS, not a number beside
the word that limits it.  OS10 prints ``role secadmin priv-lvl 15`` for
an account that configures security and nothing else, and EOS
``privilege 15 role network-operator`` for one that may only look.  Up
to 0.8.1 both came out as administrators of every other platform, in
jobs that said ``completed``.  So where a tree goes to another platform,
an account at level 15 keeps that level only if the role it names is one
of :data:`FULL_RIGHTS_ROLES` and the config does not define a role of
that name itself, or if it names no role
(:func:`with_admins_only_where_the_role_is_one`).  Any other is written
at level 1, and a row counts such accounts.  The default is the closed
one: a platform that is not in the table has no full-rights role.

What limits an account and is no role is the parser's to read, since
nothing else sees it (VyOS ``level operator``, the ``autocommand`` of
an IOS-XE ``username``, OPNsense's "Deny config write").

A level between
---------------
A level from 2 to 14 gives an account no right to change anything.  On
IOS-XE it holds what level 1 does until the config moves a command to it
(``privilege exec level 5 ...``, a section the job lists as not
translated), Dell calls 2 to 14 of OS10 not configured, and on EOS the
role decides what a user may run.  Up to 0.8.1 the RouterOS output put
such an account from level 10 in the group ``write``, which changes the
configuration, and the Junos output one from level 5 in the class
``operator``, which clears, restarts and traces.  So a target writes an
account below an administrator in its role that only looks.

One platform's level between IS a role: the RouterOS parser reads a user
of the shipped group ``write`` at 10 (:func:`may_operate`).  RouterOS
writes the group back, and Junos writes such a user as ``operator``,
whose rights (clear, network, reset, trace, view) the group holds too.

The walker yields :data:`LEVEL_BETWEEN` for an account at such a level,
beside the path of the level itself: a target that keeps 15 and 1 and
nothing between them says so for that account and for no other.
"""

from __future__ import annotations

from collections.abc import Iterable, Set
from typing import Any

from ..models.migration import LossyPath, UnsupportedPath
from ._comments import comment
from ._said import review
from ._user_secrets import holds_no_secret, is_migratable

__all__ = [
    "BELOW_ADMIN_WHY",
    "FULL_RIGHTS_ROLES",
    "LEVEL_BETWEEN",
    "LEVEL_BETWEEN_LEFT_OUT",
    "below_admin",
    "below_admin_warnings",
    "format_below_admin_comment",
    "level_between_not_kept",
    "may_operate",
    "own_role",
    "role_defined_line",
    "same_platform",
    "with_admins_only_where_the_role_is_one",
]

#: The privilege level of an administrator, on every parser's scale.
ADMIN = 15

#: Walked beside ``/local-users/user/privilege-level`` for an account
#: above level 1 and below an administrator.
LEVEL_BETWEEN = "/local-users/user/privilege-level/from-2-to-14"

#: The declaration of a target that has no role below an administrator.
LEVEL_BETWEEN_LEFT_OUT = UnsupportedPath(
    path=LEVEL_BETWEEN,
    reason=(
        "Not written: this target has no built-in role below an "
        "administrator, so an account at a level from 2 to 14 is a review "
        "comment, never an administrator."
    ),
)


def level_between_not_kept(written: str) -> LossyPath:
    """The declaration of a target that writes *written* for an account
    at a level from 2 to 14 (:data:`LEVEL_BETWEEN`).

    Args:
        written: What the target writes, as a clause, with what it keeps.
    """
    return LossyPath(
        path=LEVEL_BETWEEN,
        reason=(
            f"An account at a level from 2 to 14 is written {written}.  What "
            "the source lets such a level do (`privilege exec level 5 ...`, a "
            "role's rules) is not translated."
        ),
        severity="warn",
    )

#: For each target that has no built-in role below an administrator, why
#: (a clause of the review line and of the warning).
BELOW_ADMIN_WHY: dict[str, str] = {
    "vyos": (
        "every local login user on VyOS has full configuration access "
        "and sudo"
    ),
    "fortigate_cli": (
        "FortiOS documents no built-in admin profile below super_admin "
        "(prof_admin can change the configuration)"
    ),
}

#: The roles that hold every right on the platform that ships them, by
#: ``vendor_id``, spelled as the platform spells them.  A platform whose
#: parser records no role has none here.  What is close to one and is not
#: here: OS10 ``secadmin``, which configures security and nothing else,
#: and ``netadmin``, which configures everything but that, though the
#: switch gives both privilege level 15 where none is stated; FortiOS
#: ``prof_admin``.
FULL_RIGHTS_ROLES: dict[str, frozenset[str]] = {
    "arista_eos": frozenset({"network-admin"}),
    "aruba_aoscx": frozenset({"administrators"}),
    "aruba_aoss": frozenset({"manager"}),
    "cisco_iosxe": frozenset(),
    "cisco_iosxr": frozenset({"root-lr", "root-system"}),
    # The administrator of a VDC is one of the switch the config is of.
    "cisco_nxos": frozenset({"network-admin", "vdc-admin"}),
    "dell_os10": frozenset({"sysadmin"}),
    "fortigate": frozenset({"super_admin"}),
    "juniper_junos": frozenset({"super-user", "superuser"}),
    "mikrotik_routeros": frozenset({"full"}),
    "opnsense": frozenset(),
    "vyos": frozenset(),
}

#: The targets of :data:`BELOW_ADMIN_WHY` that have roles below an
#: administrator of their own, which an account of their own platform
#: can name: a FortiGate's admin profiles.  VyOS has no role at all, so
#: no tree, a VyOS one included, keeps an account below one there.
_OWN_ROLES_BELOW_ADMIN = frozenset({"fortigate_cli"})


def _vendor_id(target_codec: str) -> str:
    """The ``vendor_id`` of the codec named *target_codec*, from the
    registry (imported here, not at module level: the codecs import this
    module)."""
    from netcanon.migration.codecs.registry import get_codec

    return get_codec(target_codec).capabilities.vendor_id


def same_platform(source_vendor: str, target_codec: str) -> bool:
    """True when a tree stamped *source_vendor* was read by a codec of
    *target_codec*'s platform.

    Args:
        source_vendor: The tree's ``source_vendor`` (a ``vendor_id``).
        target_codec: The name the target codec is registered under.

    Returns:
        False for an empty *source_vendor*.
    """
    if not source_vendor:
        return False
    return source_vendor == _vendor_id(target_codec)


def with_admins_only_where_the_role_is_one(tree: Any, target: Any) -> Any:
    """*tree* with each account at privilege level 15 whose role is not
    one with every right at level 1, where *target* is of another
    platform.

    An account on its own platform keeps the level beside the role: the
    device reads both.

    Args:
        tree: A canonical tree; anything else is returned as it is, and
            so is a tree with no ``source_vendor``, whose roles are no
            platform's.
        target: The target codec.

    Returns:
        *tree* itself where no account changes.  Otherwise a copy that
        shares every other record, with one more row, which counts the
        accounts and names none.
    """
    vendor = getattr(tree, "source_vendor", "")
    users = getattr(tree, "local_users", None) or []
    if not vendor or not users:
        return tree
    full = FULL_RIGHTS_ROLES.get(vendor, frozenset())
    full -= frozenset(getattr(tree, "roles_defined", None) or ())
    limited = [
        user.privilege_level >= ADMIN and bool(user.role) and user.role not in full
        for user in users
    ]
    if not any(limited) or target.capabilities.vendor_id == vendor:
        return tree
    return tree.model_copy(update={
        "local_users": [
            user.model_copy(update={"privilege_level": 1}) if less else user
            for user, less in zip(users, limited, strict=True)
        ],
        "dropped_tier3_sections": [
            *tree.dropped_tier3_sections,
            f"local users: {sum(limited)} at privilege level 15 in a role "
            f"that does not hold every right, or that the config defines: "
            f"what the role allows is not translated, and each is written "
            f"with the rights of an account below an administrator",
        ],
    })


def own_role(user, source_vendor: str, target_codec: str) -> str:
    """The role *user* names, where it is a name of *target_codec*'s
    platform; otherwise ``""``, which every renderer reads as "choose a
    role from the privilege level".

    Args:
        user: A :class:`~netcanon.migration.canonical.intent.CanonicalLocalUser`.
        source_vendor: The tree's ``source_vendor``.
        target_codec: The name the target codec is registered under.

    Returns:
        ``user.role`` or ``""``.
    """
    if same_platform(source_vendor, target_codec):
        return user.role
    return ""


def may_operate(user, source_vendor: str) -> bool:
    """True where *user*'s level, above a look-only account's and below
    an administrator's, is a role that may do more than look: a RouterOS
    user of the shipped group ``write``, which its parser reads at 10.

    Any other platform's level between is a number that gives no right
    of its own ("A level between", above), and so is one of a tree with
    no ``source_vendor``.

    Args:
        user: A local user of the tree.
        source_vendor: The tree's ``source_vendor``.
    """
    return (
        source_vendor == "mikrotik_routeros"
        and 1 < user.privilege_level < ADMIN
    )


def below_admin(user, source_vendor: str, target_codec: str) -> bool:
    """True when *target_codec* has no role for *user*: it is one of
    :data:`BELOW_ADMIN_WHY`, the account is below an administrator, and
    it names no role of the target's platform below one (only a
    FortiGate has such roles: :data:`_OWN_ROLES_BELOW_ADMIN`).

    Args:
        user: A local user of the tree.
        source_vendor: The tree's ``source_vendor``.
        target_codec: The name the target codec is registered under.
    """
    return (
        target_codec in BELOW_ADMIN_WHY
        and user.privilege_level < ADMIN
        and not (
            target_codec in _OWN_ROLES_BELOW_ADMIN
            and own_role(user, source_vendor, target_codec)
        )
    )


def role_defined_line(
    user,
    source_vendor: str,
    defined: Set[str],
    target_codec: str,
    comment_syntax: str = "hash",
) -> str:
    """The comment line written above an account *target_codec*
    writes in a role the source config defines; ``""`` for any other
    account::

        user "<name>" -- review: the role "<role>" is defined by the
        source config, and its definition is not translated: define
        it on the device before this account

    The line is said as a warning of the job
    (:func:`netcanon.migration._said.review`).  The renderer asks only
    of an account it writes, after the role it writes is the one the
    account names (:func:`own_role`).

    Args:
        user: A local user of the tree.
        source_vendor: The tree's ``source_vendor``.
        defined: The tree's ``roles_defined``, as a set: asked once
            an account, a list would be read through for each.
        target_codec: The name the target codec is registered under.
        comment_syntax: As for
            :func:`netcanon.migration._user_secrets.format_review_comment`.

    Returns:
        The line, or ``""``.
    """
    role = own_role(user, source_vendor, target_codec)
    if not role or role not in defined:
        return ""
    separator = "-" if comment_syntax == "xml" else "--"
    where = f'user "{user.name}"'
    why = review(
        f'the role "{role}" is defined by the source config, and its '
        "definition is not translated: define it on the device before "
        "this account",
        where,
    )
    return comment(f"{where} {separator} review: {why}", comment_syntax)


def format_below_admin_comment(
    user, target_codec: str, comment_syntax: str = "hash",
) -> str:
    """The review line written in place of an account
    :func:`below_admin` says the target has no role for::

        user "<name>" -- review: the source gives this account privilege
        level <n>, below an administrator, and <why>; it is left out:
        add it on the device with the rights it should have

    Args:
        user: The local user.
        target_codec: One of :data:`BELOW_ADMIN_WHY`.
        comment_syntax: As for
            :func:`netcanon.migration._user_secrets.format_review_comment`.
    """
    separator = "-" if comment_syntax == "xml" else "--"
    body = (
        f'user "{user.name}" {separator} review: the source gives this '
        f"account privilege level {user.privilege_level}, below an "
        f"administrator, and {BELOW_ADMIN_WHY[target_codec]}; it is left "
        f"out: add it on the device with the rights it should have"
    )
    return comment(body, comment_syntax)


def below_admin_warnings(
    users: Iterable, source_vendor: str, target_codec: str, target_label: str,
) -> list[str]:
    """The job's warning for each account the renderer leaves out for
    :func:`below_admin`.

    The renderer asks first whether the account holds a password and
    whether the target can take it (each a review line of its own), so
    an account is warned of here only where both hold.

    Args:
        users: The tree's ``local_users``.
        source_vendor: The tree's ``source_vendor``.
        target_codec: The name the target codec is registered under.
        target_label: The target's name in the sentence ("VyOS").

    Returns:
        One sentence an account, naming it and never a secret of it.
    """
    if target_codec not in BELOW_ADMIN_WHY:
        return []
    return [
        f'Local user "{user.name}" is not written for {target_label}: '
        f"the source gives it privilege level {user.privilege_level}, "
        f"below an administrator, and {BELOW_ADMIN_WHY[target_codec]}.  "
        f"It is a review comment; add it on the device with the rights "
        f"it should have."
        for user in users
        if not holds_no_secret(user.hashed_password)
        and is_migratable(user.hashed_password, target_codec)
        and below_admin(user, source_vendor, target_codec)
    ]
