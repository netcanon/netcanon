"""The VRRP groups of a FortiOS interface: their reader and their writer.

FortiOS keeps the two families apart (Fortinet, *Administration Guide*,
"Adding IPv4 and IPv6 virtual routers to an interface"):

* IPv4: ``config vrrp / edit <vrid> / set vrip <address>`` in the
  interface's edit.
* IPv6: in the interface's ``config ipv6`` table, ``config vrrp6 / edit
  <vrid> / set vrip6 <address>``, and beside that table ``set
  vrip6_link_local <address>``, the one virtual link-local address of the
  interface's IPv6 groups.

Up to 0.8.2 an IPv6 virtual address was written as ``set vrip6`` in
``config vrrp``, which has no such setting, and read from there alone.
That form is still read.

The tree holds one group for an id, with its IPv4 and its IPv6 virtual
addresses, as every other codec makes it.  So a ``vrrp6`` entry is added
to the ``vrrp`` entry of the same id; where the two state another
priority, preemption or interval, the IPv4 one's is kept and a row says
so.  An entry of ``set status disable`` ("Enable/disable this VRRP
configuration") backs up no address: it is left out, with a row of the
statements that are not in force.  ``set vrdst`` and ``set vrdst6`` name
the destinations whose route the group watches (Fortinet, "Using a Second
Destination IP (VRDST)"): addresses, not interfaces, so not
``track_interfaces``, which up to 0.8.2 held them and every other
renderer wrote as an interface (``track interface <address>`` on Junos).
A row says so.  ``vrgrp``, ``start-time``, ``vrdst-priority``,
``accept-mode`` and ``vrrp-virtual-mac`` are not read.

``set version`` (2 or 3) in ``config vrrp`` is the group's VRRP
version.  Up to 0.8.2 it was not read, and nothing said so.  Where it
is not stated the group has none: FortiOS's own is not established
(``VRRP_VERSION_NOT_STATED``).  No page read shows it in ``config
vrrp6``, so a group of IPv6 alone is written without it, and a
comment line says so.

FortiOS has no setting for a key its groups share (Fortinet's CLI
reference has none under ``config vrrp``, and its Technical Tip on VRRP
says MD5 authentication is not possible), so a group is written without
one and a comment line says so.  Up to 0.8.2 one was written as ``set
authentication``, and read from there.

``adv-interval`` is a number of seconds, 1 to 255, up to FortiOS 7.4, and
of milliseconds, 250 to 255000, from 7.6.0 (Fortinet, *New Features*
7.6.0, "Configure the VRRP hello timer in milliseconds").  The tree holds
whole seconds.  The release is the one the export's first line states; a
number past 255 is one of milliseconds whatever it states.  The writer
does not know which release the output is for: it writes seconds, and
milliseconds for a config read from FortiOS 7.6 or later.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..._said import review
from ...canonical.intent import CanonicalInterface, CanonicalVRRPGroup
from ...limits import ticked
from .._helpers import VRRP_VERSION_NOT_STATED, _is_link_local_v6, a_few_named

if TYPE_CHECKING:
    from .parse import _EditBlock


# ---------------------------------------------------------------------------
# What is read
# ---------------------------------------------------------------------------


@dataclass
class VrrpFound:
    """What the reader says of the groups it reads: names of interfaces
    and ids, and no value."""

    #: The groups that watch a destination, by the setting.
    watching: dict[str, list[str]] = field(default_factory=dict)
    #: The ids whose two families state other settings.
    differ: list[str] = field(default_factory=list)
    #: The entries that are not in force (``left_out_rows``).
    left_out: list[tuple[str, list[str]]] = field(default_factory=list)
    #: The groups whose interval is no whole number of seconds.
    between: list[str] = field(default_factory=list)
    #: The groups with a ``set authentication``.
    keyed: list[str] = field(default_factory=list)
    #: The groups whose ``set version`` is neither 2 nor 3.
    odd_version: list[str] = field(default_factory=list)
    #: The release the export states (``CanonicalIntent.source_version``).
    release: str = ""

    def seconds(self, words: list[str] | None, at: str) -> int:
        """The seconds an ``adv-interval`` states for the group *at*; 1,
        FortiOS's own, where it states none."""
        stated = _whole(words, 0)
        if stated < 1:
            return 1
        if stated <= 255 and not in_milliseconds(self.release):
            return stated
        whole, rest = divmod(stated, 1000)
        if rest:
            self.between.append(at)
            whole += 1
        # 255 seconds is the most of either unit; FortiOS prints no more.
        return min(whole, 255)

    def rows(self) -> list[str]:
        """The rows of ``dropped_tier3_sections``, but for the
        statements left out."""
        rows = [
            f"config system interface / {_TABLE_OF[setting]} (on "
            f"{a_few_named(names)}): set {setting}, a destination whose "
            "route the group watches; the tree holds no such "
            "destination, and the VRRP of the other platforms tracks an "
            "interface; not translated"
            for setting, names in self.watching.items()
        ]
        if self.differ:
            rows.append(
                "config system interface / config ipv6 / config vrrp6 (on "
                f"{a_few_named(self.differ)}): a priority, preemption or "
                "interval other than the config vrrp entry of the same id "
                "states -- the tree holds one group for both, translated "
                "with the config vrrp entry's"
            )
        if self.between:
            rows.append(
                f"config system interface / config vrrp (on "
                f"{a_few_named(self.between)}): an adv-interval that is no "
                "whole number of seconds; the tree holds whole seconds, "
                "and it is translated as the next one up"
            )
        if self.keyed:
            rows.append(
                f"config system interface / config vrrp (on "
                f"{a_few_named(self.keyed)}): set authentication, a setting "
                "FortiOS does not have there; not translated"
            )
        if self.odd_version:
            rows.append(
                f"config system interface / config vrrp (on "
                f"{a_few_named(self.odd_version)}): a set version that is "
                "neither 2 nor 3; not translated"
            )
        return rows

    def version(self, words: list[str] | None, at: str) -> int | None:
        """The VRRP version ``set version`` states for the group *at*;
        FortiOS's own where it states none, which is not established."""
        if not words:
            return VRRP_VERSION_NOT_STATED["fortigate_cli"]
        if words[0] in ("2", "3"):
            return int(words[0])
        self.odd_version.append(at)
        return None


