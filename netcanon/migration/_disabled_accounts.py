"""An account the source holds disabled: no one logs in with it there.

RouterOS (``/user add ... disabled=yes``), OPNsense (``<disabled>`` of a
``<user>``) and VyOS (``system login user <name> disable``) lock an
account and keep it, password and all.  Their parsers read such an
account into the tree with ``CanonicalLocalUser.disabled`` set.  A
renderer that did not know the flag would write the account live: a login
the source refuses, open on the target.  So no renderer is handed one by
default:

* a codec says, an account at a time, that it writes the account back
  disabled (``CodecBase.writes_disabled_user``, which no codec does
  unless it says so).  The three above say it of an account of their own
  platform whose password they write (:func:`its_own_disabled_account`);
* the tree goes through :func:`without_disabled_accounts` for the target
  as soon as it is parsed, before anything of the pipeline reads it, and
  after the transforms, which can merge two accounts; and again at the
  boundary every ``render`` crosses (``CodecBase``), for a caller that is
  not the pipeline.  Every other account the source holds
  disabled is left out there, and a row of ``dropped_tier3_sections``
  counts them and names none;
* where two accounts are merged by a rename and one of the two is
  disabled, the merged account is (``canonical.local_user_names``): the
  password of a locked account is never put on one that is open.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ._roles import same_platform
from ._tier3_detection import is_disabled_account_part_row, left_out_rows
from ._user_secrets import holds_no_secret

#: Whether a target writes *(user, source_vendor)* and writes it disabled.
WritesDisabled = Callable[[Any, str], bool]

#: The words of the row for an account a platform holds disabled: where
#: its config states accounts, by ``vendor_id``.
_WHERE_ACCOUNTS_ARE: dict[str, tuple[str, ...]] = {
    "mikrotik_routeros": ("user",),
    "opnsense": ("system", "user"),
    "vyos": ("system", "login", "user"),
}


def without_disabled_accounts(tree: Any, writes: WritesDisabled) -> Any:
    """*tree* without each account the source holds disabled that the
    target does not write as disabled.

    Args:
        tree: A canonical tree; anything else is returned as it is.
        writes: The target's ``writes_disabled_user``.

    Returns:
        *tree* itself where no account is left out.  Otherwise a copy
        that shares every record it keeps, with one more row, which
        counts the accounts left out and names none.  Where none of
        them is kept, that row stands for the rows of their parts too.
    """
    users = getattr(tree, "local_users", None) or []
    vendor = getattr(tree, "source_vendor", "")
    kept = [
        user for user in users
        if not getattr(user, "disabled", False) or writes(user, vendor)
    ]
    if len(kept) == len(users):
        return tree
    where = _WHERE_ACCOUNTS_ARE.get(vendor, ("local", "user"))
    parts = any(user.disabled for user in kept)
    return tree.model_copy(update={
        "local_users": kept,
        "dropped_tier3_sections": [
            *(
                row for row in tree.dropped_tier3_sections
                if parts or not is_disabled_account_part_row(row)
            ),
            *left_out_rows(
                [("disabled-user", where)] * (len(users) - len(kept)),
                rest="disabled-user",
            ),
        ],
    })


def its_own_disabled_account(user: Any, source_vendor: str, codec: Any) -> bool:
    """Whether *user* is an account of *codec*'s own platform that its
    renderer writes: a local account with a password the target takes.

    One with no password is left out as the source's other disabled
    accounts are: a RouterOS export holds none, and an account written
    with a blank one is open to anybody once it is enabled.

    Args:
        user: A :class:`~netcanon.migration.canonical.intent.CanonicalLocalUser`.
        source_vendor: The tree's ``source_vendor``.
        codec: The target codec.
    """
    return (
        same_platform(source_vendor, codec.name)
        and user.remote_login is None
        and not holds_no_secret(user.hashed_password)
        and codec.takes_password(user.hashed_password)
    )
