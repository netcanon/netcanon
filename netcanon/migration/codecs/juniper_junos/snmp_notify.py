"""The SNMPv3 trap hosts of a Junos config, read from the statements
that make one, and the same statements as the renderer writes them.

Junos sends an SNMPv3 notification to a host through four statements
together (Juniper, "SNMPv3 Traps"; "Access Privileges for an SNMP
Group"):

* ``snmp v3 notify <n> type trap tag <tag>``: a kind of notification
  and the tag that chooses where it goes;
* ``snmp v3 target-address <t> address <ip> tag-list "<tags>"
  target-parameters <p>``: a host, chosen by a tag on its list;
* ``snmp v3 target-parameters <p> parameters message-processing-model
  v3 security-model usm security-level <level> security-name <user>``:
  the user the host is sent the notification as, and the level;
* ``snmp v3 vacm access group <g> default-context-prefix
  security-model usm security-level <level> notify-view <view>``, with
  ``snmp view <view> oid ...``: the notifications the user's group may
  send.  With no notify view the group may send none, and the host is
  sent nothing.

A host is read (:meth:`V3Notifications.resolve`) only where each
statement of it is one this module reads, and the source device sends
it something: the parameters say v3 and USM, a ``type trap`` entry's
tag is on its list, and the user's group has a notify view at its
level or below.  A ``type inform`` entry, a port other than 162, a
routing instance, a notify filter, a host its group may send nothing:
none of it is held by the tree, and such a host stays a row of the
parse, as every one of these statements was up to 0.8.2.  A notify
view, and the access entry that names it, are rows too, unless the
view is every notification (``oid .1 include`` and nothing else) and
a host read here is sent it -- which is what a host in the tree is
sent: a Cisco ``snmp-server host ... version 3`` line gives its user's
group such a view of its own, and every target writes the host that
way.  A view of every notification that no host read here is sent is
held by nothing in the tree, and is a row.  And a notify view that is
not every notification restricts the user's group: the parser leaves
the user out, and every host read here that is sent as it, once the
hosts are read (:class:`.._helpers.V3Groups`).

The renderer writes a host in the same shape (:func:`v3_host_lines`), so
that the parser reads back what it wrote.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ...canonical.intent import CanonicalSNMP, CanonicalSNMPTrapHost
from ...limits import ticked
from .._helpers import V3_EVERY_OBJECT_VIEW

#: Junos's security levels, as the tree writes them.
LEVELS = {"none": "noauth", "authentication": "auth", "privacy": "priv"}

#: The tree's security levels, as Junos writes them.
JUNOS_LEVEL = {tree: junos for junos, tree in LEVELS.items()}

#: How strong each Junos level is: an access entry at a level allows a
#: message at that level or a stronger one (RFC 3415, the
#: ``vacmAccessSecurityLevel`` it stands for, a minimum).
_RANK = {"none": 0, "authentication": 1, "privacy": 2}

#: The rows of ``dropped_tier3_sections`` that the statements this
#: module reads are named by, where they are not read.
LABELS = frozenset({
    "set snmp v3 target-address",
    "set snmp v3 target-parameters",
    "set snmp v3 notify",
    "set snmp v3 vacm access",
    "set snmp view",
})

#: The names the renderer gives what it writes.  The tree holds no name
#: for any of them.
TAG = "v3-traps"
VIEW = "all-notifications"

#: The view a group of every object reads (:func:`v3_group_lines`).
EVERY_OBJECT = V3_EVERY_OBJECT_VIEW

#: The OIDs a view of every notification is written with.
_EVERY_OID = frozenset({".1", "1"})


def statement_key(tokens: list[str]) -> str | None:
    """The key of the statement *tokens* (``snmp ...``, as a ``set``
    line holds it after ``set``) among those this module reads: what
    :meth:`V3Notifications.resolve` returns for it where it is read.
    ``None`` for any other statement."""
    if tokens[:2] == ["snmp", "view"] and len(tokens) >= 3:
        return f"view {tokens[2]}"
    if tokens[:2] == ["snmp", "v3"] and len(tokens) >= 4:
        if tokens[2] in ("target-address", "target-parameters", "notify"):
            return f"{tokens[2]} {tokens[3]}"
        if tokens[2:4] == ["vacm", "access"]:
            return "access " + " ".join(tokens[4:])
    return None


class V3Notifications:
    """The statements of a parse that make SNMPv3 trap hosts, gathered
    a line at a time and read when the whole config has been."""

    def __init__(self) -> None:
        self._targets: dict[str, dict[str, str]] = {}
        self._parameters: dict[str, dict[str, str]] = {}
        self._notify: dict[str, dict[str, str]] = {}
        #: The names of each kind with a statement this module does not
        #: read, which keeps the whole record from being read.
        self._other: set[tuple[str, str]] = set()
        #: Each access line: its key, and the group, model, level and
        #: notify view of the one shape that is read.
        self._access: list[tuple[str, tuple[str, str, str, str] | None]] = []
        self._views: dict[str, list[tuple[str, str]]] = {}

    def statement(self, tokens: list[str]) -> None:
        """Gather ``snmp v3 target-address | target-parameters | notify
        | vacm access ...``, *tokens* after ``v3``."""
        kind = tokens[0] if tokens else ""
        if kind == "vacm" and tokens[1:2] == ["access"]:
            rest = tokens[2:]
            shape = (
                len(rest) == 9
                and rest[0] == "group"
                and rest[2] == "default-context-prefix"
                and rest[3] == "security-model"
                and rest[5] == "security-level"
                and rest[6] in _RANK
                and rest[7] == "notify-view"
            )
            self._access.append((
                "access " + " ".join(rest),
                (rest[1], rest[4], rest[6], rest[8]) if shape else None,
            ))
            return
        if kind not in ("target-address", "target-parameters", "notify") or len(tokens) < 2:
            return
        name, attrs = tokens[1], tokens[2:]
        if kind == "target-address":
            record = self._targets.setdefault(name, {})
            if len(attrs) == 2 and attrs[0] in ("address", "tag-list", "target-parameters"):
                record[attrs[0]] = attrs[1]
                return
            if attrs == ["port", "162"]:
                return
        elif kind == "target-parameters":
            record = self._parameters.setdefault(name, {})
            if len(attrs) == 3 and attrs[0] == "parameters" and attrs[1] in (
                "message-processing-model", "security-model",
                "security-level", "security-name",
            ):
                record[attrs[1]] = attrs[2]
                return
        else:
            record = self._notify.setdefault(name, {})
            if len(attrs) == 2 and attrs[0] in ("type", "tag"):
                record[attrs[0]] = attrs[1]
                return
        self._other.add((kind, name))

    def view(self, tokens: list[str]) -> None:
        """Gather ``snmp view <name> oid <oid> include | exclude``,
        *tokens* after ``snmp``."""
        if len(tokens) < 2:
            return
        record = self._views.setdefault(tokens[1], [])
        if len(tokens) == 5 and tokens[2] == "oid" and tokens[4] in ("include", "exclude"):
            record.append((tokens[3], tokens[4]))
        else:
            self._other.add(("view", tokens[1]))

    def resolve(self, snmp: CanonicalSNMP) -> set[str]:
        """Add to *snmp* each host the gathered statements make, and
        return the key (:func:`statement_key`) of every statement read.

        Called once, after the last line, when every user's group is
        known.
        """
        read: set[str] = set()
        defined = {
            name for name, oids in ticked(self._views.items())
            if any(how == "include" for _oid, how in oids)
        }
        every = {
            name for name in ticked(defined)
            if ("view", name) not in self._other
            and all(oid in _EVERY_OID and how == "include" for oid, how in self._views[name])
        }
        # The weakest level at which each group may send a notification.
        weakest: dict[str, int] = {}
        for _key, shape in ticked(self._access):
            if shape is None:
                continue
            group, model, level, view = shape
            if model in ("usm", "any") and view in defined:
                weakest[group] = min(_RANK[level], weakest.get(group, _RANK[level]))
        # The strongest level of a host read here, by its user's group.
        strongest: dict[str, int] = {}
        groups = {user.name: user.group for user in ticked(snmp.v3_users)}
        trap_tags = {
            entry["tag"] for name, entry in ticked(self._notify.items())
            if ("notify", name) not in self._other
            and entry.get("type") == "trap" and "tag" in entry
        }
        tags_read: set[str] = set()
        seen: set[tuple[str, str, str]] = set()
        for name, target in ticked(self._targets.items()):
            chosen = [tag for tag in target.get("tag-list", "").split() if tag in trap_tags]
            via = target.get("target-parameters", "")
            parameters = self._parameters.get(via)
            address = target.get("address", "")
            if (
                ("target-address", name) in self._other
                or not address or not chosen or parameters is None
                or ("target-parameters", via) in self._other
                or parameters.get("message-processing-model") != "v3"
                or parameters.get("security-model") != "usm"
            ):
                continue
            level = parameters.get("security-level", "")
            user = parameters.get("security-name", "")
            group = groups.get(user, "")
            if (
                level not in _RANK or not user or not group
                or weakest.get(group, _RANK["privacy"] + 1) > _RANK[level]
            ):
                continue
            read.update((f"target-address {name}", f"target-parameters {via}"))
            tags_read.update(chosen)
            strongest[group] = max(_RANK[level], strongest.get(group, _RANK[level]))
            if (address, user, level) in seen:
                continue
            seen.add((address, user, level))
            snmp.trap_hosts.append(CanonicalSNMPTrapHost(
                address=address, v3_user=user, security_level=LEVELS[level],
            ))
        read.update(
            f"notify {name}" for name, entry in ticked(self._notify.items())
            if entry.get("tag") in tags_read and ("notify", name) not in self._other
        )
        # An access entry of every notification, and its view, are what
        # a host read here is sent where the host's group is the entry's
        # and the host's level is the entry's or a stronger one.  Any
        # other is held by nothing in the tree, and stays a row.
        for key, shape in ticked(self._access):
            if shape is None:
                continue
            group, model, level, view = shape
            if (
                model in ("usm", "any") and view in every
                and _RANK[level] <= strongest.get(group, -1)
            ):
                read.update((key, f"view {view}"))
        return read


def v3_group_lines(
    groups: Iterable[tuple[str, str, str]], quote: Callable[[str], str],
) -> list[str]:
    """The ``set`` lines that declare the groups *groups*, each
    ``(group, level, access)`` as ``V3Groups`` gives them
    (``v3_groups_declared`` in ``codecs/_helpers.py``): an access entry
    of the group at the level, for the users' own model, that reads a
    view of every object, and writes it where the group writes.

    Args:
        groups: The groups to declare.
        quote: The renderer's quoting of a name (``_quote_if_needed``).
    """
    lines: list[str] = []
    for group, level, access in ticked(groups):
        entry = (
            f"set snmp v3 vacm access group {quote(group)} default-context-prefix "
            f"security-model usm security-level {JUNOS_LEVEL[level]}"
        )
        lines.append(f"{entry} read-view {EVERY_OBJECT}")
        if access == "read-write":
            lines.append(f"{entry} write-view {EVERY_OBJECT}")
    if lines:
        lines.append(f"set snmp view {EVERY_OBJECT} oid .1 include")
    return lines


def v3_host_lines(
    hosts: Iterable[tuple[str, str, str, str]], quote: Callable[[str], str],
) -> list[str]:
    """The ``set`` lines of the SNMPv3 trap hosts *hosts*, each
    ``(address, user, group, level)`` with the level as the tree writes
    it: a target address and its parameters for each, one notify entry
    whose tag every host is on, and for each group and level a notify
    view of every notification -- the shape :class:`V3Notifications`
    reads.

    Args:
        hosts: The hosts, each of a user the output writes in a group.
        quote: The renderer's quoting of a name (``_quote_if_needed``).
    """
    lines: list[str] = []
    access: dict[tuple[str, str], None] = {}
    for number, (address, user, group, level) in enumerate(ticked(hosts), start=1):
        target = f"set snmp v3 target-address v3-trap-{number}"
        parameters = f"set snmp v3 target-parameters v3-trap-{number} parameters"
        lines += [
            f"{target} address {address}",
            f"{target} tag-list {TAG}",
            f"{target} target-parameters v3-trap-{number}",
            f"{parameters} message-processing-model v3",
            f"{parameters} security-model usm",
            f"{parameters} security-level {JUNOS_LEVEL[level]}",
            f"{parameters} security-name {quote(user)}",
        ]
        access[(group, JUNOS_LEVEL[level])] = None
    if not lines:
        return lines
    lines += [f"set snmp v3 notify {TAG} type trap", f"set snmp v3 notify {TAG} tag {TAG}"]
    lines += [
        f"set snmp v3 vacm access group {quote(group)} default-context-prefix "
        f"security-model usm security-level {level} notify-view {VIEW}"
        for group, level in access
    ]
    lines.append(f"set snmp view {VIEW} oid .1 include")
    return lines