def in_milliseconds(release: str) -> bool:
    """Whether FortiOS *release* (``7.6.2``) keeps ``adv-interval`` in
    milliseconds; False where no release is stated."""
    major, _, rest = release.partition(".")
    minor = rest.partition(".")[0]
    if not (major.isdecimal() and minor.isdecimal()):
        return False
    # Two short numbers of a release, read as text of one width.
    return (major.zfill(4), minor.zfill(4)) >= ("0007", "0006")


#: The table each destination setting is in.
_TABLE_OF = {"vrdst": "config vrrp", "vrdst6": "config ipv6 / config vrrp6"}


def _whole(words: list[str] | None, otherwise: int) -> int:
    """The number a setting states, or *otherwise*."""
    try:
        return int(words[0]) if words else otherwise
    except ValueError:
        return otherwise


def _stated_address(words: list[str] | None) -> str:
    """The address a setting states; ``::`` and ``0.0.0.0`` are how an
    export prints that there is none."""
    text = words[0] if words else ""
    return "" if text in ("::", "0::", "0.0.0.0") else text


def _group(
    entry: _EditBlock, addresses: list[str], more: list[str],
    found: VrrpFound, at: str,
) -> CanonicalVRRPGroup | None:
    """The group *entry* states with the IPv4 virtual *addresses* and the
    IPv6 ones in *more*, called *at* in a row; ``None`` where its id is
    none (Fortinet's range is 1 to 255), where it has no virtual address,
    which FortiOS refuses, and where it is ``set status disable``, which
    *found* is told."""
    vrid = _whole([entry.edit_id], 0)
    if not 1 <= vrid <= 255 or not (addresses or more):
        return None
    status = entry.settings.get("status")
    if status and status[0].lower() == "disable":
        found.left_out.append(("disabled-vrrp", ["interface", *at.split(" ")]))
        return None
    preempt = entry.settings.get("preempt")
    if entry.settings.get("authentication"):
        found.keyed.append(at)
    return CanonicalVRRPGroup(
        group_id=vrid,
        mode="vrrp",
        virtual_ips=addresses,
        virtual_ipv6s=more,
        # 1-255 on FortiOS; a value past either end is not one it prints.
        priority=max(1, min(_whole(entry.settings.get("priority"), 100), 255)),
        # ``enable`` where it is not stated.
        preempt=preempt[0].lower() == "enable" if preempt else True,
        advertisement_interval=found.seconds(entry.settings.get("adv-interval"), at),
    )


