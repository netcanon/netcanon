"""
Canonical SNMP trap-host rename orchestrator.

Tenth per-pane override category, after the NTP-, DNS-, syslog- and
RADIUS-server panes.  The surface is :attr:`CanonicalSNMP.trap_hosts`:
a list of records (:class:`~.intent.CanonicalSNMPTrapHost`), each an
address the device sends notifications to, with the community it sends
them with, or the SNMPv3 user and level it sends them as, and whether
they are traps or informs.

Rename-map shape (``dict[str, str | None]``), as on every pane, keyed
by address:

  * ``{src: tgt}`` -- every record at the address ``src`` is sent to
    ``tgt``, and keeps the rest of it: its community, its user and
    level, its kind.
  * ``{src: None}`` -- every record at ``src`` is left out.
  * ``None`` or ``{}`` -- nothing changes.

What sets this pane apart from the server panes:

  * **One address is many records.**  A device can send an address
    traps and informs, or v2c traps and v3 ones: each is a record of
    its own.  A rename moves them all, and a drop leaves them all out.
  * **Two addresses made one keep both sets of records.**  Of two
    RADIUS servers made one only the first can be written, since a
    server is one secret; a receiver is sent what each of its records
    says.  Only a record the same in every field as one already at the
    new address is made one, and a warning names the addresses.
  * **Addresses are compared in their canonical form**
    (:func:`canonical_address`): an IPv4 address with leading zeros,
    an IPv6 address written out or compressed, and a host name in
    another case are each one address, so an entry is not missed for
    the way the config spells it.  What is written is the target as
    the map gives it, and the job names each source as the config
    spells it.
  * **Only a host given by an IP address is renamed or dropped.**  A
    key has to be an IPv4 or IPv6 address in some spelling of one
    (:func:`is_trap_host_source`), and a target one as :mod:`ipaddress`
    reads it (:func:`is_trap_host_target`).  A record whose address is
    a host name passes through untouched, and is no row of the pane.
  * **Every entry applies at once, from the source.**  ``{a: b, b: a}``
    swaps two receivers, and ``{a: b, b: c}`` sends ``a``'s records to
    ``b`` and ``b``'s to ``c``: an entry is never applied to what
    another entry made.

A receiver is sent its traps with a secret -- a community, or the keys
of a v3 user -- which this module does not read: a moved record keeps
it, and a warning for each address moved names the two addresses and
nothing of what it is sent.  The job's lists are addresses and nothing
else.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from .server_names import ServerRenameResult

if TYPE_CHECKING:
    from .intent import CanonicalIntent, CanonicalSNMPTrapHost

logger = logging.getLogger(__name__)

#: The name the warnings of this pane begin with.
LABEL = "snmp_trap_host_rename"


def canonical_address(text: str) -> str:
    """The form in which two spellings of one address are one string.

    * IPv4: four decimal octets with no leading zeros
      (``010.000.000.001`` is ``10.0.0.1``).
    * IPv6: the compressed form in lower case
      (``2001:0DB8:0:0::1`` is ``2001:db8::1``).
    * anything else (a host name): in lower case.

    Args:
        text: An address or a host name as a config or a map writes it.

    Returns:
        Its canonical form; text that is no address, lower-cased.
    """
    value = text.strip()
    parts = value.split(".")
    if len(parts) == 4 and all(p.isascii() and p.isdigit() and len(p) <= 3 for p in parts):
        octets = [int(p) for p in parts]
        if all(o <= 255 for o in octets):
            return ".".join(str(o) for o in octets)
    if ":" in value:
        try:
            return ipaddress.IPv6Address(value).compressed
        except ValueError:
            pass
    return value.lower()


def trap_host_addresses(intent: object) -> list[str]:
    """The addresses of the tree's trap hosts, each once (by its
    canonical form), as the config first spells it, in the config's
    order: the rows of the pane.  Never anything else of a record -- a
    community or a user stays on the tree -- and no host given by a name
    (:func:`is_trap_host_source`)."""
    snmp = getattr(intent, "snmp", None)
    seen: set[str] = set()
    out: list[str] = []
    for host in getattr(snmp, "trap_hosts", None) or []:
        if not is_trap_host_source(host.address):
            # A host given by a name is no row: it cannot be renamed
            # or dropped, and passes through as it is.
            continue
        key = canonical_address(host.address)
        if key not in seen:
            seen.add(key)
            out.append(host.address)
    return out


def is_trap_host_target(value: object) -> bool:
    """Whether *value* may be written as a trap host's new address: an
    IPv4 or IPv6 address as :mod:`ipaddress` reads one (an IPv4 address
    with a leading zero is not one, nor ``999.1.1.1``).  Every public
    codec writes such an address as a trap receiver; not every one takes
    a host name there (a Junos trap group's ``targets``, a FortiOS
    host's ``ip``), so a host name is no target.  A KEY is the address
    the config holds, in the config's spelling: :func:`is_trap_host_source`."""
    if not isinstance(value, str):
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def is_trap_host_source(value: object) -> bool:
    """Whether *value* names a trap host by its IP address, in any
    spelling :func:`canonical_address` reads as one (leading zeros, an
    IPv6 address written out or in capitals): a key of the map, or a
    row of the pane.  A host name is not one: a record the config gives
    by a name passes through untouched."""
    if not isinstance(value, str):
        return False
    try:
        ipaddress.ip_address(canonical_address(value))
    except ValueError:
        return False
    return True


def map_problems(rename_map: dict[str, str | None]) -> tuple[int, int, int]:
    """What a request's map is refused for, by count, never by value.

    Args:
        rename_map: ``{source: target | None}`` as the request sent it.

    Returns:
        ``(to_itself, named_twice, no_address)``: the entries whose
        target is their own source in canonical form; the keys that
        name an address another key of the map already names (one
        address both renamed and dropped is such a key); and the keys
        and targets that are no IP address (:func:`is_trap_host_source`,
        :func:`is_trap_host_target`).
    """
    to_itself = sum(
        1 for src, tgt in rename_map.items()
        if isinstance(src, str) and isinstance(tgt, str)
        and canonical_address(src) == canonical_address(tgt)
    )
    keys = [canonical_address(src) for src in rename_map if isinstance(src, str)]
    no_address = sum(1 for src in rename_map if not is_trap_host_source(src)) + sum(
        1 for tgt in rename_map.values() if tgt is not None and not is_trap_host_target(tgt)
    )
    return to_itself, len(keys) - len(set(keys)), no_address


def _record(host: CanonicalSNMPTrapHost) -> tuple[str, str, str, str, str]:
    """A record by every field, its address in canonical form."""
    return (
        canonical_address(host.address), host.community, host.v3_user,
        host.security_level, host.notification,
    )


def translate_trap_hosts(
    intent: CanonicalIntent,
    rename_map: dict[str, str | None] | None,
) -> ServerRenameResult:
    """Rewrite or leave out the trap hosts *rename_map* names, in place.

    Args:
        intent: Canonical tree to mutate in place.
        rename_map: ``{source_address: target_address | None}``.
            ``None`` or ``{}`` changes nothing.

    Returns:
        :class:`~.server_names.ServerRenameResult`: ``applied`` and
        ``dropped`` keyed by each source address as the config spells
        it, and one warning for each entry that did nothing, each
        address moved (naming the two addresses and nothing it is
        sent) and each pair of addresses whose records were made one.
    """
    from .intent import CanonicalIntent

    result = ServerRenameResult()
    if not isinstance(intent, CanonicalIntent) or not rename_map:
        return result
    snmp = intent.snmp
    hosts = list(snmp.trap_hosts) if snmp is not None else []

    # The config's spelling of each address, by its canonical form.
    spelled: dict[str, str] = {}
    for host in hosts:
        spelled.setdefault(canonical_address(host.address), host.address)

    active: dict[str, str | None] = {}
    for src, tgt in rename_map.items():
        if not isinstance(src, str) or not src.strip():
            result.warnings.append(f"{LABEL}: source {src!r} is empty or not a string")
            continue
        if tgt is not None and (not isinstance(tgt, str) or not tgt.strip()):
            result.warnings.append(
                f"{LABEL}: target {tgt!r} for {src!r} is empty or not a string -- skipped"
            )
            continue
        if not is_trap_host_source(src):
            result.warnings.append(
                f"{LABEL}: {src!r} is no IP address: only a trap host given by its "
                "address is renamed or dropped -- skipped"
            )
            continue
        key = canonical_address(src)
        # The API refuses the next two; a caller of this function is
        # told rather than given a guess.
        if key in active:
            result.warnings.append(
                f"{LABEL}: {src!r} names an address an earlier entry names -- skipped"
            )
            continue
        if tgt is not None and canonical_address(tgt) == key:
            result.warnings.append(f"{LABEL}: {src!r} is renamed to itself -- skipped")
            continue
        if key not in spelled:
            result.warnings.append(
                f"{LABEL}: {src!r} is no SNMP trap host of the config -- skipped"
            )
            continue
        active[key] = tgt

    if not active or snmp is None:
        return result

    out: list[CanonicalSNMPTrapHost] = []
    # Where each record kept came from, by every field: a record the
    # same as one already kept is written once only when the two came
    # from two addresses -- a config that states a host twice keeps the
    # shape it gave it.
    origin: dict[tuple[str, str, str, str, str], str] = {}
    told: set[str] = set()
    merged: set[tuple[str, str]] = set()
    dropped: set[str] = set()
    for host in hosts:
        key = canonical_address(host.address)
        if key in active and active[key] is None:
            if key not in dropped:
                dropped.add(key)
                result.dropped.append(spelled[key])
            continue
        target = active.get(key)
        if target is not None:
            result.applied[spelled[key]] = target
            # A copy: the record the parser made is not changed under
            # anything else that holds it.
            host = host.model_copy(update={"address": target})
            if key not in told and (host.v3_user or snmp.community_of(host)):
                told.add(key)
                # The two addresses, and nothing of what the receiver
                # is sent: not a community, not a user, not a length.
                result.warnings.append(
                    f"{LABEL}: the SNMP trap host {spelled[key]!r} is now {target!r} and is "
                    f"sent what it was sent: the receiver at {target!r} has to accept the "
                    "same community or user"
                )
        record = _record(host)
        first = origin.get(record)
        if first is not None and first != key:
            pair = (first, key)
            if pair not in merged:
                merged.add(pair)
                result.warnings.append(
                    f"{LABEL}: {spelled[first]!r} and {spelled[key]!r} are now one address, "
                    f"{host.address!r}; a host they were sent the same way is written once"
                )
            continue
        origin.setdefault(record, key)
        out.append(host)
    snmp.trap_hosts = out

    logger.debug(
        "translate_trap_hosts: exit applied=%d dropped=%d warnings=%d",
        len(result.applied), len(result.dropped), len(result.warnings),
    )
    return result


def build_trap_host_rename_transform(
    rename_map: dict[str, str | None] | None,
) -> tuple[Callable[[CanonicalIntent], CanonicalIntent], ServerRenameResult]:
    """A pipeline transform that applies *rename_map*, and the result
    it fills, as :func:`~.server_names.build_server_rename_transform`.

    The result is filled afresh each time the transform runs: a request
    can translate twice (the model path does, after it moves a clash).
    """
    result = ServerRenameResult()

    def transform(intent: CanonicalIntent) -> CanonicalIntent:
        outcome = translate_trap_hosts(intent, rename_map)
        result.applied = outcome.applied
        result.dropped = outcome.dropped
        result.warnings = outcome.warnings
        return intent

    return transform, result
