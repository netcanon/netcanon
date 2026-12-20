"""
Canonical NTP-, DNS-, syslog- and RADIUS-server rename orchestrator.

Sixth to ninth per-pane override categories, after ports, VLANs,
local users, the SNMP community and SNMPv3 users.  Three of the
surfaces are plain lists of host strings on :class:`CanonicalIntent`
(``ntp_servers``, ``dns_servers``, ``syslog_servers``), in the order the config states
them, with nothing else kept per entry: a rename is a rewrite of the
string, and a drop leaves the entry out.

The fourth, ``radius_servers``, is a list of records
(:class:`~.intent.CanonicalRADIUSServer`): a host, a shared secret
and two ports.  The map is keyed by host and names hosts only, as on
the other three.  A rename rewrites the record's ``host`` and keeps
the rest of it: the shared secret goes to the new host, which has to
hold the same one, and a warning says so for each server that has a
secret, naming the two hosts and nothing of the secret.  Whether the
secret is written at all is the RADIUS policy's
(:mod:`netcanon.migration._radius_secrets`), which reads the value
and where it came from, never the host: a rename does not change it.

Rename-map shape (``dict[str, str | None]``), as on every pane:

  * ``{src: tgt}`` -- the server written ``src`` is written ``tgt``,
    in its place in the list.
  * ``{src: None}`` -- the server written ``src`` is left out.
  * a server no entry names stays as it is.
  * ``{}`` -- the category is engaged and changes nothing: there is
    no heuristic for a host, whose name is the operator's.

Every entry applies at once, so two servers can trade addresses.  An
entry whose source is no server of the config changes nothing, and a
warning says so.  Two entries onto one host, or an entry onto a host
the list keeps, make one server of two: the list holds the host once,
where it first stands, and a warning says which entries were made one
(an NTP, DNS or syslog server is an address and nothing else here, so
nothing is lost with the second but the entry itself; of two RADIUS
servers made one, the first is kept whole, its shared secret and its
ports, and the warning says that the other's are not written).

What a DNS rename does not reach: a DHCP pool's ``dns_servers`` are
what the pool tells its clients, a setting of the pool, not the
device's own resolvers.  A pool that names a server this map renames
or drops keeps it, and a warning names the pool, so that the operator
can see the two now differ.

Validation of the names themselves (length, characters, a host or an
address) is the request's: :class:`~netcanon.models.migration.MigrationPlanRequest`
refuses a map that holds anything else, so no entry here can put a
line break or a control character into the tree.  The checks below
are for a caller that builds a map in code.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from .intent import CanonicalIntent

logger = logging.getLogger(__name__)

#: The lists this module rewrites, by the category the UI and the
#: API name them with.
SERVER_FIELDS: dict[str, str] = {
    "ntp": "ntp_servers",
    "dns": "dns_servers",
    "syslog": "syslog_servers",
    "radius": "radius_servers",
}

#: The categories whose entries are records with a ``host``, not host
#: strings.
RECORD_CATEGORIES: frozenset[str] = frozenset({"radius"})


def _host(server: Any) -> str:
    """The host of one entry of a server list: the string itself, or a
    record's ``host``."""
    return server if isinstance(server, str) else server.host


def server_hosts(intent: Any, category: str) -> list[str]:
    """The hosts of the server list of *category*, in the list's order:
    the rows of the pane.  Never anything else of an entry -- a RADIUS
    record's secret stays on the tree."""
    return [_host(s) for s in getattr(intent, SERVER_FIELDS[category], None) or []]


class ServerRenameResult(BaseModel):
    """Outcome of :func:`translate_servers`, as the other panes report
    theirs: what was rewritten, what was left out, and what an entry
    did not do."""

    applied: dict[str, str] = Field(default_factory=dict)
    """``source -> target`` for each server rewritten."""

    dropped: list[str] = Field(default_factory=list)
    """Servers left out by a ``None`` entry, in the list's order."""

    warnings: list[str] = Field(default_factory=list)
    """One sentence for each entry that did nothing, each pair of
    servers made one, each DHCP pool that still names a server the
    map moved, and each RADIUS server whose shared secret goes to its
    new host.  A sentence names hosts and never a secret, nor its
    length."""