def _entries(tables: list, path: str) -> Iterator[_EditBlock]:
    for table in ticked(tables):
        if table.config_path == path:
            yield from ticked(table.edits)


def read_vrrp_groups(
    edit: _EditBlock, found: VrrpFound,
) -> list[CanonicalVRRPGroup]:
    """The VRRP groups of the interface *edit* is, in the order stated.

    Args:
        edit: The interface's entry of ``config system interface``.
        found: Where the rows are gathered.
    """
    groups: list[CanonicalVRRPGroup] = []
    by_id: dict[int, CanonicalVRRPGroup] = {}
    for entry in _entries(edit.sub_blocks, "vrrp"):
        at = f"{edit.edit_id} vrrp {entry.edit_id}"
        address = _stated_address(entry.settings.get("vrip"))
        # The form this codec wrote up to 0.8.2.
        in_vrrp = _stated_address(entry.settings.get("vrip6"))
        group = _group(
            entry, [address] if address else [], [in_vrrp] if in_vrrp else [],
            found, at,
        )
        if group is None:
            continue
        group.vrrp_version = found.version(entry.settings.get("version"), at)
        if entry.settings.get("vrdst"):
            found.watching.setdefault("vrdst", []).append(at)
        groups.append(group)
        by_id.setdefault(group.group_id, group)

    # An entry stated twice is one: the later one's.
    six: dict[int, CanonicalVRRPGroup] = {}
    for table in ticked(edit.sub_blocks):
        if table.config_path != "ipv6":
            continue
        shared = _stated_address(table.settings.get("vrip6_link_local"))
        link_local = [shared] if _is_link_local_v6(shared) else []
        for entry in _entries(table.sub_blocks, "vrrp6"):
            at = f"{edit.edit_id} vrrp6 {entry.edit_id}"
            address = _stated_address(entry.settings.get("vrip6"))
            group = _group(
                entry, [], [address, *link_local] if address else [], found, at,
            )
            if group is None:
                continue
            if entry.settings.get("vrdst6"):
                found.watching.setdefault("vrdst6", []).append(at)
            six[group.group_id] = group
    for vrid, group in six.items():
        four = by_id.get(vrid)
        if four is None:
            groups.append(group)
            continue
        four.virtual_ipv6s = list(dict.fromkeys(
            [*four.virtual_ipv6s, *group.virtual_ipv6s]
        ))
        if (four.priority, four.preempt, four.advertisement_interval) != (
            group.priority, group.preempt, group.advertisement_interval,
        ):
            found.differ.append(f"{edit.edit_id} vrrp6 {vrid}")
    return groups


# ---------------------------------------------------------------------------
# What is written
# ---------------------------------------------------------------------------


def _settings_lines(group: CanonicalVRRPGroup, times: int) -> list[str]:
    """The settings both tables take, each left out where it is what
    FortiOS has without it; an interval is written *times* its seconds."""
    lines = []
    if group.priority != 100:
        lines.append(f"    set priority {group.priority}")
    if not group.preempt:
        lines.append("    set preempt disable")
    if group.advertisement_interval != 1:
        lines.append(f"    set adv-interval {group.advertisement_interval * times}")
    return lines


def _tracking_lines(group: CanonicalVRRPGroup, where: str) -> list[str]:
    """FortiOS's VRRP watches the route to a destination ADDRESS (``set
    vrdst``), not an interface.  Up to 0.8.2 the first tracked interface
    was written there as if it were one."""
    if not group.track_interfaces:
        return []
    return ["    # review: " + review(
        "FortiOS's VRRP watches a destination's route (set vrdst), not an "
        "interface; the tracking of " + ", ".join(group.track_interfaces)
        + " is not written",
        f"{where}, vrrp {group.group_id}",
    )]


def _no_key_lines(group: CanonicalVRRPGroup, at: str) -> list[str]:
    """The comment line of a group whose key is not written: where it
    is, never what it is."""
    if not group.authentication:
        return []
    return ["    # review: " + review(
        "FortiOS has no setting for a VRRP authentication key: the group is "
        "written with none, and its other routers must use none either",
        at,
    )]


def _no_version_lines(group: CanonicalVRRPGroup, at: str) -> list[str]:
    """The comment line of a group of IPv6 alone whose version is not
    written: no page read shows ``set version`` in ``config vrrp6``."""
    if group.vrrp_version is None:
        return []
    return ["    # review: " + review(
        f"the group runs VRRP version {group.vrrp_version}, and FortiOS's "
        "config vrrp6 is written with no version: its other routers must "
        "run the version FortiOS runs",
        at,
    )]


