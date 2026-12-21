"""The SNMPv3 trap targets of a VyOS config: each read whole, or a row.

VyOS sends a host SNMPv3 notifications through ``service snmp v3
trap-target <address>``.  The target names the security name it is sent
as (``user``) and holds keys of its own -- an authentication key and a
privacy key, each of which the commit requires -- with ``type``, whose
default is ``inform``, ``port`` (162) and ``protocol`` (UDP) (VyOS
documentation, "SNMP", ``service snmp v3 trap-target``).

The tree holds such a host as an address, a user and a level
(``CanonicalSNMPTrapHost``), and the keys on the user.  So a trap target
is read as a host only where it states nothing the host and its user do
not: ``type trap``, port 162 and UDP (stated or by default), a ``user``
the config declares under ``v3 user``, and for authentication and for
privacy the same protocol as that user and the same key in the same leaf
(``plaintext-password`` beside ``plaintext-password``).  Its level is
``priv``: a trap target is sent with both keys.  The renderer writes a
host so (:func:`target_lines`), and only beside a user it writes.

Any other trap target -- an ``inform``, another port, keys that are not
its user's, a statement this reader does not read -- is no host, and the
parse has a row for it (:data:`ROW`): what it states has no place in the
tree.  Up to 0.8.2 the parser read no ``v3 trap-target`` and gave no row
for one either: such a target was left out of every output with nothing
said.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ...canonical.intent import CanonicalSNMPTrapHost
from ...limits import ticked

#: The row of the parse for the trap targets that are not read.
ROW = "service snmp v3 trap-target"

#: The leaves of a trap target this reader reads, by the node they are
#: in (``()`` for the target itself).
_LEAVES: dict[tuple[str, ...], frozenset[str]] = {
    (): frozenset({"type", "user", "port", "protocol"}),
    ("auth",): frozenset({"type", "plaintext-password", "encrypted-password"}),
    ("privacy",): frozenset({"type", "plaintext-password", "encrypted-password"}),
}

#: For each side of a target, the fields of the parser's user record
#: (``vyos.parse``) that hold its protocol, its key and the key's kind.
_SIDES = (
    ("auth", "auth_proto", "auth_pass", "auth_kind"),
    ("privacy", "priv_proto", "priv_pass", "priv_kind"),
)


class V3TrapTargets:
    """The ``service snmp v3 trap-target`` nodes of one parse, gathered a
    statement at a time and read after the last line
    (:meth:`resolve`), when every user is known."""

    def __init__(self) -> None:
        # Each target by its address, in the order met: what it states,
        # keyed ``"<leaf>"`` or ``"<node> <leaf>"``.
        self._targets: dict[str, dict[str, str]] = {}
        # The targets that state something this reader does not read.
        self._unread: set[str] = set()

    def target(self, address: str) -> None:
        """The node of the target at *address* opens."""
        self._targets.setdefault(address, {})

    def node(
        self, address: str, under: tuple[str, ...] | None, word: str, name: str,
    ) -> None:
        """A node *word* [*name*] opens in the target at *address*, under
        the nodes whose words are *under* (``None``: deeper than any
        statement this reader reads).

        ``auth`` and ``privacy`` are nodes of the target.  And the
        conversion of a set form makes nodes of two leaves: ``user
        <name>``, a word that heads a node on another path, and
        ``protocol udp``, a leaf of words it does not know, which is a
        node ``protocol`` holding a node ``udp``.  Any other node is a
        statement this reader does not read.
        """
        statement = self._targets.setdefault(address, {})
        if under is None:
            self._unread.add(address)
            return
        if not under and word in ("auth", "privacy") and not name:
            return
        if not under and word == "user" and name:
            statement["user"] = name
            return
        if not under and word == "protocol" and not name:
            return
        if under == ("protocol",) and not name:
            statement["protocol"] = word
            return
        self._unread.add(address)

    def leaf(
        self, address: str, under: tuple[str, ...] | None, key: str, value: str,
    ) -> None:
        """A leaf *key* *value* of the target at *address*, in the nodes
        whose words are *under* (``None``: deeper than any statement
        this reader reads)."""
        statement = self._targets.setdefault(address, {})
        if under is not None and value and key in _LEAVES.get(under, frozenset()):
            statement[" ".join((*under, key))] = value
        else:
            self._unread.add(address)

    def resolve(self, users: dict[str, dict]) -> tuple[list[CanonicalSNMPTrapHost], bool]:
        """The hosts the trap targets make, given each user the config
        declares under ``v3 user`` by name (the parser's records), and
        whether any target is not read.

        Returns:
            ``(hosts, unread)``: a host for each target that states only
            what it and its user hold, in the order met; and ``True``
            where a target is not read, and is the parse's :data:`ROW`.
        """
        hosts: list[CanonicalSNMPTrapHost] = []
        unread = False
        for address, statement in ticked(self._targets.items()):
            user = users.get(statement.get("user", ""))
            if address in self._unread or user is None or not _sent_as(statement, user):
                unread = True
                continue
            hosts.append(CanonicalSNMPTrapHost(
                address=address, v3_user=statement["user"], security_level="priv",
            ))
        return hosts, unread


def _sent_as(statement: dict[str, str], user: dict) -> bool:
    """Whether a trap target that states *statement* is sent traps as
    *user* states, and no other way: ``type trap``, port 162, UDP, and
    on each side the user's protocol and the user's key, in the leaf the
    user holds it in."""
    from ..._usm_keys import LOCALISED, PLAINTEXT  # lazy: policy module

    if statement.get("type") != "trap":
        return False  # the default is ``inform``
    if statement.get("port", "162") != "162" or statement.get("protocol", "udp") != "udp":
        return False
    for side, proto, key, kind in _SIDES:
        plain = statement.get(f"{side} plaintext-password", "")
        derived = statement.get(f"{side} encrypted-password", "")
        if bool(plain) == bool(derived):
            return False  # VyOS takes exactly one of the two
        stated = statement.get(f"{side} type", "").lower()
        if not stated or stated != user[proto]:
            return False
        if (plain or derived) != user[key]:
            return False
        if user[kind] != (PLAINTEXT if plain else LOCALISED):
            return False
    return True


def target_lines(
    hosts: Iterable[CanonicalSNMPTrapHost],
    keys: dict[str, tuple[tuple[str, str, str], tuple[str, str, str]]],
    value: Callable[[str], str],
) -> list[str]:
    """The ``trap-target`` nodes of *hosts*, inside ``v3 { }``, each sent
    traps as its user with the keys the output gives the user.

    Args:
        hosts: The hosts to write, each sent SNMPv3 notifications at
            ``priv`` as a user the output writes.
        keys: For each such user, by name, ``(auth, privacy)``: each the
            leaf the output writes its key in, the key and its ``type``.
        value: How the renderer writes a value as one leaf's value.

    Returns:
        The lines, indented for their place in ``v3 { }``, in the order
        of *hosts*; the leaves of each in VyOS's order.
    """
    out: list[str] = []
    for host in ticked(hosts):
        auth, privacy = keys[host.v3_user]
        out.append(f"            trap-target {host.address} {{")
        for side, (leaf, key, kind) in (("auth", auth), ("privacy", privacy)):
            out.append(f"                {side} {{")
            out.append(f"                    {leaf} {value(key)}")
            out.append(f"                    type {kind}")
            out.append("                }")
        out.append("                type trap")
        out.append(f"                user {host.v3_user}")
        out.append("            }")
    return out