def translate_servers(
    intent: CanonicalIntent,
    category: str,
    rename_map: dict[str, str | None] | None = None,
) -> ServerRenameResult:
    """Apply *rename_map* to the server list of *category* in place.

    Args:
        intent: Canonical tree to mutate in place.
        category: a key of :data:`SERVER_FIELDS` (``"ntp"``, ``"dns"``,
            ``"syslog"`` or ``"radius"``).
        rename_map: ``{source_server: target_server | None}``.  ``None``
            or ``{}`` changes nothing.

    Returns:
        :class:`ServerRenameResult` for the job's fields and warnings.

    Raises:
        KeyError: *category* is not one of :data:`SERVER_FIELDS`.
    """
    from .intent import CanonicalIntent  # isinstance guard

    field = SERVER_FIELDS[category]
    label = f"{category}_server_rename"
    result = ServerRenameResult()
    if not isinstance(intent, CanonicalIntent) or not rename_map:
        return result

    servers: list[Any] = list(getattr(intent, field))
    records = category in RECORD_CATEGORIES
    present = {_host(s) for s in servers}
    active: dict[str, str | None] = {}
    for src, tgt in rename_map.items():
        if not isinstance(src, str) or not src.strip():
            result.warnings.append(f"{label}: source {src!r} is empty or not a string")
            continue
        if tgt is not None and (not isinstance(tgt, str) or not tgt.strip()):
            result.warnings.append(
                f"{label}: target {tgt!r} for {src!r} is empty or not a string -- skipped"
            )
            continue
        if src not in present:
            result.warnings.append(
                f"{label}: {src!r} is no {category.upper()} server of the config -- skipped"
            )
            continue
        active[src] = tgt

    if not active:
        return result

    # What each position becomes, every entry at once.  A host a rename
    # makes is kept where it first stands: the list states an order, and
    # a resolver's order is its order of preference.
    made = {tgt for src, tgt in active.items() if tgt is not None and tgt != src}
    out: list[Any] = []
    first_from: dict[str, str] = {}
    # Sets beside the lists: a config can state a server many times.
    seen_dropped: set[str] = set()
    told: set[str] = set()
    for server in servers:
        host = _host(server)
        if host in active and active[host] is None:
            if host not in seen_dropped:
                seen_dropped.add(host)
                result.dropped.append(host)
            continue
        name = active.get(host, host) or host
        moved_here = name != host
        if moved_here:
            result.applied[host] = name
        # A host the source states twice is not made one by an entry
        # that renames it: the list keeps the shape the source gave it.
        if (
            name in first_from
            and first_from[name] != host
            and (name in made or moved_here)
        ):
            kept = (
                ": the first's shared secret and ports are kept, the other's "
                "are not written"
                if records else ""
            )
            result.warnings.append(
                f"{label}: {first_from[name]!r} and {host!r} are now one server, "
                f"{name!r}{kept}"
            )
            continue
        first_from.setdefault(name, host)
        if not records:
            out.append(name)
            continue
        if moved_here:
            # A copy: the record the parser made is not changed under
            # anything else that holds it.
            server = server.model_copy(update={"host": name})
            if server.key and host not in told:
                told.add(host)
                # The two hosts, and nothing of the secret: not the
                # value, not its length, not its form.
                result.warnings.append(
                    f"{label}: the RADIUS server {host!r} is now {name!r} and keeps "
                    f"its shared secret: the server at {name!r} has to hold the same one"
                )
        out.append(server)
    setattr(intent, field, out)

    if category == "dns":
        moved = {src for src in active if active[src] != src}
        for pool in intent.dhcp_servers:
            named = [s for s in pool.dns_servers if s in moved]
            if named:
                where = pool.interface or pool.network or "(no interface)"
                result.warnings.append(
                    f"{label}: the DHCP pool on {where!r} still gives its clients "
                    f"{', '.join(repr(s) for s in named)}: a pool's servers are its own"
                )

    logger.debug(
        "translate_servers: %s applied=%d dropped=%d warnings=%d",
        category, len(result.applied), len(result.dropped), len(result.warnings),
    )
    return result


def build_server_rename_transform(
    category: str,
    rename_map: dict[str, str | None] | None,
) -> tuple[Callable[[CanonicalIntent], CanonicalIntent], ServerRenameResult]:
    """A transform that applies *rename_map* to the list of *category*,
    and the result it fills.

    The transform may run more than once for one request (the model
    path translates again after it moves a clash), so it empties the
    result each time it starts: the result says what the LAST run did,
    which is the run whose job is returned.

    Args:
        category: a key of :data:`SERVER_FIELDS`.
        rename_map: As :func:`translate_servers`.

    Returns:
        ``(transform, result)``.
    """
    result = ServerRenameResult()

    def transform(intent: CanonicalIntent) -> CanonicalIntent:
        outcome = translate_servers(intent, category, rename_map)
        result.applied = outcome.applied
        result.dropped = outcome.dropped
        result.warnings = outcome.warnings
        return intent

    return transform, result