def vrrp_lines(iface: CanonicalInterface, times: int = 1) -> list[str]:
    """The ``config vrrp`` table of an interface's edit, with no
    indentation of its own; empty where it has no group for it.

    A group of another protocol (HSRP, CARP) is a comment line there: the
    protocols do not work together, so the group is made again on the
    target.  ``vrip`` is one address, and the rest of a group's are a
    comment line.

    Args:
        iface: The interface.
        times: What an interval in seconds is multiplied by.
    """
    where = f"interface {iface.name}"
    lines: list[str] = []
    for group in iface.vrrp_groups:
        if group.mode != "vrrp":
            lines.append("    # review: " + review(
                f"vrrp_groups[{group.group_id}] mode={group.mode!r} has no "
                "FortiOS equivalent — VRRP is the only L3 redundancy "
                "protocol on FortiOS",
                where,
            ))
            continue
        if group.virtual_ipv6s and not group.virtual_ips:
            continue
        entry = [f"edit {group.group_id}"]
        if group.virtual_ips:
            first, *rest = group.virtual_ips
            entry.append(f"    set vrip {first}")
            if rest:
                entry.append("    # review: " + review(
                    "FortiOS accepts one vrip per group; additional "
                    f"virtual_ips dropped: {', '.join(rest)}",
                    f"{where}, vrrp {group.group_id}",
                ))
        if group.vrrp_version is not None:
            entry.append(f"    set version {group.vrrp_version}")
        entry += _settings_lines(group, times)
        entry += _no_key_lines(group, f"{where}, vrrp {group.group_id}")
        entry += _tracking_lines(group, where)
        entry += ["    set status enable", "next"]
        lines += [f"    {line}" for line in entry]
    return ["config vrrp", *lines, "end"] if lines else []


def vrrp6_lines(
    iface: CanonicalInterface, times: int = 1,
) -> tuple[list[str], list[str]]:
    """What an interface's ``config ipv6`` states of its IPv6 groups: the
    setting beside the tables (``vrip6_link_local``), and the ``config
    vrrp6`` table, neither with an indentation of its own.

    ``vrip6`` is one address of a group and ``vrip6_link_local`` one of
    the interface; an address there is no place for is a comment line.
    *times* is as in :func:`vrrp_lines`.
    """
    where = f"interface {iface.name}"
    shared = ""
    lines: list[str] = []
    for group in iface.vrrp_groups:
        if group.mode != "vrrp" or not group.virtual_ipv6s:
            continue
        at = f"{where}, vrrp6 {group.group_id}"
        routed = [vip for vip in group.virtual_ipv6s if not _is_link_local_v6(vip)]
        link_local = [vip for vip in group.virtual_ipv6s if _is_link_local_v6(vip)]
        if not routed:
            lines.append("    # review: " + review(
                "FortiOS keeps a virtual link-local address for the interface "
                "(vrip6_link_local) and another address for each group "
                f"(vrip6); this group has {', '.join(link_local)} alone and is "
                "not written",
                at,
            ))
            continue
        first, *rest = routed
        entry = [f"edit {group.group_id}", f"    set vrip6 {first}"]
        if rest:
            entry.append("    # review: " + review(
                "FortiOS accepts one vrip6 per group; additional "
                f"virtual_ipv6s dropped: {', '.join(rest)}",
                at,
            ))
        shared = shared or (link_local[0] if link_local else "")
        others = [vip for vip in link_local if vip != shared]
        if others:
            entry.append("    # review: " + review(
                "FortiOS keeps one virtual link-local address for an "
                f"interface (vrip6_link_local, here {shared}); not written: "
                f"{', '.join(others)}",
                at,
            ))
        entry += _settings_lines(group, times)
        if not group.virtual_ips:
            # Said once for a group of both families, in ``config vrrp``.
            entry += _tracking_lines(group, where)
            entry += _no_key_lines(group, at)
            entry += _no_version_lines(group, at)
        entry += ["    set status enable", "next"]
        lines += [f"    {line}" for line in entry]
    return (
        [f"set vrip6_link_local {shared}"] if shared else [],
        ["config vrrp6", *lines, "end"] if lines else [],
    )
