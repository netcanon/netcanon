"""
Parse path for Juniper Junos CLI (set-form + block-form).

Public functions: :func:`parse_intent` — raw text in,
:class:`CanonicalIntent` out — and :func:`read_intent`, which also
hands back the set-form text the tree was read from (the Tier-3
detector reads that text, and its patterns begin ``set ``).

Two-pass parse: groups bucketed first, replayed in reverse-apply-
groups order, then top-level dispatch.  Block-form (curly-brace
hierarchical) input is converted to set-form by
:func:`_blockform_convert` before the normal set-form parser
runs, so the dispatch surface is identical for both grammars.

Before the form is judged, the lines of the terminal session a
capture was copied from are dropped (:func:`drop_session_lines`).

A statement the config holds and does not run -- ``deactivate
<path>`` in set-form, ``inactive:`` in the hierarchical form -- is
left out with everything under it, and named in
``dropped_tier3_sections`` by a row that shows its path and never a
secret (``_tier3_detection.left_out_rows``).  So is a configuration
group that no ``apply-groups`` statement names: the device applies it
nowhere.

A ``delete <path>`` line takes out what the lines before it stated at
that path and under it, as the device does; a ``set`` after it states
it again (:class:`_Deletes`).  A ``wildcard`` command, which acts on
the statements a regular expression matches, is refused in words, and
so is a ``rename``, ``copy``, ``replace`` or ``insert`` line, which
changes what the lines before it stated.  An
``apply-groups`` below the top level gives its level what the group
holds under the level's path (:class:`.group_wildcards.Levels`), after
the groups of the top; it is named by its path in a row only where it
gives nothing, and the word makes no record (read as a statement,
``set interfaces apply-groups G`` was an interface called
``apply-groups``).

A statement no reader takes is named too: one row a hierarchy level,
``set`` and its path down to the first word no reader takes (``set
protocols bgp``, ``set system services ssh``), never a name or a value
(:func:`_what_no_reader_takes`, ``_tier3_detection.unread_level_rows``).
A statement of a VLAN or of a routing instance is one of these, with
``<name>`` for the name it is under (``set routing-instances <name>
protocols bgp``), and so is one of a logical system or of a tenant
(``set logical-systems <name> protocols``), whose interfaces have rows
of their own (:mod:`.systems`); and a VLAN with no number of its own is in a row by
its name (:func:`_vlans_of_no_number_row`).
A statement the Tier-3 detector's patterns take keeps the detector's
row; one under a group the config applies, which the detector does not
see, is given that row by the parser.  (A job onto Junos with no name
moved writes an applied group's body as it was, statements no reader
takes included, and still has their rows: the rows say what the source
held that no reader took, and over-report there.)  The lines in no hierarchy level
the parser knows -- a line that is no statement, a statement whose
first word is no top-level statement (:data:`_TOP_LEVELS`) -- are
counted in one row that shows none of their text, its line numbered as
the text that was given numbers it, in either form.

An interface record is made for a name a line configures: ``set
interfaces irb unit 100 ...`` configures ``irb.100`` and makes no
``irb``; a line on the device itself or on its unit 0, read by a
handler or not, makes the bare name (``_Found.stated``).  A name
the classifier reads as a port or an ``ae`` has its record whatever
the lines say (``_HAS_A_RECORD_UNSTATED``).

A unit the tree has no form for -- one that states a family other
than ``inet``, ``inet6``, ``iso`` and ``mpls`` (``ethernet-switching``
above unit 0 among them), or an ``encapsulation`` and no inet family:
a bridge, a cross-connect, a VPLS circuit, a switching unit -- is
left out, and said; an ``encapsulation`` the output keeps no form of
is said as well (:func:`_a_unit_the_tree_holds`).

A static route the tree has no form for -- one whose next hop is
looked up in another table (``next-table``), one that forwards to
no next hop (``discard``, ``reject``, ``receive``), a next hop at
a preference the tree does not hold, and a qualified next hop
with a metric of its own at the preference of another next hop
of the route -- is left out, and one row a kind counts them
(:func:`_static_routes_not_held_rows`).  So is a route with no next
hop of an address and no other of these forms: one that states none,
or a label-switched path alone (``lsp-next-hop <name>``); beside a
next hop that is read, such a path is counted by itself
(:func:`_count_routes_with_no_next_hop`).  A route's preference
is its distance: a ``qualified-next-hop`` is a next hop at a
preference of its own, and a ``preference`` of the route, or of
the block's ``defaults``, is the preference of the rest
(:func:`_resolve_static_preferences`).  A static route is read
from ``routing-options static`` and from ``routing-options rib
inet.0`` / ``rib inet6.0`` (``rib <instance>.inet.0`` /
``<instance>.inet6.0`` in a routing instance), where Juniper's
examples put an IPv6 one; a static route of any other table is
left out, and one row counts them (:func:`_apply_rib_static_route`).

Handles VXLAN switch-options globals (``set switch-options
vtep-source-interface`` / ``vxlan-port``) by stashing on intent
scratch attributes during dispatch and back-patching every
:class:`CanonicalVxlan` record uniformly in a post-pass — Junos
emits these lines in arbitrary order relative to the per-VLAN
``vxlan vni`` declarations.

Wave B + C: also handles **VRRP groups** nested under
``family inet address X vrrp-group N <sub>`` (priority / preempt /
no-preempt / advertise-interval / fast-interval of whole seconds /
track interface /
authentication-type+key / description / accept-data), and IPv6
VRRP groups under ``family inet6 address X vrrp-inet6-group N <sub>``
(:func:`_apply_vrrp6_group_sub`; what it does not read is a row), and
**anycast-gateway** (``family inet address X/M virtual-gateway-
address Y``, ``family inet6 address X/M virtual-gateway-address Y``,
per-unit ``virtual-gateway-v4-mac`` / ``virtual-gateway-v6-mac``; and
an IRB unit with a ``mac`` of its own, :func:`_gateways_by_their_mac`).
Per-unit scratch carries the new fields onto both
``iface_state[name]`` and ``irb_state[vid]`` so the IRB-to-VLAN
fold preserves them on :attr:`CanonicalVlan.ipv4_addresses`.

Stable across Junos 15-21+.

Extracted verbatim from ``codec.py`` during the parse/render split;
behaviour is identical to the prior in-class implementation.  The
codec module's ``parse()`` method is now a one-line delegator to
:func:`parse_intent`.

Internal helpers (``_split_words``, ``_tokenise_set``, ``_dispatch_set``,
``_apply_system``, ``_apply_interfaces``, ``_apply_interface_range``,
``_apply_vlans``, ``_apply_switch_options``,
``_apply_routing_instances``, ``_apply_routing_options``,
``_apply_static_route``, ``_apply_rib_static_route``,
``_apply_static_defaults``, ``_preference``,
``_resolve_static_preferences``, ``_count_routes_with_no_next_hop``,
``_static_routes_not_held_rows``, ``_routes_of_other_tables_row``,
``_apply_snmp``, ``_apply_snmp_v3``, ``_get_or_create_v3_user``,
``drop_session_lines``, ``_looks_like_blockform``,
``_blockform_tokens``, ``_blockform_spans``, ``_tokenise_blockform``,
``_tokenise_blockform_numbered``, ``_blockform_tokens_and_lines``,
``_number_the_lines``,
``_blockform_convert``, ``_blockform_to_setform``, ``_leaf_lines``,
``_Paths``, ``_what_no_reader_takes``, ``_numbers_of_lines``,
``_infer_iface_type``) and the module-level
constants (``_SESSION_LINE_RE``, ``_JUNOS_AUTH_MAP``,
``_JUNOS_PRIV_MAP``, ``_TOP_LEVELS``, ``_READ``, ``_READ_IN_PART``)
live here because they are parse-only.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from itertools import chain
from typing import Any

from ..._filters_in_use import is_a_junos_filter_in_use
from ..._tier3_detection import (
    junos_section_row,
    left_out_rows,
    row_that_holds_the_job,
    shown_words,
    unread_level_rows,
)
from ..._time_zones import junos_zone, unread_zone_row
from ..._vrrp_keys import key_of_junos
from ...canonical.group_lines import rename_units_in_groups, units_named_in
from ...canonical.intent import (
    DISCARD_HOP,
    CanonicalDHCPPool,
    CanonicalDHCPRange,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRoutingInstance,
    CanonicalSNMP,
    CanonicalSNMPTrapHost,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
    CanonicalVxlan,
)
from ...canonical.port_names import HARDWARE_PORT_KINDS, rewrite_port_names
from ...limits import LimitExceeded, charge, tick, ticked
from .._dhcp_pools import OwnAddresses
from .._helpers import (
    RESTRICTED,
    TRAP_PORT,
    VRRP_VERSION_NOT_STATED,
    Communities,
    GrowingIndex,
    Tags,
    Uniques,
    V3Groups,
    _normalise_mac_to_colon_hex,
    a_few_named,
    a_tag,
    held_by,
    ip_mtu_read,
    ipv6_mtu_read,
    mtu_read,
    next_hop_elsewhere_rows,
    server_elsewhere_rows,
    unread_tags_row,
    unstated_trunk_list,
    vlan_id_run,
    vtep_source_by_its_interface,
)
from .._input_shape import detect_input_shape
from .._lost_statements import note_losses
from .._made_addresses import MadeAddresses
from .._snmp_reach import agent_off, rows_with
from ..base import ParseError
from .bridge_domains import BridgeDomains
from .dhcp_pools import (
    Reading,
    exclusion_rows,
    more_routers,
    note_what_is_not_of_the_primary,
    own_addresses_of,
    pool_interfaces,
    pool_reading,
    pool_rows,
)
from .group_wildcards import COPIES_BELOW, DEEPEST, GroupWildcards, Levels
from .interface_ranges import RangeRows, give_switching, members_of_ranges, read_switching
from .management_instance import put_the_port_there
from .port_names import (
    TAGGING_STATEMENT_TAGS,
    classify_port_name,
    media_mtu_counts_a_header,
    media_mtu_counts_a_tag,
    takes_vlan_tagging,
)
from .server_groups import ServerGroups, link
from .snmp_notify import LABELS as _NOTIFY_LABELS
from .snmp_notify import LEVELS as _V3_ACCESS_LEVELS
from .snmp_notify import V3Notifications, statement_key
from .systems import SYSTEMS, SystemsOfTheirOwn
from .unread_below import A_KEYWORD_RE as _A_KEYWORD_RE
from .unread_below import what_is_not_read_below

logger = logging.getLogger(__name__)


def _resolve_vlan_member_to_vids(
    vname: str, vid_by_vlan_name: dict[str, int]
) -> list[int]:
    """Resolve one Junos ``vlan members`` token to VID(s).

    Junos accepts three member spellings; the parser must handle all
    three or the membership is silently dropped (port lands in VLAN 1 /
    trunk defaults to all-4094 on cross-vendor targets — #8):

      * a VLAN *name* present in ``vid_by_vlan_name`` → its VID
      * a bare numeric VID (``100``) → that VID (1-4094)
      * a numeric range (``100-110``) → every VID in the inclusive range

    Returns ``[]`` for anything that doesn't resolve (unknown name,
    out-of-range, malformed) — matching the parser's silent tolerance.
    Numeric parsing uses ``str.isdigit`` / ``str.partition`` (not a
    regex over parser-derived text) to stay clear of CodeQL's
    polynomial-redos rule.
    """
    vid = vid_by_vlan_name.get(vname)
    if vid is not None:
        return [vid]
    if vname.isdigit():
        n = int(vname)
        return [n] if 1 <= n <= 4094 else []
    lo_str, sep, hi_str = vname.partition("-")
    if sep and lo_str.isdigit() and hi_str.isdigit():
        lo, hi = int(lo_str), int(hi_str)
        if 1 <= lo <= hi <= 4094:
            charge("vlan_ids", hi - lo + 1, vname)
            return vlan_id_run(lo, hi)
    return []


#: Lines of the terminal session a capture was copied from: the
#: ``{master:0}`` line a Virtual Chassis or a second Routing Engine
#: prints above the prompt (with ``[edit]`` after it in configuration
#: mode), ``[edit ...]``, the prompt with or without the command typed
#: at it, the command echoed with no prompt, a pager's prompt, and
#: the fence of a Markdown file.  None is a statement, and one of them
#: ahead of the configuration made the whole text read as nothing.
#:
#: Applied to a whole text, so each alternative begins with a
#: character that is not white space, stands on a line of its own, and
#: has one way only to reach the end of that line.
_SESSION_LINE_RE = re.compile(
    r"^(?:"
    r"\{[a-z][a-z-]{0,23}(?::[\w-]{1,32})?\}(?:\[edit[^\]\n]{0,200}\])?[ \t\r]*"
    r"|\[edit[^\]\n]{0,200}\][ \t\r]*"
    r"|[\w.-]{1,64}@[\w.-]{1,64}[>#%](?:[ \t][^\n]{0,400}|\r)?"
    r"|show[ \t]{1,8}configuration\b[^\n{;]{0,400}"
    r"|---\(more(?: \d{1,3}%)?\)---[ \t\r]*"
    r"|```[\w-]{0,32}[ \t\r]*"
    r")$",
    re.MULTILINE,
)


def drop_session_lines(raw: str) -> str:
    """*raw* without the lines of a terminal session, and without a
    byte-order mark at its head.

    A capture pasted with the prompt it was taken at began
    ``user@host> show configuration``: a line that is no statement,
    ahead of the first block, and the hierarchical form was then not
    known for what it was.  The line is emptied, not removed, so every
    other line keeps its number.
    """
    return _SESSION_LINE_RE.sub("", raw.lstrip(chr(0xFEFF)))


def parse_intent(raw: str) -> CanonicalIntent:
    """Parse Junos ``set``-form (or block-form) text into a
    :class:`CanonicalIntent`.

    Block-form input is converted to set-form via
    :func:`_blockform_convert` before the set-form parser runs.

    Raises:
        ParseError: On empty input, XML input, JSON-shaped input that
            starts with ``{`` but isn't recognisable block-form, or a
            block-form conversion failure.
    """
    return read_intent(raw)[0]


def read_intent(raw: str) -> tuple[CanonicalIntent, str]:  # noqa: C901
    """Parse Junos text, and say what was read.

    Args:
        raw: Set-form or hierarchical text, with or without the lines
            of the session it was copied from.

    Returns:
        The tree, and the set-form text it was read from: *raw* as it
        came for set-form input, the conversion for hierarchical
        input, in both cases without the ``set`` lines that were left
        out as deactivated.  A reader of set-form lines that is not
        this parser (the Tier-3 detector) is handed this text, so that
        it sees one form and only what was in force.

    Raises:
        ParseError: On empty input, XML input, JSON-shaped input that
            starts with ``{`` but isn't recognisable block-form, or a
            block-form conversion failure.
    """
    raw = drop_session_lines(raw)
    if not raw.strip():
        raise ParseError(
            "juniper_junos: empty input", snippet="",
        )
    stripped = raw.lstrip()
    # What the hierarchical form marked as not in force: the path as
    # the set-form lines below spell it, to the kind of row it gets
    # and the words that row shows.
    left_out: dict[tuple[str, ...], tuple[str, tuple[str, ...]]] = {}
    # For hierarchical input, the number of the line of *raw* each line
    # of the set form comes from; None for set-form input, whose lines
    # are its own.
    line_numbers: list[int] | None = None
    # For hierarchical input, the lines of the set form (from 0) that
    # stand for a block ``display max-depth`` does not show
    # (``name { ... }``); none in a set-form text, which shows every
    # statement.
    elided_at: frozenset[int] = frozenset()
    # Detect block-form input: first non-comment meaningful
    # content contains a curly-brace at a sensible location.
    # We convert block-form → set-form here and feed the
    # resulting text through the normal set-form parser below.
    # Judged before the XML test: a group's wildcard is written
    # ``<ge-0/0/*> {``, and an angle bracket in the first lines of a
    # hierarchical config was taken for a document's root element.
    if _looks_like_blockform(raw):
        converted: list[int] = []
        elided: list[int] = []
        try:
            set_lines, left_out = _blockform_convert(
                raw, numbers=converted, elided=elided,
            )
        except (ParseError, LimitExceeded):
            # A refusal is not a conversion that failed: the handler
            # below would tell the operator to run `display set` on a
            # config that was read and is too large.
            raise
        except Exception as e:
            raise ParseError(
                "juniper_junos: block-form input conversion "
                "failed.  Consider running `show configuration "
                "| display set` on your Junos device to get "
                "set-form output directly.",
                snippet=stripped[:120],
            ) from e
        raw = "\n".join(set_lines) + ("\n" if set_lines else "")
        line_numbers = _numbers_of_lines(set_lines, converted)
        elided_at = frozenset(elided)
    elif detect_input_shape(raw) == "xml":
        # Shape sanity — Round-4.2 shared helper tolerates leading
        # shell-echo / banner framing.
        raise ParseError(
            "juniper_junos: input looks like XML, not Junos "
            "set-form.  If you have NETCONF get-config XML, use "
            "a different codec.",
            snippet=stripped[:120],
        )
    elif stripped.startswith("{"):
        # Starts with `{` but doesn't pattern-match block-form
        # (bare `{`, or JSON-shaped ``"key": ...``) — reject
        # explicitly rather than silently producing an empty
        # tree via set-form fallthrough.
        raise ParseError(
            "juniper_junos: input starts with `{` but isn't "
            "recognisable Junos block-form.  If this is JSON, "
            "use a different codec; if it's Junos, run `show "
            "configuration | display set` on your device to "
            "get set-form output directly.",
            snippet=stripped[:120],
        )

    intent = CanonicalIntent(
        source_vendor="juniper_junos",
        source_format="cli-junos-set",
    )
    # Extract from the ORIGINAL input (``stripped``), not the possibly
    # block→set-converted ``raw`` — the regex handles either form.
    intent.source_version = _extract_version(stripped)

    # Interface accumulator — Junos set-form spreads interface
    # config across many lines; we collect per-iface state
    # before materialising CanonicalInterface objects.
    iface_state: dict[str, dict[str, Any]] = {}
    # Phase 4 rank-4: LAG accumulator (ae<N> aggregated-ether-
    # options).  Keyed by ae-name; each entry holds members + LACP mode.
    lag_state: dict[str, dict[str, Any]] = {}
    # Phase 4 rank-4: IRB SVI accumulator.  Keyed by vid (the irb
    # unit number); each entry holds the per-vid IPv4 list.
    irb_state: dict[int, dict[str, Any]] = {}
    # VLAN indices threaded through the dispatcher so ``set vlans`` lookups
    # are O(1) instead of rescanning the growing intent.vlans per line — the
    # O(n**2) the review flagged on vlan-heavy configs (2026-07-06 MEDIUM #32).
    # ``vlan_by_name`` is keep-first (setdefault) to preserve the old
    # ``next(... if v.name == name)`` first-match semantics on duplicate names.
    vlan_by_id: dict[int, CanonicalVlan] = {}
    vlan_by_name: dict[str, CanonicalVlan] = {}
    # Cluster E.1-B: DHCP-server accumulator.  Junos has two grammars:
    #
    #  * Modern form -- ``set access address-assignment pool <P>
    #    family inet ...`` plus ``set system services dhcp-local-
    #    server group <G> interface <iface>``.  Pools and groups are
    #    structurally independent on Junos; we link them by name on
    #    canonicalisation (the renderer emits matching ``pool <X>`` /
    #    ``group <X>`` names so a same-vendor round-trip recovers the
    #    interface field).  When the operator authored mismatched
    #    names, the ``interface`` field stays empty (the pool is
    #    still preserved with its other fields).
    #
    #  * Legacy form -- ``set system services dhcp pool <network>
    #    ...`` (deprecated on M / MX / SRX from 2010-ish; still works
    #    on EX 4.x trains).  Parser accepts it for fixture
    #    compatibility -- render always emits the modern form.
    #
    # Each entry shape:
    #   {"network": "...", "start_ip": "...", "end_ip": "...",
    #    "gateway": "...", "dns_servers": [...], "lease_time": int|None,
    #    "domain_name": "..."}
    dhcp_pool_state: dict[str, dict[str, Any]] = {}
    # The interfaces the DHCP local server listens on (modern form:
    # ``set system services dhcp-local-server group <G> interface
    # <iface>``).
    server_groups = ServerGroups()
    # Structural-collapse accumulator: Junos's ``set interfaces
    # interface-range <name>`` grammar declares shared config
    # across multiple physical interfaces.  We collect members
    # + shared attrs per range, then apply to each member at
    # materialisation time so the canonical tree looks the
    # same whether the operator wrote interface-range blocks
    # or flat per-interface lines.
    range_state: dict[str, dict[str, Any]] = {}
    # GAP 8: two-pass parse for richer apply-groups inheritance.
    # Junos's ``set groups <g> ...`` + ``set apply-groups <g>``
    # grammar composes inherited config from named groups into
    # the candidate config.  We:
    #
    #   1.  Bucket every set-line into ``top_level_lines`` or
    #       ``group_lines[gname]`` based on whether it starts
    #       with ``groups <gname>`` or not.  ``apply-groups
    #       <gname>`` entries accumulate in ``applied_groups``.
    #   2.  Dispatch group content first (in apply-groups order),
    #       then dispatch top-level content.  This gives direct-
    #       intent-wins semantics naturally: the _apply_*
    #       functions overwrite scalars, so the top-level pass
    #       overwrites whatever a group set.  List-shaped fields
    #       (static_routes, local_users, interfaces) accumulate
    #       from both — matching Junos's own composition.
    top_level_lines: list[list[str]] = []
    group_lines: dict[str, list[list[str]]] = {}
    applied_groups: list[str] = []
    # Beside the list, which keeps the order: asked of the list, "is
    # this group already applied" was a scan per ``apply-groups`` line.
    applied: set[str] = set()
    found = _Found(intent)

    # Statements the config holds and does not run: ``deactivate
    # <path>`` (``inactive:`` in the hierarchical form).  The device
    # ignores the statement and everything under it, so reading its
    # ``set`` lines put on the target what the source did not have
    # in force.  They are left out, and named among the sections of
    # the source that were not translated.
    lines = raw.splitlines()

    def at(number: int) -> int:
        """The number in the text that was given of the line *number*
        (from 0) of the set form."""
        return number + 1 if line_numbers is None else line_numbers[number]

    # What no reader takes: the row of each statement, to the number
    # of the first line it is on; and the lines in no hierarchy level,
    # as their count and the number of the first.  A group's are kept
    # by its name, and count only if the group is applied, which is
    # not known until the last line.
    unread_at: dict[str, int] = {}
    no_level = [0, 0]
    unread_in_groups: dict[str, tuple[dict[str, int], list[int]]] = {}
    # Of those labels, the ones of statements under a path a reader
    # takes.  They come after the others, so that where there are more
    # than are listed it is not a whole level that goes unnamed.
    under_read_paths: set[str] = set()

    def no_reader_takes(
        tokens: list[str], line: str | None, number: int,
        rows: dict[str, int], counted: list[int],
    ) -> None:
        """Note the statement *tokens*, on the line *number* of the set
        form, in *rows* or *counted* when no reader takes it.  *line*
        is that line as the detector reads it, None for a group's
        statement, which the detector does not see: a statement the
        detector takes has the detector's row."""
        path = _what_no_reader_takes(tokens)
        shown = at(number)
        if path is None and number in elided_at:
            # A block ``display max-depth`` does not show, at a level
            # a reader takes in whole or in part: what is in it is not
            # in the text, and no reader takes it.  Two such blocks
            # that end at one label are one row, as every row is.
            label = "set " + " ".join(_elided_path(tokens))
            if shown < rows.get(label, shown + 1):
                rows[label] = shown
            return
        if path is None:
            if _applied_below(tokens) is not None:
                # An ``apply-groups`` (or ``-except``) under a level a
                # reader takes: named by its path, the group left out.
                label = "set " + " ".join(tokens[:-1])
                if shown < rows.get(label, shown + 1):
                    rows[label] = shown
                return
            path = what_is_not_read_below(tokens)
            if path is None:
                return
            under_read_paths.add("set " + " ".join(path))
        if not path:
            _count_line(counted, shown)
            return
        if line is not None and junos_section_row(line):
            return
        if is_a_junos_filter_in_use(tokens):
            return  # the detector's row says the filter and where
        label = junos_section_row("set " + " ".join(tokens)) or "set " + " ".join(path)
        if label in _NOTIFY_LABELS:
            # A statement that may make an SNMPv3 trap host: whether
            # it is read is known after the last line, so its row is
            # kept by the statement, a line break apart (no row holds
            # one), and folded into its row then
            # (:mod:`.snmp_notify`).
            key = statement_key(tokens)
            if key is not None:
                label = f"{label}\n{key}"
        if shown < rows.get(label, shown + 1):
            rows[label] = shown

    # Each deactivated path, to the number of the line that last
    # deactivated it; and what the ``delete`` lines delete.
    inactive_paths: dict[tuple[str, ...], int] = {}
    deletes = _Deletes()
    for number, raw_line in enumerate(ticked(lines)):
        line = raw_line.strip()
        if line_numbers is None and _opens_a_quote(line):
            # Set form only: the lines of a hierarchical text are
            # the converter's (:func:`_blockform_convert`).
            raise ParseError(
                OPEN_QUOTE_MESSAGE.format(line=at(number)),
                path=f"line {at(number)}", snippet="",
            )
        if line.startswith("deactivate "):
            inactive_paths[tuple(_tokenise_set(line[11:]))] = number
        elif line.startswith("activate "):
            inactive_paths.pop(tuple(_tokenise_set(line[9:])), None)
        elif line == "delete" or line.startswith("delete "):
            for path in _deleted_paths(line[7:]):
                deletes.add(path, number)
        elif line == "wildcard" or line.startswith("wildcard "):
            raise ParseError(
                WILDCARD_MESSAGE.format(line=at(number)),
                path=f"line {at(number)}", snippet="",
            )
        elif line and line.split(maxsplit=1)[0] in _CHANGES_WHAT_WAS_STATED:
            raise ParseError(
                CHANGES_MESSAGE.format(line=at(number), command=line.split(maxsplit=1)[0]),
                path=f"line {at(number)}", snippet="",
            )
        elif line and not line.startswith(_A_STATEMENT_OR_A_COMMENT):
            # A line that is no statement: in no hierarchy level.
            _count_line(no_level, at(number))
    if deletes:
        # A statement deleted after it was deactivated is gone, and its
        # mark with it: stated again by a later line, it is in force.
        inactive_paths = {
            path: number for path, number in ticked(inactive_paths.items())
            if deletes.after(path) < number
        }
    # Each line is walked along the paths once (``_Paths``).  Asked
    # once for each LENGTH of path instead, a line of many words
    # under paths of many lengths cost the square of its words.
    inactive = _Paths(inactive_paths)
    # Each path that took something out, to the number of the first
    # line it took: the rows are in the order of the text.
    inactive_met: dict[tuple[str, ...], int] = {}
    # A group's line under a path deactivated at the top level: the
    # line, the group, the path.  It is a row only if the group is
    # applied, which is not known until the last line.
    met_in_groups: list[tuple[int, str, tuple[str, ...]]] = []
    # Groups that lost a line, and the lines that were left out.
    cut_groups: set[str] = set()
    cut_lines: set[int] = set()

    def held_back(*words: str) -> bool:
        """Whether a statement at *words* is under a deactivated
        path.  Asked for what a line does NOT say in so many words:
        what an interface-range gives each of its members."""
        under = inactive.over(words) if inactive else None
        if under is None:
            return False
        inactive_met.setdefault(under, len(lines))
        return True

    # The groups an ``apply-groups`` below the top names; each such
    # statement of the top's own, as ``(level, group, line)``, given
    # its level once every line is read; the paths an
    # ``apply-groups-except`` keeps each group from; and the line each
    # group's first statement is on.
    named_below: set[str] = set()
    applied_at: list[tuple[tuple[str, ...], str, int]] = []
    # The groups an ``apply-groups`` that is deactivated names: such a
    # group is out of force by that statement, whose row says so, and is
    # not a group no statement names.
    named_inactive: set[str] = set()
    excepted: dict[str, list[tuple[str, ...]]] = {}
    group_at: dict[str, int] = {}
    # The number of the line of each of a group's statements, beside
    # ``group_lines``: a row for a group's wildcard names its line.
    group_numbers: dict[str, list[int]] = {}
    for number, tokens in _set_statements(lines):
        head = tokens[0]
        in_group = head == "groups" and len(tokens) >= 3
        if deletes and deletes.after(tokens) > number:
            # Deleted by a later line: the device does not have it.
            cut_lines.add(number)
            if in_group:
                cut_groups.add(tokens[1])
            continue
        if inactive:
            under = inactive.over(tokens)
            if under is not None:
                inactive_met.setdefault(under, number)
                cut_lines.add(number)
                if in_group:
                    cut_groups.add(tokens[1])
                named_inactive.update(_groups_named(tokens[2:] if in_group else tokens))
                client = _client_of_an_option(tokens, len(under))
                if client is None:
                    continue
                # The option is not in force; the client that states it is.
                tokens = client
            # What a group gives to a path that is deactivated at the
            # top level is not in force either: read, it put an
            # address on a port under a row that said the port was
            # not translated.  (No Juniper page says what a device
            # does here in as many words; batfish reads it this way,
            # pruning deactivated paths again after inheritance.)
            under = inactive.over(tokens[2:]) if in_group else None
            if under is not None:
                met_in_groups.append((number, tokens[1], under))
                cut_lines.add(number)
                cut_groups.add(tokens[1])
                named_inactive.update(_groups_named(tokens[2:]))
                continue
        below = _applied_below(tokens[2:] if in_group else tokens)
        if below is not None:
            # ``apply-groups`` or ``apply-groups-except`` below the top
            # (``display set`` writes a list out a group a line, as
            # :func:`_set_statements` does).
            word, gname = below
            if word == "apply-groups":
                named_below.add(gname)
                if not in_group:
                    # Given its level once every line is read (pass
                    # 2a'); a row there if its group holds nothing.
                    applied_at.append((tuple(tokens[:-2]), gname, number))
                    top_level_lines.append(tokens)
                    continue
            elif not in_group:
                excepted.setdefault(gname, []).append(tuple(tokens[:-2]))
        if in_group:
            # ``set groups <gname> <path...>`` — bucket the path
            # tokens (after the group name) for later replay.
            gname = tokens[1]
            group_at.setdefault(gname, number)
            group_lines.setdefault(gname, []).append(tokens[2:])
            group_numbers.setdefault(gname, []).append(number)
            rows, counted = unread_in_groups.setdefault(gname, ({}, [0, 0]))
            no_reader_takes(tokens[2:], None, number, rows, counted)
            continue
        if head == "apply-groups" and len(tokens) >= 2:
            # ``set apply-groups <gname>`` (a bracketed list is one
            # statement a group by now; an empty one is skipped).
            for gname in tokens[1:]:
                if gname in ("[", "]"):
                    continue
                if gname not in applied:
                    applied.add(gname)
                    applied_groups.append(gname)
            continue
        no_reader_takes(tokens, lines[number], number, unread_at, no_level)
        top_level_lines.append(tokens)

    # A group whose every line was left out has nothing to give.
    # Kept in the list, ``set apply-groups G`` was written to a Junos
    # target that was given no group ``G``.
    applied_groups = [
        gname for gname in ticked(applied_groups)
        if gname in group_lines or gname not in cut_groups
    ]
    # What an applied group gives that no reader takes is in force as
    # if it were written at the top; a group that is not applied gives
    # nothing.
    for gname in ticked(applied_groups):
        rows, counted = unread_in_groups.get(gname, ({}, [0, 0]))
        for label, shown in ticked(rows.items()):
            if shown < unread_at.get(label, shown + 1):
                unread_at[label] = shown
        if counted[0]:
            _count_line(no_level, counted[1], counted[0])
    # A group no ``apply-groups`` names is applied nowhere: left out,
    # and said.  One that a deactivated ``apply-groups`` names is out of
    # force by that statement, which has its row.  The groups of a
    # chassis cluster's nodes, applied through ``${node}`` on one node
    # each, are in force and are not read: they are named as a level no
    # reader takes.
    unapplied: list[str] = []
    for gname in ticked(group_lines):
        if gname in applied or gname in named_below or gname in named_inactive:
            continue
        if gname in _NODE_GROUPS and _BY_NODE in applied:
            label = f"set groups {gname}"
            unread_at[label] = min(at(group_at[gname]), unread_at.get(label, at(group_at[gname])))
            continue
        unapplied.append(gname)

    # Pass 2a: apply group content in REVERSE apply-groups order
    # so that the first-declared group's scalars win (matches
    # Junos's first-match composition semantics).  Example: for
    # ``set apply-groups A`` + ``set apply-groups B``, we apply
    # B first then A, so if both declare ``system host-name``
    # the value from A overwrites B — the first-declared wins.
    # List-shaped fields (static_routes, users) accumulate from
    # all groups regardless of order.  Any group that wasn't
    # apply-grouped silently drops.
    #
    # A group's wildcard (``interfaces <ge-*> mtu 9000``) is given to
    # the names the top level states that it matches, never read as a
    # name: ``<*>`` was an interface of that name on every target
    # (:mod:`.group_wildcards`).
    # Each group once: a group applied at many levels is one group.
    wildcards = GroupWildcards(
        top_level_lines, group_lines,
        dict.fromkeys([*applied_groups, *(gname for _, gname, _ in applied_at)]),
    )

    def row(label: str, number: int) -> None:
        shown = at(number)
        if shown < unread_at.get(label, shown + 1):
            unread_at[label] = shown

    def give(gname: str, statements: list[list[str]]) -> None:
        # ``apply-groups-except <gname>`` at a path keeps that level,
        # and every level under it, from inheriting the group.
        kept_from = _Paths(excepted.get(gname, ()))
        found.round += 1
        found.in_a_group = True
        for tokens in ticked(statements):
            if kept_from and kept_from.over(tokens) is not None:
                continue
            if inactive and inactive.over(tokens) is not None:
                # Given by a wildcard to a path the top level
                # deactivates: not in force there.
                continue
            _dispatch_set(
                tokens, intent, iface_state, range_state,
                lag_state, irb_state, dhcp_pool_state, server_groups,
                vlan_by_id, vlan_by_name, found,
            )

    for gname in ticked(reversed(applied_groups)):
        statements = group_lines.get(gname, [])
        if wildcards:
            statements, not_given = wildcards.given(gname, statements)
            for label, index in ticked(not_given):
                row(label, group_numbers[gname][index])
        give(gname, statements)

    # Pass 2a': a group an ``apply-groups`` below the top names gives
    # that level what it holds under the level's path (a pattern there
    # matching the level's own word), after the groups of the top and
    # an outer level's ahead of an inner one's -- "Groups listed in
    # nested apply-groups statements take priority over groups in
    # outer statements" (Juniper) -- and in one list the first
    # group's last.  Statements the level states itself are read
    # after all of them (pass 2b), and win.  What no reader takes of
    # what a group gives is a row of its own; an ``apply-groups``
    # naming a group that holds nothing, or a level
    # :data:`.group_wildcards.DEEPEST` words down or more, is a row
    # and gives nothing.
    named_at: dict[tuple[str, ...], dict[str, int]] = {}
    for path, gname, number in ticked(applied_at):
        named_at.setdefault(path, {}).setdefault(gname, number)
    levels: dict[str, Levels] = {}
    for path in ticked(sorted(named_at, key=len)):
        for gname, number in ticked(reversed(named_at[path].items())):
            group = group_lines.get(gname)
            if not group or len(path) >= DEEPEST:
                row("set " + " ".join(path) + " apply-groups", number)
                continue
            if gname not in levels:
                levels[gname] = Levels(group)
            chosen, not_read = levels[gname].under(path, wildcards.pattern)
            for index in ticked(not_read):
                row(f"set groups {gname} " + " ".join(group[index][:len(path)]), group_numbers[gname][index])
            label = "set " + " ".join(path) + " apply-groups " + gname
            charge("copies", len(chosen), label, COPIES_BELOW)
            k = len(path)
            # The order of each statement's items at the levels down to
            # *path*: the first item there wins, as at the top.
            firsts: list[dict[str, int]] = [{} for _ in path]
            statements: list[list[str]] = []
            outer: list[tuple[int, ...]] = []
            for index in ticked(chosen):
                tokens = group[index]
                statements.append([*path, *tokens[k:]])
                outer.append(tuple(
                    firsts[j].setdefault(word, len(firsts[j]))
                    for j, word in enumerate(tokens[:k])
                ))
                no_reader_takes(statements[-1], None, group_numbers[gname][index], unread_at, no_level)
            if wildcards:
                given, not_given = wildcards.given(gname, statements, outer)
                for label, index in ticked(not_given):
                    row(label, group_numbers[gname][chosen[index]])
            else:
                given = statements
            give(gname, given)
    # Pass 2b: apply top-level content.  Scalars set by group
    # content get overwritten; list-shaped fields accumulate
    # (duplicate-add protection lives in each _apply_* function).
    found.round += 1
    found.in_a_group = False
    for tokens in ticked(top_level_lines):
        _dispatch_set(
            tokens, intent, iface_state, range_state,
            lag_state, irb_state, dhcp_pool_state, server_groups,
            vlan_by_id, vlan_by_name, found,
        )
    # A route's preference is stated on lines of their own, in any
    # order, a group's among them: it is resolved once every line
    # has been read.
    _resolve_static_preferences(intent, found)
    _count_routes_with_no_next_hop(intent, found)

    # GAP 9b: preserve both the apply-groups STATEMENT and the
    # GROUP CONTENT so render can re-emit `set groups <G> ...`
    # + `set apply-groups <G>` blocks — the operator-facing
    # round-trip shape matches what they pasted in.  The
    # content also flows into the canonical tree via GAP 8's
    # two-pass, so consumers that read the tree directly still
    # see the flattened data.  Render-time de-dup relies on
    # each list-shaped field's _apply_* function having
    # idempotent semantics.
    # Only persist groups that were actually applied — orphan
    # groups in the source get dropped (they'd never compose
    # into the candidate config on a real Junos either).
    intent.group_content = {
        gname: [list(t) for t in group_lines[gname]]
        for gname in ticked(applied_groups)
        if gname in group_lines
    }
    # And only the groups whose body is kept: ``apply-groups "${node}"``
    # names a group of each node's own (whose bodies are rows, above),
    # and one naming a group the config does not define gives nothing.
    # Listed, each was written onto a Junos target that was given no
    # group of that name.
    intent.apply_groups = [
        gname for gname in ticked(applied_groups) if gname in intent.group_content
    ]

    # The devices a line of their own disables, read before the unit-0
    # passes take those lines apart (``_OWN``); a range that disables
    # its members adds them below (:func:`_down_with_its_device`).
    disabled_devices = {
        name for name, state in ticked(list(iface_state.items()))
        if state.get(_OWN, {}).get("enabled") is False
    }

    # The devices whose own unit 0 is no switchport, which an
    # interface-range does not make one: asked before the units go.
    routed_units_0 = {
        name for name, state in ticked(iface_state.items())
        if state.get(_UNIT_0, {}).get(_FAMILIES, set()) - {"ethernet-switching"}
        or "tag_statements" in state.get(_UNIT_0, {})
    }

    # A unit 0 the tree has no form for, left out; a unit 0 that
    # carries a tag, made a record of its own.
    units_not_held = _units_0_the_tree_does_not_hold(iface_state)
    tagged_units_0 = _tagged_units_0(iface_state, found.stated)

    # Structural collapse: before materialising, fold each
    # interface-range's shared attrs onto every member that was
    # declared via `... interface-range X member <iface>`.  Each
    # member still gets its per-interface state from iface_state
    # (if any); range attrs act as defaults that per-interface
    # lines can overwrite.  Record per-member the range name so
    # render can re-emit the collapsed block.
    #
    # The range defined first wins over a later one: the top level's
    # own, then those of the groups in the order they are applied.
    # Every line of a later round has moved its range to the end.
    range_membership: dict[str, str] = {}
    range_rows = RangeRows()
    # A port only a routing instance names is given a record as well.
    in_an_instance = (
        name for ri in intent.routing_instances for name in getattr(ri, "_pending_interfaces", None) or ()
    )
    members_by_range = members_of_ranges(range_state, chain(iface_state, in_an_instance), range_rows)
    for rname, rstate in sorted(
        range_state.items(), key=lambda item: item[1]["round"], reverse=True,
    ):
        attrs = rstate.get("attrs", {})
        members = members_by_range[rname]
        # Every address and VLAN of the range is copied onto every
        # member: the product of two honest counts, counted before any
        # is copied.
        copied = sum(len(attrs.get(key, ())) for key in ("ipv4", "ipv6", "l2_vlan_member_names"))
        if copied:
            charge(
                "copies", copied * len(members),
                f"interface-range {rname}",
            )
        for member in ticked(members):
            # What the range gives a member goes where the member's
            # own statements go: under a path that is deactivated it
            # is not in force.  (No Juniper page says so in as many
            # words; batfish reads it this way, pruning deactivated
            # paths again after inheritance.)
            if held_back("interfaces", member):
                continue
            own = ("interfaces", member)
            member_state = iface_state.setdefault(member, {})
            # A ``member`` line puts the device under the range's
            # statements: it is configured, whatever the range holds.
            found.stated.add(member)
            range_membership[member] = rname
            # Shared scalars default when member-state doesn't
            # override.  member_state wins on conflict.
            if (
                "description" in attrs
                and not member_state.get("description")
                and not held_back(*own, "description")
            ):
                member_state["description"] = attrs["description"]
            if (
                "mtu" in attrs
                and "mtu" not in member_state
                and not held_back(*own, "mtu")
            ):
                member_state["mtu"] = attrs["mtu"]
            if (
                attrs.get("enabled") is False
                and "enabled" not in member_state
                and not held_back(*own, "disable")
            ):
                member_state["enabled"] = False
                disabled_devices.add(member)
            bundle = attrs.get("bundle")
            if (
                bundle is not None
                and "lag_member_of" not in member_state
                and not held_back(*own, bundle[0], "802.3ad", bundle[1])
            ):
                # A port of the range joins the range's bundle, as a
                # port's own ``802.3ad`` line makes it join; its own
                # line wins.
                member_state["lag_member_of"] = bundle[1]
                entry = lag_state.setdefault(
                    bundle[1], {"members": [], "mode": "static"},
                )
                found.once.add(entry["members"], member)
            give_switching(
                member, member_state, attrs, routes=member in routed_units_0,
                held_back=held_back, said=range_rows,
            )
            for key, family in (("dhcp_client", "inet"), ("dhcp_client_v6", "inet6")):
                # A member that turns its client off does so in either
                # spelling, whichever the range is written in.
                if (
                    attrs.get(key)
                    and not member_state.get(key)
                    and not any(
                        held_back(*own, "unit", "0", "family", *client)
                        for client in _DHCP_CLIENT if client[0] == family
                    )
                ):
                    member_state[key] = attrs[key]
            for addr in attrs.get("ipv4", []):
                if "/" in addr and not held_back(
                    *own, "unit", "0", "family", "inet", "address", addr,
                ):
                    ip_str, prefix_str = addr.split("/", 1)
                    try:
                        prefix = int(prefix_str)
                        existing = member_state.setdefault("ipv4", [])
                        pair = (ip_str, prefix)
                        found.once.add(existing, pair)
                    except ValueError:
                        pass
            # GAP-EVPN-3: same shape for v6 addresses on
            # interface-range members.
            for addr in attrs.get("ipv6", []):
                if "/" in addr and not held_back(
                    *own, "unit", "0", "family", "inet6", "address", addr,
                ):
                    ip_str, prefix_str = addr.split("/", 1)
                    try:
                        prefix = int(prefix_str)
                        existing = member_state.setdefault("ipv6", [])
                        pair = (ip_str, prefix)
                        found.once.add(existing, pair)
                        if addr in attrs.get(_MADE, ()):
                            member_state.setdefault(_MADE, {})[pair] = None
                            member_state.setdefault(_FAMILIES, set()).add("inet6")
                    except ValueError:
                        pass

    # Materialise CanonicalInterface records from the accumulator.
    # GAP 4: sub-interfaces (unit 1+) are materialised as distinct
    # CanonicalInterface entries with compound name ``<parent>.<N>``
    # — matches Cisco's per-port dot1Q convention
    # (``GigabitEthernet0/1.100`` is its own CanonicalInterface).
    #
    # Sort key: operator-natural order (``1/1, 1/2, ..., 1/9, 1/10,
    # 1/11, ..., 1/24``) rather than lexicographic (``1/1, 1/10,
    # 1/11, ..., 1/2, 1/20, ...``).  The interface order propagates
    # downstream into ``CanonicalVlan.tagged_ports`` /
    # ``untagged_ports`` via :func:`project_switchport_to_vlan`,
    # which iterates ``intent.interfaces`` in declaration order.
    # Without natural-sort here, Aruba/OPNsense round-trips show
    # mis-ordered VLAN port lists (the comparator flagged this as
    # CODEC_BUG on every Aruba->Junos cell with multi-digit port
    # ranges, e.g. ``1/1..1/24``).  Reuses the shared
    # ``_natural_port_sort_key`` from canonical/transforms.
    from ...canonical.transforms import _natural_port_sort_key
    # Wave 7c-E: suppress phantom CanonicalInterface materialisation for
    # ``ae<N>`` names that exist in iface_state ONLY because of the
    # ``set interfaces ae<N> aggregated-ether-options lacp <mode>`` LAG
    # stanza — that line creates an empty iface_state entry as a side
    # effect of ``_apply_interfaces``'s unconditional
    # ``setdefault(name, {})``.  Without this guard, every rendered
    # LAG produces a phantom interface in the round-trip, shifting
    # the alphabetically-sorted iface list and surfacing as CODEC_BUG
    # drift on iface fields (description / enabled / ipv4) in cross-
    # vendor cells like fortigate_cli -> juniper_junos.  When the
    # operator IS configuring per-iface attrs under ae<N>, the
    # iface_state entry is non-empty and we materialise normally.
    # A unit whose tag statements are not read whole is left out, and
    # said (:func:`_tags_of_unit`); a routing instance that names it
    # makes no record of it either.
    unread_tags: list[str] = []
    # A unit 0 left out for switching under a tag, or as a unit the
    # tree has no form for, is a unit that names nothing in the tree
    # as well: no instance binds its port instead.
    left_out_units: set[str] = {
        *(f"{name}.0" for name in tagged_units_0), *units_not_held,
    }
    # Each ``encapsulation`` not translated: the devices' own, then
    # each routed unit's, as the records are made.
    encapsulated: list[str] = list(found.encapsulated)
    # How many 802.1Q tags each device's frames carry, which its media
    # MTU counts as well as the Ethernet header.
    device_tags = _tags_of_devices(iface_state, found.tagging)
    for name in sorted(iface_state.keys(), key=_natural_port_sort_key):
        state = iface_state[name]
        if name in lag_state and not state:
            # Phantom LAG-name iface — only the aggregated-ether-options
            # line touched this name.  The CanonicalLAG record carries
            # the LAG identity; the iface list shouldn't double-count.
            continue
        if (
            not state
            and name not in found.stated
            and classify_port_name(name).kind not in _HAS_A_RECORD_UNSTATED
        ):
            # ``_apply_interfaces`` makes a bucket for the first word
            # of every line, so ``set interfaces irb unit 100 ...``
            # leaves one for ``irb`` beside the one for ``irb.100``,
            # and ``st0 unit 1`` or ``lo0 unit 1`` does the same.  No
            # line configures that device: every line that names it
            # is under a unit above 0, and configures the unit.  Made
            # anyway, the record was an empty interface no target has
            # a name for, written into the output under its Junos
            # name -- and into this codec's own output as a ``set
            # interfaces irb`` line the source never had.
            #
            # What decides is what the lines SAY, not what a handler
            # here read of them: a line on the device itself (``irb
            # mtu 9100``, ``irb gratuitous-arp-reply``, a bare ``set
            # interfaces st0``) or on its unit 0, which is the bare
            # name (``st0 unit 0 family inet``, the usual unnumbered
            # tunnel a route to ``st0.0`` goes out of), puts the name
            # in ``found.stated`` and the record is made, empty or
            # not.  And a name the classifier reads as a port or an
            # ``ae`` is hardware or a bundle its units ride on: it
            # is there whatever the config says of it, so
            # ``ge-0/0/3`` with only tagged units keeps its record.
            # (A port the classifier does not read yet --
            # ``xe-0/0/6:2``, ``so-0/0/0``, ``reth0`` -- is a name
            # like any other here.)
            continue
        if "." in name and not _a_unit_the_tree_holds(state, unit_0=False):
            # A unit above 0 (or a tagged unit 0, a record of its own)
            # of a kind the tree has no form for, before its tags are
            # read: one row says what it is.
            units_not_held.append(name)
            left_out_units.add(name)
            continue
        if _ENCAPSULATION in state:
            encapsulated.append(name if "." in name else f"{name}.0")
        tags: Tags | None = None
        if state.get("tag_statements"):
            read = _tags_of_unit(state["tag_statements"])
            if isinstance(read, str):
                unread_tags.append(unread_tags_row(state["tags_of"], read))
                left_out_units.add(name)
                continue
            tags = read
        # interface-range / structural collapse: mtu may have been
        # populated from a ``set interfaces interface-range <r> mtu
        # <N>`` line via the range-fold pass.  A unit above 0 has no
        # media MTU: its ``family inet mtu`` is its IP MTU and its
        # ``family inet6 mtu`` its IPv6 MTU (below).  Up to 0.8.2 the
        # second was read as the unit's MTU, and so was written for
        # IPv4 as well.
        payload = (
            _media_mtu_read(name, state["mtu"], device_tags.get(name, 0))
            if "mtu" in state
            else None
        )
        if _MADE in state:
            # The device completes these from its hardware address, and
            # another line can state the same address (``address X
            # preferred``): none of them is an address of the tree.
            for ip, prefix in state[_MADE]:
                found.made.made(name, f"{ip}/{prefix}", "eui-64")
            state["ipv6"] = [
                pair for pair in state.get("ipv6", []) if pair not in state[_MADE]
            ]
        iface = CanonicalInterface(
            name=name,
            enabled=(
                state.get("enabled", True)
                and not _down_with_its_device(name, disabled_devices)
            ),
            description=state.get("description", ""),
            interface_type=_infer_iface_type(name),
            access_vlan=state.get("access_vlan"),
            # GAP 7: the per-unit 802.1Q tag on a routed sub-interface
            # surfaces on the DEDICATED CanonicalInterface.dot1q_vlan
            # (not access_vlan).  None = untagged (the common case for
            # unit 0) or not a tagged routed sub-interface.  A unit of
            # two tags (``vlan-tags outer X inner Y``) has the inner one
            # on dot1q_inner_vlan.
            dot1q_vlan=tags[0] if tags else None,
            dot1q_inner_vlan=tags[1] if tags else None,
            mtu=payload,
            # ``family inet mtu``, of unit 0 or of a unit above it:
            # the IP MTU, the largest IP packet already.
            ip_mtu=ip_mtu_read(
                "juniper_junos", state.get("inet_mtu"), payload,
                ipv4=bool(state.get("ipv4")) or state.get("dhcp_client", False),
            ),
            # ``family inet6 mtu``, of unit 0 or of a unit above it.
            ipv6_mtu=ipv6_mtu_read(state.get("inet6_mtu"), payload),
            # Phase 4 rank-4: L2 switchport semantics.
            switchport_mode=state.get("switchport_mode"),
            trunk_native_vlan=state.get("trunk_native_vlan"),
            lag_member_of=state.get("lag_member_of"),
            # Wave-6 render-side emit at 5edf800 surfaces
            # ``set interfaces <name> unit 0 family inet dhcp`` for
            # ``iface.dhcp_client=True``.  Parser symmetry: recognise
            # the same token shape and round-trip the flag.
            dhcp_client=state.get("dhcp_client", False),
            dhcp_client_v6=state.get("dhcp_client_v6", ""),
            # tunnel_type inferred from the Junos interface-name prefix
            # (``gr-`` → gre, ``ip-`` → ipip, ``st0`` → ipsec).  Any
            # explicit override stashed by the parser walk wins.
            tunnel_type=state.get("tunnel_type") or _infer_tunnel_type(name),
            tunnel_source_address=state.get("tunnel_source_address", ""),
            tunnel_destination=state.get("tunnel_destination", ""),
        )
        iface._no_switchport = _routed_with_no_address(name, state)
        # Wave B/C: per-address anycast-gateway companions + per-unit
        # MAC overrides.  Junos's ``virtual-gateway-v4-mac`` is per-
        # unit (one MAC covers every v4 address on that unit); the
        # per-IP ``virtual-gateway-address`` is per-address.  The MAC
        # only applies to GLOBAL-scope IPv6 addresses (fe80::/10
        # link-local stays bare).
        v4_anycast_map = state.get("ipv4_anycast", {})
        v4_mac = state.get("v4_mac", "")
        primary = state.get("ipv4_primary")
        for ip, prefix in state.get("ipv4", []):
            iface.ipv4_addresses.append(
                CanonicalIPv4Address(
                    ip=ip,
                    prefix_length=prefix,
                    # One stated ``primary`` is; which one is where
                    # none is stated, `_primary_address` says.
                    is_secondary=primary not in (None, (ip, prefix)),
                    virtual_gateway_address=v4_anycast_map.get((ip, prefix), ""),
                    virtual_gateway_mac=v4_mac,
                )
            )
        # GAP-EVPN-3: IPv6 addresses.  Scope inferred from the
        # fe80::/10 prefix (Junos doesn't keyword-tag link-local).
        # fe80::/10 covers fe80::/16 through febf::/16 (first 10
        # bits are 1111111010 = fe + {8,9,a,b}<rest>).
        v6_anycast_map = state.get("ipv6_anycast", {})
        v6_mac = state.get("v6_mac", "")
        for ip, prefix in state.get("ipv6", []):
            lo = ip.lower()
            scope = (
                "link-local"
                if (
                    len(lo) >= 3
                    and lo[:2] == "fe"
                    and lo[2] in ("8", "9", "a", "b")
                )
                else "global"
            )
            iface.ipv6_addresses.append(
                CanonicalIPv6Address(
                    ip=ip,
                    prefix_length=prefix,
                    scope=scope,
                    virtual_gateway_address=v6_anycast_map.get((ip, prefix), ""),
                    # Link-local addresses don't carry the per-unit
                    # MAC override (Junos's virtual-gateway-v6-mac
                    # only applies to global-scope addresses; fe80::/10
                    # stays bare to match the QFX10K2 fixture shape).
                    virtual_gateway_mac=v6_mac if scope == "global" else "",
                )
            )
        # Wave B: VRRP / FHRP redundancy groups bound to this unit.
        # Junos binds ``vrrp-group <gid>`` under a specific
        # ``family inet address <ip>``; we accumulate per-group state
        # in ``state["vrrp_groups"]`` (keyed by gid) during dispatch
        # and materialise here in deterministic group-id order.
        vrrp_scratch = state.get("vrrp_groups", {})
        six_scratch = state.get(_VRRP6, {}).get("vrrp_groups", {})
        for gid in sorted(vrrp_scratch.keys() | six_scratch.keys()):
            vrrp_group = _vrrp_group_of_both(
                name, gid, vrrp_scratch.get(gid), six_scratch.get(gid), found,
            )
            if vrrp_group.mode == "vrrp":
                # Version 3 where the config states ``protocols vrrp
                # version-3``; else Junos's own, which is not
                # established (``VRRP_VERSION_NOT_STATED``).
                vrrp_group.vrrp_version = (
                    3 if found is not None and found.vrrp_version_3
                    else VRRP_VERSION_NOT_STATED["juniper_junos"]
                )
            iface.vrrp_groups.append(vrrp_group)
        intent.interfaces.append(iface)

    # GAP 6: resolve pending ``routing-instances <name> interface
    # <iface>`` assignments now that interfaces are materialised.
    # Each CanonicalRoutingInstance record may have a
    # _pending_interfaces side-attribute from
    # _apply_routing_instances; walk and set
    # CanonicalInterface.vrf accordingly.  Falls back to
    # creating a stub interface if the named interface never got
    # declared (parse-tolerance — keeps the canonical tree
    # complete).
    iface_by_name = {i.name: i for i in intent.interfaces}
    stubs_made = False
    for ri in intent.routing_instances:
        pending = getattr(ri, "_pending_interfaces", None)
        if not pending:
            continue
        for iface_name in pending:
            if iface_name in left_out_units:
                # Left out for its tags, and said: a stub of it
                # would be a unit with no tag in the instance.
                continue
            iface = iface_by_name.get(iface_name)
            # Phase 4 rank-5: routing-instances reference UNITs
            # (``Loopback0.0``); canonical stores parent (``Loopback0``)
            # -- unless the unit carries a tag, and is a record of its
            # own (``_tagged_units_0``), found by its name above.
            # See PHASE4_RECONCILIATION.md rank 5 (~18 cells).
            if iface is None and iface_name.endswith(".0"):
                iface = iface_by_name.get(iface_name[:-2])
            if iface is None:
                # Interface referenced under routing-instance but
                # never declared via ``set interfaces`` — create a
                # stub so the VRF membership doesn't silently
                # disappear on round-trip.  Unit 0 of a port is the
                # port, as the interface materialiser has it.
                m = _PORT_UNIT_0_RE.match(iface_name)
                stub = m.group(1) if m else iface_name
                iface = CanonicalInterface(
                    name=stub,
                    enabled=not _down_with_its_device(stub, disabled_devices),
                    interface_type=_infer_iface_type(stub),
                    vrf=ri.name,
                )
                intent.interfaces.append(iface)
                stubs_made = True
                iface_by_name[stub] = iface
            else:
                iface.vrf = ri.name
        # Clean up the side-attribute so it doesn't leak into
        # downstream serialisation.
        try:
            object.__delattr__(ri, "_pending_interfaces")
        except AttributeError:
            pass
    if stubs_made:
        # Each stub where the loop above would have put it, had a
        # line made it (the list is in that order, and the sort is
        # stable): left after every interface, a stub was written
        # there, read back among its device's units, and written
        # elsewhere by a second pass.  One sort, after the last.
        intent.interfaces.sort(key=lambda i: _natural_port_sort_key(i.name))
    # What an interface routes that a logical system's or a tenant's
    # routing instance names (:mod:`.systems`): left out here, where
    # each interface has its record and no unit is folded onto a VLAN.
    found.systems.leave_out(intent, irb_state, server_groups)

    # --- Phase 4 rank-4: LAG / IRB / L2 vlan-members post-pass ---
    #
    # 1. Materialise CanonicalLAG records from the lag_state
    #    accumulator.  Each entry is keyed by ae-name (e.g. ``ae0``)
    #    with the ordered member list and the LACP mode.
    # Index by name once (O(1) merge) instead of rescanning the growing
    # intent.lags per ae — the O(D**2) sibling of the arista channel-group
    # scan (2026-07-06 review MEDIUM #31).  Pre-seed from intent.lags so the
    # apply-groups-composition else-branch stays byte-identical.
    lags_by_name: dict[str, CanonicalLAG] = {lag.name: lag for lag in intent.lags}
    for ae_name, lag_entry in lag_state.items():
        members = list(lag_entry.get("members", []))
        # A Junos aggregate with NO ``aggregated-ether-options lacp
        # active|passive`` line is a STATIC (non-LACP) bundle — NOT active.
        # Defaulting to ``active`` invented ``set … lacp active`` on re-render,
        # which taken to a static-bonded peer brings the bundle DOWN
        # (protocol-changing loss).  ``static`` round-trips (render emits no
        # lacp line for it) — promotion #5.
        mode = lag_entry.get("mode", "static") or "static"
        # Don't accumulate duplicates if the same LAG already exists
        # (defensive for groups + apply-groups composition).
        existing = lags_by_name.get(ae_name)
        if existing is None:
            new_lag = CanonicalLAG(name=ae_name, members=members, mode=mode)
            intent.lags.append(new_lag)
            lags_by_name[ae_name] = new_lag
        else:
            existing.mode = mode
            for m in members:
                found.once.add(existing.members, m)
    # In the order of their names, as the interfaces are: in the order
    # each was first named, a LAG came after another whenever a port
    # named it first, and the output read back -- whose ports are
    # written in the order of THEIR names -- gave the LAGs in another
    # order, which a second pass wrote.
    intent.lags.sort(key=lambda lag: _natural_port_sort_key(lag.name))

    # 2. Resolve L2 ``vlan members <NAME>`` lists on access / trunk
    #    interfaces — convert vlan-name lookups to numeric VIDs by
    #    consulting intent.vlans.  Names that don't resolve are
    #    silently dropped (parse tolerance).
    vid_by_vlan_name = {v.name: v.id for v in intent.vlans if v.name}
    # Access ports whose ``vlan members`` name more than one VLAN.
    in_several: list[str] = []
    for name, state in iface_state.items():
        names_list = state.get("l2_vlan_member_names")
        if not names_list:
            # A trunk that states no ``vlan members``: what the
            # platform's trunk carries by default, which on Junos is
            # no VLAN.
            unstated = iface_by_name.get(name)
            if (
                unstated is not None
                and unstated.switchport_mode == "trunk"
                and not unstated.trunk_allowed_vlans
            ):
                unstated.trunk_allowed_vlans = unstated_trunk_list("juniper_junos")
            continue
        iface = iface_by_name.get(name)
        if iface is None:
            continue
        # No ``interface-mode`` (ELS) or ``port-mode`` line: the port
        # is in access mode, Juniper's stated default ("when you boot
        # the switch and do not explicitly configure a port mode, all
        # interfaces on the switch are in access mode", Configuring
        # Gigabit Ethernet Interfaces (CLI Procedure), ELS; the
        # ``port-mode`` statement's Default says the same).  It was
        # read as a trunk, so an access port of VLAN 10 came out as a
        # trunk on every target.
        if iface.switchport_mode is None:
            iface.switchport_mode = "access"
        if iface.switchport_mode == "access":
            # Access mode: the first resolved member becomes the
            # access_vlan.  (#8) Numeric ``members <vid>`` resolve
            # directly, not just via the name→id map.  A port that
            # names another VLAN as well (or ``all``) is said in a row
            # (``in_several``): an access port takes the untagged
            # frames of one VLAN, and what the device does with such a
            # list is not the parser's to guess.
            several = False
            for vname in names_list:
                if vname == "all":
                    several = True
                    continue
                vids = _resolve_vlan_member_to_vids(vname, vid_by_vlan_name)
                if not vids:
                    continue
                if iface.access_vlan is None:
                    iface.access_vlan = vids[0]
                several = several or any(
                    vid != iface.access_vlan for vid in vids
                )
            if several:
                in_several.append(name)
        elif iface.switchport_mode == "trunk":
            # Junos `vlan members all` is the operator-form for "all
            # VLANs allowed on this trunk" — what Arista writes as
            # `switchport trunk allowed vlan all` / `1-4094`.  Expand
            # to the full VID range so canonical comparison and any
            # cross-vendor render carry the same semantic.  (The
            # renderer writes `all` for that full range and for no
            # other list.)
            if any(vname == "all" for vname in names_list):
                charge("vlan_ids", 4094, "vlan members all")
                iface.trunk_allowed_vlans = vlan_id_run(1, 4094)
                continue
            # (#8) Each member may be a name, a numeric VID, or a numeric
            # range (``100-110``) — resolve/expand all three.
            # Set-guard the dedup (perf review P1): a ``members 1-4094`` token
            # expands to 4094 VIDs, each previously deduped by ``not in`` over
            # a list that grows to 4094 -> ~16.7M compares/line (O(range x
            # list)).  A ``seen`` set makes it O(1) per VID; order preserved
            # (VID-ascending within a range, first-seen across ranges).
            seen_vids = set(iface.trunk_allowed_vlans)
            for vname in names_list:
                for vid in _resolve_vlan_member_to_vids(
                    vname, vid_by_vlan_name
                ):
                    if vid not in seen_vids:
                        seen_vids.add(vid)
                        iface.trunk_allowed_vlans.append(vid)

    # The older grammar's native VLAN, which its trunk carries beside
    # its members, now that each list is what its members name.
    older_native = _older_grammar_native(iface_state, iface_by_name)

    # 3. Attach IRB SVI L3 addresses to the matching CanonicalVlan
    #    AND prune the redundant irb.<vid> interface — but ONLY
    #    when:
    #
    #    * The operator declared a ``set vlans <NAME> l3-interface
    #      irb.<vid>`` binding (signalling SVI intent), AND
    #    * The irb.<vid> interface states nothing a VLAN record
    #      does not hold: its IPv4 addresses and its kind, and
    #      every other field at its default
    #      (:func:`_states_more_than_a_vlan_holds`).
    #
    #    A real-capture fixture from Batfish (``junos2541``) carries
    #    irb.<vid> bindings inside ``routing-instances`` (VRF) — we
    #    must preserve those interfaces as-is so the routing-
    #    instance round-trips correctly.  The cross-vendor
    #    Aruba/OPNsense -> Junos render case the rank-4 fix
    #    targets always emits a fresh irb.<vid> with no VRF binding,
    #    which IS safe to fold onto the vlan.
    # Two source-shape cases produce IRB IPs:
    #
    #   a) ``set interfaces irb unit <vid> family inet address ...``
    #      — IPs land in ``irb_state[vid]["ipv4"]`` via the
    #      ``name == "irb"`` branch in ``_apply_interfaces``.
    #   b) ``set interfaces irb.<vid> unit 0 family inet address ...``
    #      — the dotted-name shorthand operators sometimes paste, and
    #      the shape produced by block-form -> set-form conversion
    #      when the source authored ``irb { unit <vid> { ... } }``.
    #      These IPs land on the materialised
    #      ``CanonicalInterface(name="irb.<vid>")`` because the
    #      ``irb_state`` branch only fires for ``name == "irb"``.
    #
    # Both cases must fold onto the matching vlan when an
    # ``l3-interface irb.<vid>`` binding declares the SVI intent —
    # otherwise the SVI IP is silently lost from the VLAN-centric
    # view that downstream renderers (Aruba, OPNsense) consume.
    # See ``project_switchport_to_vlan`` for the symmetric fix on
    # the per-port vlan-members surface.
    #
    # The number of a unit is any number, and its VLAN is the one that
    # names it: each unit goes by its VLAN's number before the fold,
    # which reads the VLAN from the unit's name.
    unit_rows = _units_by_their_vlans_number(intent, irb_state, server_groups, found)
    if unit_rows:
        iface_by_name = {i.name: i for i in ticked(intent.interfaces)}
    bound_vids: set[int] = set()
    # O(1) id lookup for the fold; stubs appended below are added to the index
    # so a later irb entry sharing a vid still matches (2026-07-06 MEDIUM #32).
    fold_vlan_by_id: dict[int, CanonicalVlan] = {v.id: v for v in intent.vlans}
    named_elsewhere = _units_another_record_names(intent, server_groups)
    for vid, irb_entry in irb_state.items():
        if "vlan_name" not in irb_entry:
            # No l3-interface binding — preserve irb.<vid> as-is.
            continue
        # Check whether the irb.<vid> interface (if it exists) has
        # any load-bearing field that would be lost on prune.
        sub_iface = iface_by_name.get(f"irb.{vid}")
        # An MTU is the unit's own as well: a VLAN record holds none,
        # so a unit folded with one (``family inet mtu 9000``) lost it,
        # Junos to Junos included.  So is a ``disable`` -- the unit's own
        # (``irb unit 10 disable``) or the device's (``irb disable``):
        # a VLAN record has no state of its own, and folded, a disabled
        # unit's addresses were the VLAN's, up, on every target that
        # writes them (``interface Vlan10`` with no ``shutdown``), Junos
        # to Junos included, in jobs that said ``completed``.  And so,
        # once more, were a VRRP group and a DHCP client, which a hand
        # list of such fields had left out: the unit is kept wherever
        # it states anything beyond what the VLAN record holds.
        if sub_iface is not None and _states_more_than_a_vlan_holds(sub_iface, vid):
            # Load-bearing — leave the iface alone, don't fold to vlan.
            continue
        # And one a route, a DHCP group, a VTEP or a VRRP group names:
        # folded, no record had the name they hold, so nothing moved it
        # with the VLAN and no target had a name of its own for it.
        if sub_iface is not None and sub_iface.name in named_elsewhere:
            continue
        vlan = fold_vlan_by_id.get(vid)
        if vlan is None and vid not in _VLAN_NUMBERS:
            # A VLAN with no number that names unit 0, or a unit
            # numbered above every VLAN: the unit is no VLAN's number.
            continue
        if vlan is None:
            stub_name = irb_entry.get("vlan_name", f"VLAN-{vid}")
            vlan = CanonicalVlan(id=vid, name=stub_name)
            intent.vlans.append(vlan)
            fold_vlan_by_id[vid] = vlan
        # Source-shape (a): IPs gathered from ``set interfaces irb
        # unit <vid>`` lines via the irb_state accumulator.  Wave C:
        # also carry per-address virtual_gateway_address + per-unit
        # MAC overrides through the fold so VLAN-centric consumers
        # (Aruba / OPNsense render paths) see the full anycast
        # surface.
        irb_v4_anycast = irb_entry.get("ipv4_anycast", {})
        irb_v4_mac = irb_entry.get("v4_mac", "")
        existing_addrs = {
            (a.ip, a.prefix_length) for a in vlan.ipv4_addresses
        }
        primary = irb_entry.get("ipv4_primary")
        for ip, prefix in irb_entry.get("ipv4", []):
            if (ip, prefix) not in existing_addrs:
                existing_addrs.add((ip, prefix))
                vlan.ipv4_addresses.append(
                    CanonicalIPv4Address(
                        ip=ip,
                        prefix_length=prefix,
                        is_secondary=primary not in (None, (ip, prefix)),
                        virtual_gateway_address=irb_v4_anycast.get(
                            (ip, prefix), "",
                        ),
                        virtual_gateway_mac=irb_v4_mac,
                    )
                )
        # Note: CanonicalVlan only carries IPv4 SVI addresses, not
        # IPv6.  IPv6 SVI addresses live on the explicit
        # ``CanonicalInterface(name="irb.<vid>")`` instead, which is
        # preserved as load-bearing when v6 is present (see prune
        # check above).  No IPv6 fold here.
        # Source-shape (b): IPs that landed on a materialised
        # ``CanonicalInterface(name="irb.<vid>")`` because the source
        # used the dotted-name shorthand instead of the ``unit <vid>``
        # form.  Carry them over too so the vlan ends up with the SVI
        # IP regardless of which input shape the operator used.
        if sub_iface is not None and sub_iface.ipv4_addresses:
            existing_addrs = {
                (a.ip, a.prefix_length) for a in vlan.ipv4_addresses
            }
            for addr in sub_iface.ipv4_addresses:
                pair = (addr.ip, addr.prefix_length)
                if pair not in existing_addrs:
                    vlan.ipv4_addresses.append(addr.model_copy(deep=True))
                    existing_addrs.add(pair)
        bound_vids.add(vid)

    # 4. Prune any ``irb.<vid>`` sub-interface that was folded onto
    #    a CanonicalVlan in step 3.  ``bound_vids`` only contains
    #    vids that were safely foldable (no VRF / description / v6 /
    #    LAG / MTU / disable).  The bare ``irb`` is not pruned here: a record of that
    #    name exists only when a line configures the device itself or
    #    its unit 0 (``found.stated``), and what such a line states --
    #    an MTU, an address on unit 0 -- is not a unit's to fold.
    pruned: list[CanonicalInterface] = []
    for iface in intent.interfaces:
        if iface.name.startswith("irb."):
            try:
                sub_vid = int(iface.name[4:])
            except ValueError:
                sub_vid = -1
            if sub_vid in bound_vids:
                continue
        pruned.append(iface)
    if len(pruned) != len(intent.interfaces):
        intent.interfaces = pruned
        iface_by_name = {i.name: i for i in intent.interfaces}

    _vnis_of_later_vlans(intent, vlan_by_name, found)

    # GAP-EVPN-2: stamp every CanonicalVxlan record with the
    # switch-level vtep-source-interface + vxlan-port we observed.
    # Both default to no-op; non-default values overwrite every
    # record uniformly (matches Junos's switch-level semantic).
    pending_si = getattr(intent, "_pending_vxlan_source_interface", "")
    pending_up = getattr(intent, "_pending_vxlan_udp_port", 4789)
    # The statement names a logical interface (``lo0.0``), and the tree
    # keeps unit 0 in the device's record (``lo0``), as it does for a
    # routing instance's ``interface lo0.0``: the source is that record,
    # unless the unit is a record of its own.  The renderer writes the
    # unit back.  Up to 0.8.2 the tree held ``lo0.0``, a name no
    # interface record has.
    if pending_si:
        pending_si = unit_0_as_held(pending_si, {i.name for i in intent.interfaces})
    if intent.vxlan_vnis and (pending_si or pending_up != 4789):
        for rec in intent.vxlan_vnis:
            if pending_si and not rec.source_interface:
                rec.source_interface = pending_si
            if pending_up and rec.udp_port == 4789:
                rec.udp_port = pending_up
    # Clean up scratch attrs so they don't leak.
    for attr in ("_pending_vxlan_source_interface", "_pending_vxlan_udp_port"):
        try:
            object.__delattr__(intent, attr)
        except AttributeError:
            pass
    # The VTEP's source interface sends from its first address: the
    # address a target that states one (AOS-CX, VyOS) writes.
    vtep_source_by_its_interface(intent)

    # The anycast gateways of an edge-routed fabric, which an IRB unit's
    # own MAC makes, once every VNI and every unit is read.
    macs_not_read = _gateways_by_their_mac(intent, irb_state)

    # A routed device's ``native-vlan-id`` names the unit that takes
    # its untagged frames, before any VLAN is made of the id.
    no_native_unit = _native_units(intent)

    # Bug 3 transpose: mirror per-port switchport state into the
    # VLAN-centric tagged_ports / untagged_ports lists so VLAN-
    # centric renderers (Aruba, OPNsense) can emit the membership.
    # Junos parses ethernet-switching subcommands into per-iface
    # switchport_mode / access_vlan / trunk_allowed_vlans; without
    # this projection, those bindings never reach a VLAN-centric
    # target.  See translator-plans.txt BUG 3.
    #
    # Phantom-VLAN guard (Phase 4b Wave 7c-C): mirrors the
    # cisco_iosxe_cli pattern.  ``project_switchport_to_vlan``
    # synthesises bare :class:`CanonicalVlan` records for any VID
    # referenced by a ``vlan members`` line that didn't have a
    # matching top-level ``vlans <name>`` stanza (or
    # ``native-vlan-id`` reference).  On a cross-vendor pass from a
    # source that already pruned phantoms (Cisco IOS-XE), a wide
    # trunk-allowed range on the rendered Junos output silently re-
    # inflates the canonical VLAN table.  Snapshot legitimate VLAN
    # ids BEFORE projection, prune phantoms AFTER.  Trunk-allowed
    # / access-vlan attributes on each iface stay untouched.
    from ...canonical.transforms import (
        project_switchport_to_vlan,
        switchport_declared_vlan_ids,
    )
    # Keep every VID the switchport config declares: access / native
    # singles (a Junos ``vlan members 20`` access port /
    # ``native-vlan-id``), plus the members of any trunk ``vlan members``
    # list narrow enough to be a specific declaration.  Only VIDs
    # appearing solely in a WIDE range are dropped as possible phantoms.
    # See ``canonical.transforms.switchport_declared_vlan_ids``.
    _describe_vlans(intent, found.vlan_descriptions)
    legitimate_vlan_ids = (
        {v.id for v in intent.vlans} | switchport_declared_vlan_ids(intent)
    )
    project_switchport_to_vlan(intent, keep=legitimate_vlan_ids)
    intent.vlans = [v for v in intent.vlans if v.id in legitimate_vlan_ids]

    # Cluster E.1-B: materialise CanonicalDHCPPool records from the
    # DHCP accumulator.  The modern form's pools and server groups are
    # independent statements, which the interfaces' addresses link
    # (:mod:`.server_groups`).  A pool of the older form (we keyed it by
    # ``_legacy:<network>``) has no name and no group.
    modern = {
        key: entry.get("network", "") for key, entry in ticked(dhcp_pool_state.items())
        if not key.startswith("_legacy:")
    }
    records = {i.name for i in ticked(intent.interfaces)}
    # A group names a logical interface (``ge-0/0/1.0``), and the tree
    # keeps unit 0 in the device's record, as it does for a routing
    # instance's ``interface lo0.0``.  Up to 0.8.2 the pool was on
    # ``ge-0/0/1.0``, a name no record has, and another vendor's output
    # served it nowhere.
    linked = link(
        modern, server_groups, pool_interfaces(intent), lambda unit: unit_0_as_held(unit, records),
        left_out=found.systems.networks, older=len(modern) < len(dhcp_pool_state),
    )
    pool_losses = list(linked.losses)
    unread_ranges: list[str] = []
    no_addresses: list[str] = []
    # Each pool by whether it is of the older form, and its name.
    none_left: list[tuple[bool, str]] = []
    unread_exclusions: list[tuple[bool, str]] = []
    own = own_addresses_of(intent)
    for pool_key, entry in ticked(dhcp_pool_state.items()):
        interface = linked.interfaces.get(pool_key, "")
        if found.systems.serves(interface, entry.get("network", "")):
            continue
        # A pool's ranges are read by name; the tree holds every run of
        # them, less what the pool excludes
        # (``dhcp_pools.pool_reading``), and rows say what is not read.
        reading = _reading_of(entry, own)
        start_ip, end_ip = reading.start_ip, reading.end_ip
        legacy = pool_key.startswith("_legacy:")
        name = pool_key[len("_legacy:"):] if legacy else pool_key
        if reading.unread_range:
            unread_ranges.append(name)
        if reading.unread:
            unread_exclusions.append((legacy, name))
        if reading.none_left:
            none_left.append((legacy, name))
            continue
        # A pool that states neither a network nor a range (only its
        # options) hands out no address the tree can hold.
        if not (entry.get("network") or start_ip or end_ip):
            no_addresses.append(name)
            continue
        pool_losses.extend(more_routers(pool_key, entry))
        pool = pool_of_entry(entry, own, reading)
        pool.interface = interface
        pool._name = pool_key
        intent.dhcp_servers.append(pool)
    note_what_is_not_of_the_primary(intent)

    logger.debug(
        "juniper_junos parsed: hostname=%r ifaces=%d vlans=%d "
        "vxlan_vnis=%d vrfs=%d routes=%d users=%d snmp=%s "
        "groups=%d apply_groups=%d (input=%d chars)",
        intent.hostname,
        len(intent.interfaces),
        len(intent.vlans),
        len(intent.vxlan_vnis),
        len(intent.routing_instances),
        len(intent.static_routes),
        len(intent.local_users),
        "yes" if intent.snmp else "no",
        len(group_lines),
        len(applied_groups),
        len(raw),
    )
    # De-dup the additive management-plane server lists once, first-seen order
    # preserved -- the per-line appends above are O(1); a per-line ``not in``
    # scan would be O(N^2) in the count of distinct servers (perf review P2).
    intent.dns_servers = list(dict.fromkeys(intent.dns_servers))
    intent.ntp_servers = list(dict.fromkeys(intent.ntp_servers))
    intent.syslog_servers = list(dict.fromkeys(intent.syslog_servers))
    intent.roles_defined = list(dict.fromkeys(intent.roles_defined))
    server_rows = _servers_of_the_global_table(intent, found)
    trap_rows = _trap_hosts_of_the_global_table(intent, found)
    if intent.snmp is not None:
        for community in ticked(found.community_granted.keys() | found.community_closed):
            why, clients = _community_clients(
                found.community_granted.get(community, set()),
                community in found.community_closed,
            )
            found.communities.state(community, why=why, clients=clients)
        intent.snmp.communities = found.communities.read()
    # The SNMPv3 trap hosts, and the row of each statement of them that
    # is not read, at the first line of those (:mod:`.snmp_notify`).
    notified = found.notifications.resolve(intent.snmp) if intent.snmp is not None else set()
    # An SNMPv3 user whose group restricts it, and every host sent as
    # it, once the hosts are made (:func:`_v3_group_access`).
    v3_rows = (
        found.v3_groups.keep(intent.snmp, "snmp v3 usm local-engine user")
        if intent.snmp is not None else []
    )
    if found.snmp_off:
        v3_rows += agent_off(
            intent.snmp,
            "SNMP is switched off on the source (`system processes snmp disable`)",
        )
    for label in [label for label in ticked(unread_at) if "\n" in label]:
        shown = unread_at.pop(label)
        row, key = label.split("\n", 1)
        if key not in notified and shown < unread_at.get(row, shown + 1):
            unread_at[row] = shown
    for number, gname, path in ticked(met_in_groups):
        if gname in applied:
            inactive_met[path] = min(number, inactive_met.get(path, number))
    # What the source holds and does not run, in the order of the text.
    out_of_force: list[tuple[int, tuple[str, Sequence[str]]]] = [
        (number, left_out.get(path, ("inactive", path)))
        for path, number in ticked(inactive_met.items())
    ]
    out_of_force.extend(
        (group_at[gname], ("unapplied", ("groups", gname))) for gname in ticked(unapplied)
    )
    out_of_force.sort(key=lambda entry: entry[0])
    management_rows = put_the_port_there(intent, found.management_instance)
    intent.dropped_tier3_sections = [
        *left_out_rows(statement for _number, statement in out_of_force),
        *unread_tags,
        *_switching_units_0_row(tagged_units_0),
        *found.bridge_domains.rows(),
        *_units_not_held_row(units_not_held),
        *_encapsulation_row(encapsulated),
        *_bundle_rows(found),
        *range_rows.rows(),
        *_tunnel_rows(found),
        *_client_option_rows(found),
        *_vrrp6_rows(found),
        *found.made.rows(),
        *found.systems.rows(),
        *unit_rows,
        *macs_not_read,
        *_vlans_of_no_number_row(intent, found),
        *_in_several_vlans_row(in_several),
        *_no_native_unit_row(no_native_unit),
        *_older_native_rows(older_native),
        *pool_rows(unread_ranges, no_addresses),
        *note_losses(intent, pool_losses),
        *exclusion_rows(none_left, unread_exclusions),
        *_static_routes_not_held_rows(found.routes_not_held),
        *_routes_of_other_tables_row(found.routes_of_other_tables),
        *management_rows,
        *server_rows,
        *found.communities.rows("snmp community"),
        *v3_rows,
        *trap_rows,
        *([unread_zone_row(
            "system time-zone",
            "not a name of the tz database, nor GMT and an offset Junos takes",
        )] if found.zone_unread else []),
        *rows_with(unread_level_rows(
            sorted(unread_at, key=lambda label: (label in under_read_paths, unread_at[label])),
            in_no_level=no_level[0], first_in_no_level=no_level[1],
        ), _ANSWERED_ON_SOME_INTERFACES if intent.snmp is not None else {}),
    ]
    if not cut_lines:
        return intent, raw
    return intent, "\n".join(
        line for number, line in enumerate(ticked(lines))
        if number not in cut_lines
    ) + "\n"


# ---------------------------------------------------------------------------
# Tokeniser + dispatch
# ---------------------------------------------------------------------------


def _media_mtu_read(device: str, stated: int, tags: int) -> int:
    """The payload of a device whose config states media ``mtu``
    *stated*: the number less the Ethernet header, and 4 bytes for each
    of the *tags* its frames carry (:func:`_tags_of_devices`;
    :func:`media_mtu_counts_a_header`).  The tree's MTU
    is the largest IP packet, and a Junos media MTU counts the bytes
    in front of it; copied as it stood, ``mtu 1514`` -- the default of
    a Junos Ethernet port -- was written ``mtu 1514`` on IOS-XE, NX-OS,
    EOS and AOS-CX, an IP MTU 14 bytes larger than the source's.
    """
    if not media_mtu_counts_a_header(device):
        return stated
    return mtu_read(
        "juniper_junos", stated, tags=tags if media_mtu_counts_a_tag(device) else 0,
    )


def _tags_of_devices(
    iface_state: dict[str, dict[str, Any]], statements: dict[str, str],
) -> dict[str, int]:
    """How many 802.1Q tags the frames of each device carry, for its
    media MTU (:func:`_media_mtu_read`): the count the device's tagging
    statement names (``TAGGING_STATEMENT_TAGS``) -- a unit of one tag
    on a ``flexible-vlan-tagging`` port still leaves room for two --
    and, where the device states none, the most tags one of its units
    carries, since a pasted fragment can leave the statement out.  A
    unit whose tags are not read whole (:func:`_tags_of_unit`) counts
    none.

    Args:
        iface_state: The parser's state, by interface name; a unit
            above 0 is ``<device>.<unit>``, and so is a unit 0 that
            carries a tag (``<device>.0``); any other unit 0 is the
            device.
        statements: The tagging statement each device states.
    """
    tags = {device: TAGGING_STATEMENT_TAGS[word] for device, word in statements.items()}
    for name, state in ticked(iface_state.items()):
        if not state.get("tag_statements"):
            continue
        device = name.rsplit(".", 1)[0] if "." in name else name
        if device in statements:
            continue
        read = _tags_of_unit(state["tag_statements"])
        if isinstance(read, str):
            continue
        tags[device] = max(tags.get(device, 0), 1 if read[1] is None else 2)
    return tags


#: What the classifier calls a name whose interface record is made
#: whether or not a line configures the device: a hardware port, and
#: a LAG.  Its units ride on it, and it is there with nothing stated
#: on it.  Every other name (``irb``, ``st0``, ``lo0``, ``vlan``, a
#: tunnel device, a name the classifier does not read) is a record
#: only where a line configures the device itself or its unit 0.
_HAS_A_RECORD_UNSTATED: frozenset[str] = HARDWARE_PORT_KINDS | {"lag", "hw_aggregate"}

#: A word of a line with no quote and no backslash in it.
_PLAIN_WORD_RE = re.compile(r"[^ \t\r\n]+")
#: What ends a run of plain characters outside quotes, and inside
#: double quotes.
_WORD_BREAK_RE = re.compile(r"[ \t\r\n'\"\\]")
_QUOTED_BREAK_RE = re.compile(r'["\\]')


def unit_0_as_held(name: str, records: Container[str]) -> str:
    """The tree's name for the logical interface *name* a statement
    refers to: unit 0 of a device is the device's own record
    (``lo0.0`` -> ``lo0``, ``ge-0/0/1.0`` -> ``ge-0/0/1``), as the
    parser makes it of ``set interfaces lo0 unit 0``, unless the unit
    is a record of its own (a unit 0 that carries a tag); any other
    name is as it stands.  The renderer writes the unit back
    (:func:`.port_names.logical_unit`).

    Args:
        name: The name the statement gives.
        records: The names of the tree's interface records.

    Returns:
        The name the tree holds for it.
    """
    if name.endswith(".0") and name not in records:
        return name[:-2]
    return name


def _split_words(payload: str) -> list[str]:
    """The words of *payload*, as ``shlex.split(payload, posix=True)``
    gives them, in time that fits the payload.

    ``shlex`` builds each word a character at a time by adding to a
    string it keeps on itself, which copies the word for every
    character: one word of 400,000 characters took a second and a
    half, and one of two megabytes six minutes.  Every ``set`` line
    goes through here.  The rules are ``shlex``'s for a POSIX shell
    word and nothing else -- white space parts words; ``'...'`` is
    literal; in ``"..."`` a backslash escapes a quote or a backslash
    and is itself kept before anything else; outside quotes it
    escapes the next character; quoted and bare pieces that touch
    are one word, and ``""`` is a word.

    Raises:
        ValueError: a quote that is never closed, or a backslash
            with nothing after it -- as ``shlex`` does.
    """
    if '"' not in payload and "'" not in payload and "\\" not in payload:
        return _PLAIN_WORD_RE.findall(payload)
    words: list[str] = []
    # The pieces of the word being read.  Each branch below adds one,
    # if only an empty one: ``""`` is a word.
    pieces: list[str] = []
    at = 0
    end = len(payload)
    while at < end:
        ch = payload[at]
        if ch in " \t\r\n":
            if pieces:
                words.append("".join(pieces))
                pieces = []
            at += 1
        elif ch == "'":
            close = payload.find("'", at + 1)
            if close < 0:
                raise ValueError("No closing quotation")
            pieces.append(payload[at + 1:close])
            at = close + 1
        elif ch == '"':
            at += 1
            while True:
                found = _QUOTED_BREAK_RE.search(payload, at)
                if found is None:
                    raise ValueError("No closing quotation")
                stop = found.start()
                pieces.append(payload[at:stop])
                if payload[stop] == '"':
                    at = stop + 1
                    break
                if stop + 1 >= end:
                    raise ValueError("No escaped character")
                escaped = payload[stop + 1]
                pieces.append(escaped if escaped in '"\\' else "\\" + escaped)
                at = stop + 2
        elif ch == "\\":
            if at + 1 >= end:
                raise ValueError("No escaped character")
            pieces.append(payload[at + 1])
            at += 2
        else:
            found = _WORD_BREAK_RE.search(payload, at)
            stop = end if found is None else found.start()
            pieces.append(payload[at:stop])
            at = stop
    if pieces:
        words.append("".join(pieces))
    return words


#: What a refusal calls the words a set line's bracket list is
#: written out to (the kind is ``words``, as for block form).
_FROM_A_LIST = "words of set commands written out from a bracket list"


def _set_statements(lines: list[str]) -> Iterator[tuple[int, list[str]]]:
    """Each ``set`` statement of *lines*, as its words, with the
    number of its line.

    A line whose leaf holds a bracket list -- ``vlan members [ DATA
    VOICE ]``, as the CLI takes it -- is one statement a value, as
    ``display set`` prints it and as the block form's list is
    (:func:`_leaf_lines`).  Read as it stood, ``[`` was the value
    and the list was lost: a port in no VLAN, a name server ``[``.
    The statements a list makes are counted in words before they
    are made: each is the line's whole path again.

    Args:
        lines: The config, a line each.

    Yields:
        ``(line number, words)`` for each statement, in order.

    Raises:
        LimitExceeded: A bracket list makes more words than the
            limits allow.
    """
    for number, raw_line in enumerate(ticked(lines)):
        line = raw_line.strip()
        # Junos set-form begins with `set ` (`delete ` and
        # `deactivate ` were read before, by `read_intent`).
        if not line.startswith("set "):
            continue
        tokens = _tokenise_set(line[4:])
        if not tokens:
            continue
        listed = _bracket_list(tokens)
        if listed is None:
            yield number, tokens
            continue
        prefix, values, trailing = listed
        charge(
            "words",
            len(values) * (len(prefix) + 1 + len(trailing)),
            _quoted(prefix),
            what=_FROM_A_LIST,
        )
        for value in ticked(values):
            yield number, [*prefix, value, *trailing]


def _bracket_list(
    words: list[str],
) -> tuple[list[str], list[str], list[str]] | None:
    """The words before the bracket list of *words*, the values in
    it and the words after its ``]`` (rare; kept as they are), or
    ``None`` where there is no list to write out: no ``[``, nothing
    before it, or nothing in it.  A list with no ``]`` runs to the
    end of the statement."""
    if "[" not in words:
        return None
    lb = words.index("[")
    try:
        rb = words.index("]", lb + 1)
    except ValueError:
        rb = len(words)
    prefix, values = words[:lb], words[lb + 1:rb]
    if not prefix or not values:
        return None
    return prefix, values, words[rb + 1:]


def _tokenise_set(payload: str) -> list[str]:
    """Split a Junos set-line payload into tokens, honouring quoted
    string values that contain spaces (e.g. ``description "WAN uplink"``).
    """
    try:
        return _split_words(payload)
    except ValueError:
        return payload.split()


#: The commands of the set form whose words are read: ``set``, and
#: the three :func:`read_intent` reads before it.
_READ_AS_WORDS = ("set ", "deactivate ", "activate ", "delete ")


#: A ``"..."`` that closes, or a backslash and the character it
#: escapes: what is left of a line without them holds a ``"`` only
#: where one is not closed.  The repeat is possessive: its two
#: alternatives begin with different characters, so giving one back
#: cannot make a match, and a repeat that may give back holds memory
#: for every character it reads.
_CLOSED_QUOTE_OR_ESCAPE_RE = re.compile(r'"(?:[^"\\]|\\.)*+"|\\.', re.DOTALL)


def _opens_a_quote(line: str) -> bool:
    """Whether *line*, a line of a set-form text with its white space
    stripped, is a statement whose ``"`` does not close on it.

    The set form is read a statement a line.  Read on, the lines
    after such a line were statements of their own, and text of the
    value shaped like a statement was configuration: an account with
    no password, say.  Where the value ends cannot be told from the
    text, so :func:`read_intent` refuses it.

    A ``'`` is a character here.  Whether the device takes it for a
    quote is not established, and no committed input has one; read
    as a quote (as :func:`_split_words` reads one), a ``'`` before
    the ``"`` hid it, and the lines after were read as statements
    again.  Where the two readings differ (a ``"`` between two
    ``'``), the text is refused rather than read.
    """
    if '"' not in line or not line.startswith(_READ_AS_WORDS):
        return False
    return '"' in _CLOSED_QUOTE_OR_ESCAPE_RE.sub("", line)


#: Junos release string.  Present in BOTH forms as a top-level statement:
#: set-form ``set version 25.4R1.12`` (``display set``) and block-form
#: ``version 25.4R1.12;`` — the optional ``set`` prefix + optional trailing
#: ``;`` make one regex cover both.  ``[\w.\-]+`` excludes the block-form
#: semicolon.  Extracted from the ORIGINAL input (pre block→set conversion).
#: A value in quotes may hold a space: a build prints ``version "8.2I0
#: [builder]";``, and read by the second form alone that was no version.
#: A ``#`` comment may follow on the line (``; ## last changed: ...``).
#: The end of the line is one run and then the comment: with a second
#: run after it, white space ahead of a word could be split two ways.
_VERSION_RE = re.compile(
    r'^(?:set[^\S\n]+)?version[^\S\n]+(?:"([^"\n]{1,80})"|"?([\w.\-]+)"?);?[ \t\r]*(?:#[^\n]*)?$',
    re.MULTILINE,
)


def _extract_version(raw: str) -> str:
    """Return the Junos release from the top-level ``version`` statement.

    Stored as :attr:`CanonicalIntent.source_version` (metadata only); the
    render path does not echo it, so it is informational.  Returns ``""``
    when the capture carries no version statement.
    """
    m = _VERSION_RE.search(raw)
    return (m.group(1) or m.group(2)) if m else ""


# ---------------------------------------------------------------------------
# Block-form (curly-brace hierarchical) → set-form conversion (GAP 9a)
# ---------------------------------------------------------------------------


#: The first word of a line of set-form.
_SETFORM_WORDS = frozenset({"set", "delete", "activate", "deactivate"})

#: What a DEVICE prints ahead of a statement: ``inactive:`` on one it
#: holds and does not run, ``protect:`` on one that may not be changed.
_DEVICE_TAGS = frozenset({"inactive:", "protect:"})

#: What a LOAD FILE may write there and no device prints -- the
#: operators of ``load replace`` and ``load update``.  ``replace:``,
#: ``active:`` and ``unprotect:`` leave the statement in force;
#: ``delete:`` says it is to be removed.  Not known, each was the
#: first word of the path: an interface named ``active:``.
_LOAD_FILE_TAGS = frozenset({"replace:", "active:", "unprotect:", "delete:"})

_STATEMENT_TAGS = _DEVICE_TAGS | _LOAD_FILE_TAGS

#: Between the tokens of one line and the next, for a reader that asks
#: where lines end.  No token is this: a word holds no white space.
_LINE_END = "\n"

class _Paths:
    """Paths, asked which of them a line begins with.

    A line is walked once, a word at a time, whatever the number of
    paths and of their lengths: each word is folded into one number
    with the words before it, and the number is looked up among the
    numbers the paths end on.  It is a walk down the tree of the
    paths with the tree left out -- a tree keeps a node for every
    word of every path, some two hundred bytes each, which for the
    ``deactivate`` lines one request may carry came to several
    hundred megabytes.  Here nothing is kept for a path but the path.

    Two paths may end on one number, so a path that is found is
    compared, word for word, before it is believed.
    """

    def __init__(self, paths: Iterable[tuple[str, ...]]) -> None:
        self._heads: set[str] = set()
        self._ends: dict[int, list[tuple[str, ...]]] = {}
        self._longest = 0
        for path in paths:
            if not path:
                continue
            link = 0
            for word in path:
                link = hash((link, word))
            self._ends.setdefault(link, []).append(path)
            self._heads.add(path[0])
            self._longest = max(self._longest, len(path))

    def __bool__(self) -> bool:
        return bool(self._ends)

    def over(self, words: Sequence[str]) -> tuple[str, ...] | None:
        """The shortest path that *words* begin with, by whole words
        (``ge-0/0/2`` is not the beginning of ``ge-0/0/20``), or
        ``None``."""
        if not words or words[0] not in self._heads:
            return None
        link = 0
        for count, word in enumerate(words, 1):
            if count > self._longest:
                break
            link = hash((link, word))
            for path in self._ends.get(link, ()):
                if len(path) == count and tuple(words[:count]) == path:
                    return path
        return None


class _Deletes:
    """What the ``delete`` lines of a set-form text take out: each path,
    to the number of the last line that deleted it.

    ``delete <path>`` removes "the statement and all its subordinate
    statements and identifiers" (Juniper's CLI guide) from what the
    lines BEFORE it stated; a ``set`` after it states it again.  A
    ``delete`` with no path removes everything.  A statement is
    therefore gone when a path it begins with was deleted by a later
    line, and only the latest such line matters.

    The paths are kept as :class:`_Paths` keeps its own, a path and
    nothing for each of its words, and a statement is walked once, a
    word at a time.  Only the LONGEST deleted path a statement begins
    with is compared word for word: every shorter one is a beginning
    of that path too, and its number was folded into that path's when
    the paths were indexed (the shorter first).  Compared with each of
    them, a statement under many nested deleted paths cost the square
    of its words.
    """

    def __init__(self) -> None:
        self._numbers: dict[tuple[str, ...], int] = {}
        self._everything = -1
        self._ends: dict[int, list[tuple[tuple[str, ...], int]]] = {}
        self._heads: set[str] = set()
        self._longest = 0
        self._indexed = False

    def __bool__(self) -> bool:
        return bool(self._numbers) or self._everything >= 0

    def add(self, path: tuple[str, ...], number: int) -> None:
        """Note that the line *number* deletes *path*, or everything
        when *path* is empty.  Every path is added before the first is
        asked after (:meth:`after`)."""
        if self._indexed:
            raise RuntimeError("a deleted path is added after the paths were asked after")
        if path:
            self._numbers[path] = number
        else:
            self._everything = number

    def _deepest(self, words: Sequence[str]) -> int:
        """The folded number of the longest indexed path *words*
        begin with, by whole words, or -1."""
        if not words or words[0] not in self._heads:
            return -1
        link = 0
        ends: list[tuple[int, int]] = []
        for count, word in enumerate(words, 1):
            if count > self._longest:
                break
            link = hash((link, word))
            if link in self._ends:
                ends.append((count, link))
        for count, link in reversed(ends):
            for path, number in self._ends[link]:
                if len(path) == count and tuple(words[:count]) == path:
                    return number
        return -1

    def _index(self) -> None:
        for path in ticked(sorted(self._numbers, key=len)):
            folded = max(self._numbers[path], self._deepest(path[:-1]))
            link = 0
            for word in path:
                link = hash((link, word))
            self._ends.setdefault(link, []).append((path, folded))
            self._heads.add(path[0])
            self._longest = max(self._longest, len(path))
        self._indexed = True

    def after(self, words: Sequence[str]) -> int:
        """The number of the last line that deletes the statement
        *words* (or a path it is under), or -1 when no line does."""
        if not self._indexed:
            self._index()
        return max(self._everything, self._deepest(words))


def _deleted_paths(payload: str) -> list[tuple[str, ...]]:
    """The paths a ``delete`` line deletes, *payload* being the line
    after its first word: one, or one a value of a bracket list, as a
    ``set`` line's list is written out (:func:`_set_statements`)."""
    tokens = _tokenise_set(payload)
    listed = _bracket_list(tokens)
    if listed is None:
        return [tuple(tokens)]
    prefix, values, trailing = listed
    charge(
        "words",
        len(values) * (len(prefix) + 1 + len(trailing)),
        _quoted(prefix),
        what=_FROM_A_LIST,
    )
    return [(*prefix, value, *trailing) for value in ticked(values)]


#: The words that apply configuration groups at a level, or keep a
#: level from inheriting them.
_APPLYING = frozenset({"apply-groups", "apply-groups-except"})

#: The groups of a chassis cluster's nodes, and the name that applies
#: each on its own node ("Each node (node0 or node1) in a chassis
#: cluster", Juniper's guide to ``${node}``).
_NODE_GROUPS = frozenset({"node0", "node1"})
_BY_NODE = "${node}"


def _applied_below(tokens: Sequence[str]) -> tuple[str, str] | None:
    """``(word, group)`` where the statement *tokens* -- a path from
    the top, or from below a group's name -- is ``apply-groups`` or
    ``apply-groups-except`` at a level below the top, or ``None``.

    The word comes last but one: a group name follows it, and a list
    of names is written out a statement a name (:func:`_set_statements`).
    A value that is the word comes last (``description
    apply-groups``), and is not taken for it."""
    if len(tokens) >= 3 and tokens[-2] in _APPLYING:
        return tokens[-2], tokens[-1]
    return None


def _groups_named(tokens: Sequence[str]) -> tuple[str, ...]:
    """The groups the statement *tokens* (a path from the top, or from
    below a group's name) applies: the names of ``apply-groups`` at the
    top, or the one name of an ``apply-groups`` below it; none for any
    other statement, ``apply-groups-except`` among them."""
    if tokens and tokens[0] == "apply-groups":
        return tuple(name for name in tokens[1:] if name not in ("[", "]"))
    below = _applied_below(tokens)
    if below is not None and below[0] == "apply-groups":
        return (below[1],)
    return ()


#: The sentence a set-form text with a ``wildcard`` command is refused
#: in.  It names the line and quotes nothing of the text: a parse
#: failure is logged.
#: The commands of a typed script that change what the lines before
#: them stated -- move it (``rename``), state it again elsewhere
#: (``copy``), rewrite what a pattern matches (``replace pattern``), or
#: reorder a list (``insert``).  No device prints one; this parser
#: applies none of them, and refuses the text rather than translate
#: what the device would no longer hold.
_CHANGES_WHAT_WAS_STATED = frozenset({"rename", "copy", "replace", "insert"})

CHANGES_MESSAGE = (
    "juniper_junos: line {line} is a `{command}` command, which changes "
    "what the lines before it stated.  This parser does not apply it, "
    "so it cannot tell what the configuration holds once the command "
    "is committed, and it does not read the text.  Paste the "
    "configuration as the device prints it once the command is "
    "committed (`show configuration | display set`)."
)

OPEN_QUOTE_MESSAGE = (
    "juniper_junos: line {line} opens a quoted value that does not "
    "close on that line.  This parser reads the set form a statement "
    "a line, so it cannot tell where the value ends, and it does not "
    "read the text.  Paste the configuration as the device prints it "
    "(`show configuration | display set`), each statement on a line "
    "of its own."
)

WILDCARD_MESSAGE = (
    "juniper_junos: line {line} is a `wildcard` command, which acts on "
    "every statement its pattern or range matches.  This parser does "
    "not match them as Junos does, so it cannot tell what the command "
    "changes, and it does not read the text.  Paste the configuration "
    "as the device prints it once the command is committed (`show "
    "configuration | display set`)."
)


def _blockform_tokens(raw: str, *, line_ends: bool = False) -> Iterator[str]:
    """The tokens of hierarchical text: words, quoted strings (with
    their quotes), and ``{`` ``}`` ``;`` each by itself.

    One walk over the characters, comments included, because a
    comment begins only where a token could:

    * ``/* ... */`` wherever a token could begin -- an annotation
      above a statement, ``secret /* SECRET-DATA */;``.  Inside a
      word it is the word's: ``member ge-0/*/*;`` and a group's
      ``<*/*>`` are what a device prints.  A pattern that cut every
      ``/*`` to the next ``*/`` in the text took whole blocks with
      it; and from every ``/*`` that was never closed it read to
      the end of the text, which cost the square of their number.
    * ``#`` to the end of its line, where a STATEMENT could begin:
      ``## Last commit: ...`` above the configuration, ``##
      SECRET-DATA`` after a statement.  A device prints its
      comments there.  After the first word of a statement a ``#``
      is a character of a value (``description #1;``).
    * Inside a quoted string neither is a comment.

    One comment is kept, as the three words ``display set`` prints
    for it: ``/* SECRET-DATA */`` where a value would stand, which is
    what a viewer without the ``secret`` permission is shown
    (``encrypted-password /* SECRET-DATA */;``).  Left out, the
    statement had no value at all, and a user whose hash was hidden
    was read as a user who has none -- an account a target may
    write with no password.  Kept, both forms say the same.

    With *line_ends*, ``_LINE_END`` is given between the tokens of
    one line and those of the next.

    Raises:
        ParseError: a quoted string, or a ``/*`` comment, that is
            never closed.
    """
    for _start, token in _blockform_spans(raw, line_ends=line_ends):
        yield token


def _blockform_spans(raw: str, *, line_ends: bool = False) -> Iterator[tuple[int, str]]:
    """The tokens of :func:`_blockform_tokens`, each with the index in
    *raw* of the character it begins at (the comment kept as three
    words, each at the ``/*``): the one walk both are made by, so that
    where a token stands and what it is are never read two ways.

    Raises:
        ParseError: as :func:`_blockform_tokens`.
    """
    i = 0
    n = len(raw)
    held = False  # the statement being read has a word already
    while i < n:
        ch = raw[i]
        if ch.isspace():
            if line_ends and ch == "\n":
                yield i, _LINE_END
            i += 1
            continue
        if ch in "{};":
            yield i, ch
            held = False
            i += 1
            continue
        if ch == "/" and raw.startswith("/*", i):
            end = raw.find("*/", i + 2)
            if end < 0:
                # Not read as a comment to the end of the text: what
                # follows would be left out with no word said.
                raise ParseError(
                    "juniper_junos: a `/*` comment is opened and "
                    "never closed in block-form input",
                    snippet=raw[i:i + 80],
                )
            if held and raw[i + 2:end].strip() == "SECRET-DATA":
                yield i, "/*"
                yield i, "SECRET-DATA"
                yield i, "*/"
            i = end + 2
            continue
        if ch == "#" and not held:
            end = raw.find("\n", i)
            i = n if end < 0 else end
            continue
        if ch == '"':
            # Quoted string — preserve the quotes for later rendering.
            end = i + 1
            while end < n and raw[end] != '"':
                if raw[end] == "\\" and end + 1 < n:
                    end += 2
                    continue
                end += 1
            if end >= n:
                raise ParseError(
                    "juniper_junos: unterminated quoted string in "
                    "block-form input",
                    snippet=raw[i:i + 80],
                )
            yield i, raw[i:end + 1]
            held = True
            i = end + 1
            continue
        # Bare word: run of non-delim chars.
        end = i
        while end < n and not raw[end].isspace() and raw[end] not in "{};\"":
            end += 1
        yield i, raw[i:end]
        held = True
        i = end


def _looks_like_blockform(raw: str) -> bool:
    """Heuristic: does *raw* look like Junos block-form (hierarchical
    curly-brace) rather than set-form?

    Read a line at a time from the top, comments left out as the
    tokeniser leaves them out, until a line decides:

      * a line whose first brace is ``{`` opens the first block: yes
        -- unless the brace is all there is of it (JSON), or the text
        has no ``;`` anywhere.  The brace need not end the line: no
        device prints a block on one line, but ``load merge
        terminal`` takes one (``system { host-name r1; }``), and a
        text that opened with one was read as set-form, every line of
        it a row and the job "no source constructs were recognized";
      * a line that ends in ``;`` and opens no block is a statement
        of the top level, which a device prints ahead of the first
        block (``version 21.4R3.15;``): stepped over;
      * a line that begins with a set-form verb is set-form, whatever
        it ends in (``set interfaces ge-0/0/1 description b{``); so is
        any other line (a Cisco ``version 17.12`` has no ``;``);
      * a line that begins with a quoted string or a brace is no
        Junos statement (``"key": {``).
    """
    if "{" not in raw or ";" not in raw:
        return False
    # The first token of the line, its last, and the first brace after
    # its first token.
    first = last = brace = ""
    try:
        for token in ticked(_blockform_tokens(raw, line_ends=True)):
            if token != _LINE_END:
                if not first:
                    if token in _SETFORM_WORDS or token[0] in '{}"':
                        return False
                    first = token
                elif not brace and token in ("{", "}"):
                    brace = token
                last = token
            elif first:
                if brace == "{":
                    return True
                if last != ";" or brace:
                    return False
                first = last = ""
    except ParseError:
        # A quote or a comment that never closes, ahead of any block.
        return False
    return brace == "{"


def _tokenise_blockform(raw: str) -> list[str]:
    """Tokenise Junos block-form into a flat list with ``{``, ``}``,
    and ``;`` as standalone tokens.  Quoted strings stay intact, and
    comments are left out (:func:`_blockform_tokens`).  The walk
    looks at the request's deadline as it goes.
    """
    return list(ticked(_blockform_tokens(raw)))


def _tokenise_blockform_numbered(raw: str) -> tuple[list[str], list[int]]:
    """The tokens of :func:`_tokenise_blockform`, and beside them the
    number of the line of *raw* each begins on (from 1).

    Counted from where each token begins, not from the ends of lines
    between tokens: a newline inside a ``/*`` comment or a quoted
    string ends no line between two tokens, and is a line all the same.
    """
    tokens: list[str] = []
    numbers: list[int] = []
    line = 1
    counted_to = 0
    for start, token in ticked(_blockform_spans(raw)):
        line += raw.count("\n", counted_to, start)
        counted_to = start
        tokens.append(token)
        numbers.append(line)
    return tokens, numbers


def _blockform_tokens_and_lines(raw: str, *, numbered: bool) -> tuple[list[str], list[int]]:
    """The tokens of *raw*, and -- when *numbered* -- the number of the
    line each begins on (:func:`_tokenise_blockform_numbered`); with
    no numbers, an empty list."""
    if numbered:
        return _tokenise_blockform_numbered(raw)
    return _tokenise_blockform(raw), []


def _number_the_lines(
    numbers: list[int] | None, out_lines: list[str], token_lines: list[int], start: int,
) -> None:
    """Number the lines of *out_lines* written since the last call by the
    line of the token at *start* (*token_lines*), the first of their
    statement; nothing when no numbers are asked for (*numbers* None)."""
    if numbers is not None and len(out_lines) > len(numbers):
        numbers.extend([token_lines[start]] * (len(out_lines) - len(numbers)))


#: Maximum curly-brace nesting depth accepted by the block-form
#: pre-parser.  Real Junos configs nest only a handful of levels
#: (``interfaces > unit > family > address`` is ~4 deep); 100 is far
#: beyond any legitimate config while capping a hostile ``{{{{…``
#: payload that would otherwise recurse one Python frame per brace and
#: raise an opaque ``RecursionError`` (surfacing as an HTTP 500)
#: instead of a clean ``ParseError``.  The VyOS walker uses an explicit
#: stack and is immune; this guard gives the recursive Junos pre-parser
#: the same bounded-failure behaviour without a rewrite.
_MAX_BLOCK_DEPTH = 100


def _quoted(name: list[str]) -> str:
    """What a refusal quotes of the statement at *name*: its last few
    words, and none after a word that names a secret
    (:func:`..._tier3_detection.shown_words`).  *name* is the path
    and, of a leaf, its first word: what follows that is a value,
    and the sentence of a refusal is shown, and pasted into a bug
    report."""
    return " ".join(shown_words(name)[-4:])


def _leaf_lines(path: list[str], words: list[str]) -> list[str]:
    """The set-form lines of the leaf statement *words* under *path*.

    The whole path is written again for every leaf under it, and
    for every value of a bracketed list: the lines are counted in
    WORDS before any is written.  (A word costs what it costs to
    keep as a token, about seventy bytes, however short it is.)

    Raises:
        LimitExceeded: The set commands written out so far, with
            these, are more words than the limits allow.
    """
    if not words:
        return []
    if words == ["..."]:
        # What ``display max-depth`` prints for the blocks it does
        # not show (``family inet { ... }``).  The block is there;
        # what is in it is not in the text.
        if not path:
            return []
        charge("words", len(path), _quoted(path))
        return ["set " + " ".join(path)]
    # (#7) Expand a bracket value-list into one set-line per value.
    # Block-form writes multi-value leaves as ``key [ v1 v2 … ];``;
    # the set-form equivalent is one ``set <path> key <vi>`` per value.
    # Without this the literal ``[`` / values are ingested as data
    # (``name-server [ 8.8.8.8 1.1.1.1 ]`` → dns_servers == ['[']).
    # A set line's own list is written out the same way
    # (:func:`_set_statements`).
    listed = _bracket_list(words)
    if listed is not None:
        prefix, values, trailing = listed
        # One set command for each value, each with the whole
        # path in front of it.
        charge(
            "words",
            len(values) * (len(path) + len(prefix) + 1 + len(trailing)),
            _quoted(path + prefix[:1]),
        )
        return ["set " + " ".join(path + prefix + [v] + trailing) for v in values]
    # Empty list or bracket-first (no leaf key) — fall through to
    # verbatim emission rather than silently dropping the line.
    charge("words", len(path) + len(words), _quoted(path + words[:1]))
    return ["set " + " ".join(path + words)]


def _blockform_to_setform(raw: str) -> str:
    """Convert Junos block-form config text to set-form: the lines of
    :func:`_blockform_convert`, as one text."""
    out_lines, _left_out = _blockform_convert(raw)
    return "\n".join(out_lines) + ("\n" if out_lines else "")


def _write_leaf(
    out_lines: list[str], path: list[str], words: list[str], elided: list[int] | None,
) -> None:
    """Write the set commands of the leaf *words* under *path* onto
    *out_lines* (:func:`_leaf_lines`), and note in *elided*, where it
    is given, the index of the line that stands for a block ``display
    max-depth`` does not show (``{ ... }``)."""
    if elided is not None and words == ["..."] and path:
        elided.append(len(out_lines))
    out_lines.extend(_leaf_lines(path, words))


def _blockform_convert(
    raw: str, *, numbers: list[int] | None = None,
    elided: list[int] | None = None,
) -> tuple[list[str], dict[tuple[str, ...], tuple[str, tuple[str, ...]]]]:
    """Convert Junos block-form config text to set-form lines.

    Walks the curly-brace hierarchy maintaining a path stack; emits
    ``set <path...> <leaf-value>`` for each leaf statement.  Supports
    apply-groups (both ``apply-groups G;`` and
    ``apply-groups [ G1 G2 ];`` forms).

    The tags ahead of a statement are taken off it.  One that says
    the statement is not in force -- ``inactive:``, or a load file's
    ``delete:`` -- is written as ``display set`` writes a deactivated
    statement: its ``set`` lines, and ``deactivate <path>``, which
    the set-form parser reads and leaves out what is under.

    Args:
        raw: The hierarchical text.
        numbers: An empty list to fill, when given, with the number of
            the line of *raw* (from 1) each line returned comes from:
            the line its statement's first word is on.  A row that
            counts lines names the first by it
            (``_tier3_detection.no_level_row``), so that a line is
            named as the text that was given numbers it.
        elided: An empty list to fill, when given, with the index in
            the lines returned (from 0) of each line that stands for a
            block ``display max-depth`` does not show (``family inet
            { ... }``): the block's bare path, whose statements are not
            in the text.  The set form has no such line of its own --
            a bare ``set <path>`` there is an empty block -- so the
            reader is told which they are.

    Returns:
        The lines, and for each ``deactivate`` line written: its
        path, as the set-form parser will tokenise it, to the kind
        of statement (``"inactive"`` or ``"delete"``) and the words
        to name it by.  A leaf is named by its first word, as
        ``display set`` names one, because what follows is its value
        and a value may be a secret.

    Raises ParseError if braces are unbalanced or the input isn't
    recognisable block-form.  Conversion is grammar-agnostic beyond
    that — the set-form output feeds the normal parser, which
    handles Tier-3 tolerance of unknown paths.
    """
    tokens, token_lines = _blockform_tokens_and_lines(raw, numbered=numbers is not None)
    out_lines: list[str] = []
    left_out: dict[tuple[str, ...], tuple[str, tuple[str, ...]]] = {}
    path_stack: list[str] = []
    pos = 0

    def hold_back(kind: str, words: list[str], leaf: bool) -> bool:
        """Write ``deactivate <path>`` for the statement *words*.
        False when the statement has no word to be named by
        (``inactive: [ a b ];``): nothing is written then."""
        named = words[:words.index("[")] if "[" in words else words
        if not named:
            return False
        # A line of the set form like any other, and its words are
        # kept as a path besides: counted before it is written.
        charge(
            "words", len(path_stack) + len(named),
            _quoted(path_stack + (named[:1] if leaf else named)),
        )
        payload = " ".join(path_stack + named)
        out_lines.append("deactivate " + payload)
        path = tuple(_tokenise_set(payload))
        shown = path
        if leaf:
            shown = tuple(_tokenise_set(" ".join(path_stack + named[:1])))
        left_out[path] = (kind, shown)
        return True

    def parse_block(is_top_level: bool, depth: int = 0) -> None:
        nonlocal pos
        if depth > _MAX_BLOCK_DEPTH:
            raise ParseError(
                "juniper_junos: block-form nesting too deep "
                f"(exceeded {_MAX_BLOCK_DEPTH} levels of `{{`) — refusing "
                "to recurse further",
                snippet=raw[:120],
            )
        while True:
            tick()
            if pos >= len(tokens):
                # EOF inside a nested block is an unbalanced-braces
                # error; at the top level it's the natural end.
                if not is_top_level:
                    raise ParseError(
                        "juniper_junos: unbalanced braces in "
                        "block-form input (EOF inside a nested "
                        "block — missing `}`)",
                        snippet=raw[:120],
                    )
                return
            tok = tokens[pos]
            if tok == "}":
                if is_top_level:
                    # Read as the end of the text, everything after
                    # it was left out with no word said.
                    raise ParseError(
                        "juniper_junos: unbalanced braces in "
                        "block-form input (a `}` closes a block that "
                        "was never opened)",
                        snippet=raw[:120],
                    )
                pos += 1
                return
            # Read a statement: sequence of word tokens up to ; or {.
            start = pos
            words: list[str] = []
            while pos < len(tokens) and tokens[pos] not in ("{", "}", ";"):
                words.append(tokens[pos])
                pos += 1
            # The tags ahead of it, counted and cut once: taken off
            # the front one at a time, a statement of many tags cost
            # the square of their number.
            tags = 0
            kind = ""
            while tags < len(words) and words[tags] in _STATEMENT_TAGS:
                if words[tags] == "delete:":
                    kind = "delete"
                elif words[tags] == "inactive:" and not kind:
                    kind = "inactive"
                tags += 1
            if tags:
                words = words[tags:]
            closer = tokens[pos] if pos < len(tokens) else ""
            if not closer and not is_top_level:
                # EOF.  At the top level this is expected; inside a
                # nested block it means unbalanced braces — raise.
                raise ParseError(
                    "juniper_junos: unbalanced braces in "
                    "block-form input (reached EOF inside a "
                    "nested block)",
                    snippet=raw[:120],
                )
            if closer == "{":
                if kind and not hold_back(kind, words, leaf=False):
                    # ``inactive: {``: read on, the block was in
                    # force under the statement above it.
                    raise ParseError(
                        f"juniper_junos: `{kind}:` ahead of a block "
                        "that has no name in block-form input",
                        snippet=raw[:120],
                    )
                _number_the_lines(numbers, out_lines, token_lines, start)
                # Block: push all words onto the path and recurse.
                pos += 1
                written = len(out_lines)
                path_stack.extend(words)
                parse_block(is_top_level=False, depth=depth + 1)
                if words and len(out_lines) == written:
                    # A block with nothing in it -- an empty
                    # ``prefix-list``, ``{ /* OMITTED */ }``, what
                    # ``| except SECRET-DATA`` leaves of a block -- is
                    # there all the same, and ``display set`` writes
                    # its path.  With no line, a Tier-3 section and a
                    # deactivated block of this kind went unnamed.
                    # (Counted in words like every line written.)
                    charge("words", len(path_stack), _quoted(path_stack))
                    out_lines.append("set " + " ".join(path_stack))
                    _number_the_lines(numbers, out_lines, token_lines, start)
                if words:
                    del path_stack[-len(words):]
                continue
            # A leaf.  Ended by its ``;``; by the ``}`` of its block,
            # where the ``;`` is missing -- the brace then closes that
            # block and no other; or by the end of the text.
            if not kind or hold_back(kind, words, leaf=True):
                _write_leaf(out_lines, path_stack, words, elided)
            _number_the_lines(numbers, out_lines, token_lines, start)
            if closer == ";":
                pos += 1
            elif not closer:
                return

    parse_block(is_top_level=True)
    if path_stack:
        raise ParseError(
            "juniper_junos: unbalanced braces in block-form input "
            f"(path_stack at end: {path_stack})",
            snippet=raw[:120],
        )
    return out_lines, left_out


#: What the SNMPv3 user index reads while a config has no SNMP section.
_NO_V3_USERS: list[Any] = []


class _Found:
    """The records a set-line handler looks for among everything the
    earlier lines made: a user by name, a routing instance by name, a
    static route by destination, next hop and VRF, a VNI by VLAN and
    number, an SNMPv3 user by name -- and, in ``once``, the values of
    the lists of ONE record that a line adds to (an interface's
    addresses, a LAG's members, a VRF's route targets).  And, in
    ``stated``, the name of every interface a line configures: the
    first word of an ``interfaces`` line on the device itself or on
    its unit 0, ``<name>.<N>`` of a line under unit N, a member of an
    interface-range.  And, in ``tagging``, the tagging statement each
    device states (``vlan-tagging`` and the like), by device.

    Each handler runs once per line.  Looking through the whole list
    each time (``next(...)``, ``any(...)``, ``value not in a_list``)
    cost the square of the lines: a few thousand static routes took
    seconds, and the text is whatever was pasted.  One of these is
    made per parse and handed down; a handler called by itself makes
    its own.
    """

    def __init__(self, intent: CanonicalIntent) -> None:
        self.users = GrowingIndex(lambda: intent.local_users, lambda user: user.name)
        self.instances = GrowingIndex(lambda: intent.routing_instances, lambda ri: ri.name)
        self.routes = GrowingIndex(
            lambda: intent.static_routes,
            lambda route: (route.destination, route.gateway, route.vrf),
        )
        self.vnis = GrowingIndex(lambda: intent.vxlan_vnis, lambda vx: (vx.vlan_id, vx.vni))
        self.v3_users = GrowingIndex(
            lambda: intent.snmp.v3_users if intent.snmp is not None else _NO_V3_USERS,
            lambda user: user.name,
        )
        self.once = Uniques()
        # The IPv6 addresses the device makes itself.
        self.made = MadeAddresses()
        self.stated: set[str] = set()
        self.tagging: dict[str, str] = {}
        # Which reading of the lines this is: one for each applied
        # group, the last applied first, and the top level's own last.
        self.round = 0
        #: Whether an ``apply-groups`` group states the line being read.
        self.in_a_group = False
        # Each device that states an ``encapsulation`` of its own, in
        # the order read (:func:`_encapsulation_row`).
        self.encapsulated: dict[str, None] = {}
        # Each port whose ``802.3ad`` states something other than its
        # bundle's name (``primary``, ``backup``, ``lacp ...``); each
        # port that names a ``redundant-parent``; each device that
        # states ``redundant-ether-options`` -- in the order read
        # (:func:`_bundle_rows`).
        self.bundle_options: dict[str, None] = {}
        self.redundant_parent: dict[str, None] = {}
        self.redundant_ether: dict[str, None] = {}
        # Each ``tunnel`` statement of a unit the tree has no form for,
        # by what it is, with the interfaces that state it, in the
        # order read (:func:`_tunnel_rows`).
        self.tunnel_unread: dict[str, dict[str, None]] = {}
        # By family, the options of a DHCP client the tree has no form
        # for, and the interfaces that state one, each in the order
        # read (:func:`_client_option_rows`).
        self.client_options: dict[str, tuple[dict[str, None], dict[str, None]]] = {}
        # Each kind of ``vrrp-group`` and ``vrrp-inet6-group``
        # statement not read, with the groups that state it, in the
        # order read (:func:`_vrrp6_rows`).
        self.vrrp6_unread: dict[str, dict[str, None]] = {}
        # Whether the config states ``protocols vrrp version-3``.
        self.vrrp_version_3 = False
        # The SNMP communities, with what each statement of each says
        # (:func:`_apply_snmp`); read after the last line.
        self.communities = Communities(default=False)
        # Each community's ``clients`` entries that grant, as networks,
        # and the communities whose list is closed; made into lists
        # after the last line (:func:`_community_clients`).
        self.community_granted: dict[str, set[_Network]] = {}
        self.community_closed: set[str] = set()
        # The v1 / v2c trap hosts of each trap group, by the group's
        # name, and the groups that send their traps to a port other
        # than 162, in a routing instance or for a logical system; a
        # group's lines come in any order, so its hosts are left out
        # after the last line (:func:`_trap_hosts_of_the_global_table`).
        self.trap_group_hosts: dict[str, list[CanonicalSNMPTrapHost]] = {}
        self.trap_groups_elsewhere: set[str] = set()
        # A VLAN's description, by the VLAN's name: a set-form config
        # may state it ahead of ``vlan-id``, so the record it belongs
        # to may not be made yet when the line is read.
        self.vlan_descriptions: dict[str, str] = {}
        # The VNIs stated ahead of their VLAN's ``vlan-id``, by the
        # VLAN's name, for the same reason.
        self.vnis_of_no_vlan_yet: dict[str, dict[int, None]] = {}
        # Every name a ``vlans`` line is under, in the order read, and
        # those one of them gives a number
        # (:func:`_vlans_of_no_number_row`).
        self.vlans_named: dict[str, None] = {}
        self.vlans_numbered: dict[str, int] = {}
        # By a VLAN's name, the logical interface its ``l3-interface``
        # names (:func:`_units_by_their_vlans_number`).
        self.l3_interfaces: dict[str, str] = {}
        # The static routes the tree has no form for, by kind, each
        # once by VRF, destination and (for a next hop left out by
        # its preference) its address
        # (:func:`_static_routes_not_held_rows`).
        self.routes_not_held: dict[str, set[tuple[str, str, str]]] = {
            kind: set() for kind in (
                *_STATIC_ROUTE_KINDS_NOT_HELD.values(),
                "qualified-next-hop", "preference", "no-hop-read", "path-beside",
            )
        }
        # Every static route a line states, by VRF and destination, and
        # each next hop of one that is a label-switched path, by its
        # name as well (:func:`_count_routes_with_no_next_hop`).
        self.stated_routes: set[tuple[str, str]] = set()
        self.path_hops: set[tuple[str, str, str]] = set()
        # What the lines state of a route's preference: the route's
        # own, by VRF and destination; a static block's
        # ``defaults``, by VRF and family; and each qualified next
        # hop, by VRF, destination and address, as [its own
        # preference or None, whether it states a metric of its own]
        # (:func:`_resolve_static_preferences`).
        self.route_preferences: dict[tuple[str, str], int] = {}
        self.static_defaults: dict[tuple[str, str], int] = {}
        self.qualified: dict[tuple[str, str, str], list] = {}
        # The static routes of a ``rib`` other than the main tables,
        # each once by VRF, table and destination
        # (:func:`_apply_rib_static_route`).
        self.routes_of_other_tables: set[tuple[str, str, str]] = set()
        # The servers a line puts in a routing instance, by kind
        # (``name-server``, ``ntp``, ``syslog``), and whether the
        # ``syslog`` level names one of its own, which every host
        # that names none is reached in
        # (:func:`_servers_of_the_global_table`).
        self.servers_in_an_instance: dict[str, set[str]] = {
            "name-server": set(), "ntp": set(), "syslog": set(),
        }
        self.syslog_in_an_instance = False
        # Whether the last ``system time-zone`` line states a zone in a
        # form that is not read (:func:`_apply_system`).
        self.zone_unread = False
        # ``system processes snmp disable``: the SNMP process is off.
        self.snmp_off = False
        # ``system management-instance``: the management port is in a
        # routing instance of its own (:mod:`.management_instance`).
        self.management_instance = False
        # The statements that make SNMPv3 trap hosts; read after the
        # last line, when every user's group is known
        # (:class:`~.snmp_notify.V3Notifications`).
        self.notifications = V3Notifications()
        # The views each group's VACM access entries name, and what each
        # view holds: a user whose group restricts it is left out after
        # the last line (:class:`~.._helpers.V3Groups`).
        self.v3_groups = V3Groups()
        # What the statements of a logical system and of a tenant say of
        # interfaces (:class:`~.systems.SystemsOfTheirOwn`).
        self.systems = SystemsOfTheirOwn()
        # The bridge domains and the interfaces each connects
        # (:class:`~.bridge_domains.BridgeDomains`).
        self.bridge_domains = BridgeDomains()


#: The first words of a statement that this parser knows as a top-level
#: statement of a Junos configuration: those of the table of top-level
#: statements in Juniper's "CLI Configuration Mode Overview", with
#: ``apply-groups``, those the committed Junos inputs hold besides
#: (``multi-chassis``, ``poe``, ``switch-options``, ``version``,
#: ``virtual-chassis``, ``vlans``), ``bridge-domains``, which Juniper's
#: MX examples write at ``[edit]``, and the two levels that hold a
#: router of its own (``logical-systems``, ``tenants``:
#: :mod:`.systems`).  A statement that begins with any
#: other word is counted, in one row that shows nothing of its text
#: (``_tier3_detection.no_level_row``), and never named: named after a
#: word of the text, any text whose lines begin ``set`` would have rows
#: that say it was a config.
_TOP_LEVELS: frozenset[str] = frozenset({
    "access", "accounting-options", "apply-groups", "chassis", "class-of-service",
    "firewall", "forwarding-options", "groups", "interfaces", "policy-options",
    "protocols", "routing-instances", "routing-options", "security", "snmp", "system",
    "multi-chassis", "poe", "switch-options", "version", "virtual-chassis", "vlans",
    "logical-systems", "tenants", "bridge-domains",
})

#: The levels whose next word is a name the operator chose, and what
#: a path has in the name's place, in the tables and in a row.
_NAMED_LEVELS = frozenset({
    "routing-instances", "vlans", "logical-systems", "tenants", "bridge-domains",
})
_A_NAME = "<name>"

#: The paths of the statements a reader of this parser takes, with
#: everything under them: :func:`_dispatch_set` and the handlers it
#: calls, word for word (``version`` is read from the text,
#: :func:`_extract_version`; ``groups`` and ``apply-groups`` by
#: :func:`read_intent` itself).  What such a reader then leaves out of
#: a statement under the path is asked of :mod:`.unread_below`.
_READ: frozenset[tuple[str, ...]] = frozenset({
    ("version",), ("groups",), ("apply-groups",),
    ("interfaces",),
    ("vlans", _A_NAME, "vlan-id"), ("vlans", _A_NAME, "description"),
    ("vlans", _A_NAME, "l3-interface"), ("vlans", _A_NAME, "vxlan", "vni"),
    ("routing-instances", _A_NAME, "instance-type"),
    ("routing-instances", _A_NAME, "route-distinguisher"),
    ("routing-instances", _A_NAME, "description"),
    ("routing-instances", _A_NAME, "vrf-target"),
    ("routing-instances", _A_NAME, "interface"),
    ("routing-instances", _A_NAME, "routing-options", "static", "route"),
    ("routing-instances", _A_NAME, "routing-options", "static", "defaults"),
    ("routing-instances", _A_NAME, "routing-options", "rib"),
    ("routing-instances", _A_NAME, "protocols", "evpn", "ip-prefix-routes", "vni"),
    ("system", "host-name"), ("system", "time-zone"),
    ("system", "domain-name"), ("system", "name-server"),
    ("system", "management-instance"),
    ("system", "services", "dhcp-local-server"), ("system", "services", "dhcp"),
    ("system", "ntp", "server"),
    ("system", "syslog", "host"), ("system", "syslog", "routing-instance"),
    ("system", "login", "user"),
    ("access", "address-assignment", "pool"),
    ("routing-options", "static", "route"), ("routing-options", "static", "defaults"),
    ("routing-options", "rib"),
    ("snmp", "community"), ("snmp", "location"), ("snmp", "contact"), ("snmp", "trap-group"),
    ("snmp", "v3", "usm", "local-engine"), ("snmp", "v3", "vacm", "security-to-group"),
    ("switch-options", "vtep-source-interface"), ("switch-options", "vxlan-port"),
    ("protocols", "vrrp", "version-3"),
    # Not translated, and in a row of its own (:mod:`.systems`).
    ("logical-systems", _A_NAME, "interfaces"), ("tenants", _A_NAME, "interfaces"),
})

#: The paths of the levels a reader takes some of the statements of:
#: those under :data:`_READ` and no others.
_READ_IN_PART: frozenset[tuple[str, ...]] = frozenset({
    ("vlans",), ("vlans", _A_NAME), ("vlans", _A_NAME, "vxlan"),
    ("routing-instances",), ("routing-instances", _A_NAME),
    ("routing-instances", _A_NAME, "routing-options"),
    ("routing-instances", _A_NAME, "routing-options", "static"),
    ("routing-instances", _A_NAME, "protocols"),
    ("routing-instances", _A_NAME, "protocols", "evpn"),
    ("routing-instances", _A_NAME, "protocols", "evpn", "ip-prefix-routes"),
    ("system",), ("system", "services"), ("system", "ntp"), ("system", "syslog"),
    ("system", "login"),
    ("access",), ("access", "address-assignment"),
    ("routing-options",), ("routing-options", "static"),
    ("snmp",), ("snmp", "v3"), ("snmp", "v3", "usm"), ("snmp", "v3", "vacm"),
    ("switch-options",),
    ("protocols",), ("protocols", "vrrp"),
    ("logical-systems",), ("logical-systems", _A_NAME), ("tenants",), ("tenants", _A_NAME),
})

#: The levels read in part whose line with nothing under it is still a
#: row: ``protocols`` and ``protocols vrrp``, read for one statement
#: (``vrrp version-3``) and no other.  ``display max-depth`` prints
#: ``protocols { ... }`` for a block it does not show, which is a bare
#: ``set protocols`` in set form, and the statements of that block are
#: not in the text: no reader takes them.  Before ``version-3`` was
#: read, such a line was a row, and it still is.  (A bare line of
#: another level read in part says nothing: in a set form it is an
#: empty block.  A block ``display max-depth`` does not show is a row
#: wherever it is, told apart by the converter: :func:`_elided_path`.)
_SAID_WHEN_BARE: frozenset[tuple[str, ...]] = frozenset({
    ("protocols",), ("protocols", "vrrp"),
})


#: What the row of ``snmp interface`` says beside its words: Juniper,
#: ``interface`` (SNMP), "Configure the interfaces on which SNMP requests
#: can be accepted".
_ANSWERED_ON_SOME_INTERFACES = {
    "set snmp interface": (
        "the source answers SNMP on the interfaces it names only, and the "
        "output on every one: limit SNMP on the target to the same "
        "interfaces, or to the hosts that may ask"
    ),
}


def _elided_path(tokens: list[str]) -> tuple[str, ...]:
    """What a row names of a block ``display max-depth`` does not show
    (``name { ... }``) at the path *tokens*, a path a reader takes in
    whole or in part: the path down to the deepest level of
    :data:`_READ` and :data:`_READ_IN_PART`, the name of a VLAN or a
    routing instance standing as ``<name>``.  Never a word below that
    level: it may be a name an operator chose, or a secret -- an SNMP
    community's name is both, and has a keyword's shape.  So two
    interfaces whose units are not shown are one row, ``set
    interfaces``."""
    if tokens[0] in _NAMED_LEVELS and len(tokens) > 1:
        tokens = [tokens[0], _A_NAME, *tokens[2:]]
    depth = 1
    while depth < len(tokens) and (
        tuple(tokens[:depth + 1]) in _READ or tuple(tokens[:depth + 1]) in _READ_IN_PART
    ):
        depth += 1
    return tuple(tokens[:depth])



def _what_no_reader_takes(tokens: list[str]) -> tuple[str, ...] | None:
    """What a row of ``dropped_tier3_sections`` names of the statement
    *tokens* -- its words, at the top of the config or under a group's
    name -- when no reader of this parser takes it.

    The path is walked down the levels a reader takes in part
    (:data:`_READ_IN_PART`) to the first word that is not one of them:
    a statement under :data:`_READ` is read, and a line that ends at
    such a level says nothing (but at a level of
    :data:`_SAID_WHEN_BARE`).  Otherwise the row is the
    path to that word (``system services ssh``), and a top-level
    statement no reader takes at all is named by its next word as well
    (``protocols bgp``, ``chassis aggregated-devices``), a keyword in
    the grammar -- never a name or a value after it.  A word that is
    not a keyword's shape (:data:`_A_KEYWORD_RE`) is not shown, and
    the path stops above it.  The name of a VLAN or of a routing
    instance is a word an operator chose, and stands in the path as
    ``<name>`` (:data:`_NAMED_LEVELS`): one row says what forty
    instances state.  An ``apply-groups`` under such a level names no
    VLAN and no instance (:func:`_applied_below`), and is not judged
    here.

    Returns:
        None when a reader takes the statement; an empty tuple when its
        first word is no top-level statement this parser knows
        (:data:`_TOP_LEVELS`), which is counted and not named; or the
        path a row names.
    """
    if tokens[0] not in _TOP_LEVELS:
        return ()
    if tokens == ["system", "processes", "snmp", "disable"]:
        # Read (:func:`_apply_system`); every other statement of
        # ``system processes`` is one row, which names the level.
        return None
    if tokens[0] in _NAMED_LEVELS and len(tokens) > 1:
        if _applied_below(tokens) is not None:
            return None
        tokens = [tokens[0], _A_NAME, *tokens[2:]]
        if tokens[2:4] == ["vrf-target", "auto"] and len(tokens) > 4:
            # ``auto`` is read by itself, not with an ``import-as``.
            return tuple(tokens[:4])
    # Walked as deep as the tables go, which is a few words.
    depth = 1
    while depth <= len(tokens):
        path = tuple(tokens[:depth])
        if path in _READ:
            return None
        if path not in _READ_IN_PART:
            break
        depth += 1
    else:
        # A level read in part, with nothing under it (``set system``):
        # nothing to say, but for :data:`_SAID_WHEN_BARE`.
        return tuple(tokens) if tuple(tokens) in _SAID_WHEN_BARE else None
    if depth > 1:
        shown = depth if _A_KEYWORD_RE.fullmatch(tokens[depth - 1]) else depth - 1
        return tuple(tokens[:shown])
    if len(tokens) > 1 and _A_KEYWORD_RE.fullmatch(tokens[1]):
        return tuple(tokens[:2])
    return tuple(tokens[:1])


#: How the stripped line of a set-form text that is a statement, or a
#: comment, begins.  Any other line that is not empty is in no
#: hierarchy level (``activate``, ``deactivate`` and ``delete`` are
#: read apart, the last by :class:`_Deletes`).  A ``protect`` or
#: ``unprotect`` line, which ``display set`` prints for a
#: statement that is protected from editing, and which says nothing of
#: what the device does.
_A_STATEMENT_OR_A_COMMENT = ("set ", "delete ", "protect ", "unprotect ", "#")


def _count_line(counted: list[int], shown: int, lines: int = 1) -> None:
    """Add *lines* lines to *counted* -- their count, and the number of
    the first -- the first of them line *shown*."""
    if lines <= 0:
        return
    counted[1] = shown if not counted[0] else min(counted[1], shown)
    counted[0] += lines


def _numbers_of_lines(set_lines: list[str], numbers: list[int]) -> list[int]:
    """The number of the line of the hierarchical text that each line of
    the set form made of *set_lines* comes from (*numbers*, one a set
    line), as the parser cuts that set form into lines
    (``str.splitlines``): a quoted value with a line break in it makes
    a set line two lines of the set form, both from its statement."""
    out: list[int] = []
    for line, number in zip(ticked(set_lines), numbers, strict=True):
        out.extend([number] * len((line + "\n").splitlines()))
    return out


def _dispatch_set(
    tokens: list[str],
    intent: CanonicalIntent,
    iface_state: dict[str, dict[str, Any]],
    range_state: dict[str, dict[str, Any]] | None = None,
    lag_state: dict[str, dict[str, Any]] | None = None,
    irb_state: dict[int, dict[str, Any]] | None = None,
    dhcp_pool_state: dict[str, dict[str, Any]] | None = None,
    server_groups: ServerGroups | None = None,
    vlan_by_id: dict[int, CanonicalVlan] | None = None,
    vlan_by_name: dict[str, CanonicalVlan] | None = None,
    found: _Found | None = None,
) -> None:
    """Apply one set-line's token list to *intent*.

    Dispatches on the first 1-3 tokens to find the applier.  Unknown
    paths no-op here; :func:`read_intent` gives each a row
    (:func:`_what_no_reader_takes`, whose tables are this function's
    and its handlers', word for word).

    ``set groups`` and ``set apply-groups`` are NOT handled here —
    the parse() two-pass structure (GAP 8) intercepts those at the
    file-line level and replays group content through this dispatcher
    with the group-name token stripped.

    ``range_state`` is the interface-range accumulator (optional —
    callers in isolated tests may omit it).  ``lag_state`` /
    ``irb_state`` cover the Phase 4 rank-4 surfaces (LAG ae<N> +
    IRB SVI L3); also optional for legacy callers.

    ``dhcp_pool_state`` / ``server_groups`` cover the Cluster
    E.1-B DHCP-server surfaces (modern + legacy grammars).  Both
    optional for legacy callers.

    ``found`` is the per-parse lookup of records by key
    (:class:`_Found`); optional for the same callers.

    An ``apply-groups`` or ``apply-groups-except`` below the top is no
    statement of the level it is at (:func:`_applied_below`), and makes
    nothing: read as one, ``interfaces apply-groups G`` was an
    interface called ``apply-groups``.
    """
    if not tokens or _applied_below(tokens) is not None:
        return
    head = tokens[0]
    if found is not None:
        found.bridge_domains.read(tokens)
    if head == "system":
        _apply_system(tokens[1:], intent, dhcp_pool_state, server_groups, found)
    elif head == "access":
        # Cluster E.1-B: ``set access address-assignment pool <P>
        # family inet ...`` (modern form DHCP server pool grammar).
        apply_access(tokens[1:], dhcp_pool_state, found)
    elif head == "interfaces":
        _apply_interfaces(
            tokens[1:], iface_state, range_state, lag_state, irb_state, found,
        )
    elif head == "vlans":
        _apply_vlans(tokens[1:], intent, irb_state, vlan_by_id, vlan_by_name, found)
    elif head == "routing-options":
        _apply_routing_options(tokens[1:], intent, found)
    elif head == "snmp":
        _apply_snmp(tokens[1:], intent, found)
    elif head == "routing-instances":
        # GAP 6: ``set routing-instances <name> ...`` populates
        # CanonicalRoutingInstance + per-interface VRF membership.
        _apply_routing_instances(tokens[1:], intent, found)
    elif head == "switch-options":
        # GAP-EVPN-2: ``set switch-options vtep-source-interface <NAME>``
        # and ``set switch-options vxlan-port <N>`` are switch-level
        # globals that apply to every CanonicalVxlan record.  Capture
        # into intent-level scratch state on the intent so the post-
        # pass can stamp them onto records (which may have been
        # appended by ``set vlans <NAME> vxlan vni <N>`` either before
        # or after these lines).
        _apply_switch_options(tokens[1:], intent)
    elif (
        head == "protocols" and tokens[1:] == ["vrrp", "version-3"]
        and found is not None
    ):
        # Every VRRP group of the device runs version 3 (Juniper: it
        # "can be configured only at the [edit protocols vrrp]
        # hierarchy level").
        found.vrrp_version_3 = True
    elif head in SYSTEMS and found is not None:
        found.systems.read(tokens)
    # All other top-level paths (firewall / policy-options / security /
    # forwarding-options / chassis / services), and the rest of
    # protocols, are not read; each has a row (:data:`_READ`,
    # :data:`_READ_IN_PART`).


def _apply_system(
    tokens: list[str],
    intent: CanonicalIntent,
    dhcp_pool_state: dict[str, dict[str, Any]] | None = None,
    server_groups: ServerGroups | None = None,
    found: _Found | None = None,
) -> None:
    if not tokens:
        return
    if found is None:
        found = _Found(intent)
    if tokens[0] == "host-name" and len(tokens) >= 2:
        intent.hostname = tokens[1]
        return
    if tokens == ["processes", "snmp", "disable"]:
        # "Disabling SNMP on a QFX Series" (Juniper, Junos 13.2): the
        # SNMP process does not run, whatever ``snmp`` states.
        found.snmp_off = True
        return
    if tokens == ["management-instance"]:
        found.management_instance = True
        return
    if tokens[0] == "time-zone" and len(tokens) >= 2:
        # ``set system time-zone <name>``: a name of the tz database, or
        # GMT and an offset; an abbreviation (``PDT``) is not read
        # (:mod:`netcanon.migration._time_zones`).  The last line wins,
        # as on the device.
        zone = junos_zone(tokens[1])
        intent.timezone = zone or ""
        found.zone_unread = zone is None
        return
    # Cluster E.1-B: ``set system services dhcp-local-server group <G>
    # interface <iface>`` (modern grammar — group binding) and the
    # legacy ``set system services dhcp pool <network> ...`` form.
    if (
        tokens[0] == "services"
        and len(tokens) >= 2
        and tokens[1] in ("dhcp-local-server", "dhcp")
    ):
        apply_system_services_dhcp(
            tokens[1:], dhcp_pool_state, server_groups, found,
        )
        return
    # GAP 8: richer system-scalar inheritance exercised primarily via
    # apply-groups on the ksator fixtures.  These stanzas also appear
    # at top level on some configs.
    if tokens[0] == "domain-name" and len(tokens) >= 2:
        intent.domain = tokens[1]
        return
    if tokens[0] == "name-server" and len(tokens) >= 2:
        # ``set system name-server <ip>`` — additive; deduped once at the end
        # of parse_intent (O(1) append here vs an O(N^2) per-line ``not in``
        # scan — perf review P2).  ``routing-instance <name>`` after it
        # puts the server in that instance
        # (:func:`_servers_of_the_global_table`).
        intent.dns_servers.append(tokens[1])
        if "routing-instance" in tokens[2:]:
            found.servers_in_an_instance["name-server"].add(tokens[1])
        return
    if (
        tokens[0] == "ntp"
        and len(tokens) >= 3
        and tokens[1] == "server"
    ):
        # ``set system ntp server <ip> [prefer]`` — additive; ignore
        # trailing ``prefer`` / ``key`` / ``version`` options.  Deduped once
        # at the end of parse_intent (perf review P2).  A
        # ``routing-instance <name>`` puts the server in that instance.
        intent.ntp_servers.append(tokens[2])
        if "routing-instance" in tokens[3:]:
            found.servers_in_an_instance["ntp"].add(tokens[2])
        return
    if (
        tokens[0] == "syslog"
        and len(tokens) >= 3
        and tokens[1] == "host"
    ):
        # ``set system syslog host <ip> [any ...]`` — additive; deduped once
        # at the end of parse_intent (perf review P2).  A
        # ``routing-instance <name>`` puts the host in that instance.
        intent.syslog_servers.append(tokens[2])
        if "routing-instance" in tokens[3:]:
            found.servers_in_an_instance["syslog"].add(tokens[2])
        return
    if tokens[:2] == ["syslog", "routing-instance"]:
        # ``set system syslog routing-instance <name>``: every host that
        # names no instance of its own is reached in this one.
        found.syslog_in_an_instance = True
        return
    if tokens[0] == "login" and len(tokens) >= 3 and tokens[1] == "class":
        # ``set system login class <name> ...`` defines a class: its
        # name is kept, once at the end of parse_intent, and what it
        # grants stays a Tier-3 row (``CanonicalIntent.roles_defined``).
        intent.roles_defined.append(tokens[2])
        return
    if tokens[0] == "login" and len(tokens) >= 3 and tokens[1] == "user":
        # ``set system login user <name> class <class>``
        # ``set system login user <name> authentication encrypted-password "<hash>"``
        user_name = tokens[2]
        # Find (or create) the user in intent.local_users.
        existing = (found or _Found(intent)).users.get(user_name)
        if existing is None:
            existing = CanonicalLocalUser(name=user_name, privilege_level=1)
            intent.local_users.append(existing)
        if len(tokens) >= 5 and tokens[3] == "class":
            # A user is in one class, the last one set; the level is
            # that class's.  Junos ``super-user`` ≈ privilege 15, any
            # other (``read-only``) ≈ 1.  Up to 0.8.1 a later class left
            # the level an earlier ``super-user`` had given.
            existing.role = tokens[4]
            existing.privilege_level = (
                15 if tokens[4] in ("super-user", "superuser") else 1
            )
        elif (
            len(tokens) >= 6
            and tokens[3] == "authentication"
            and tokens[4] == "encrypted-password"
        ):
            # Store hash with vendor tag for future render.
            existing.hashed_password = f"junos:{tokens[5]}"


#: The statements of a unit that say which tags it matches (Juniper,
#: "Binding VLAN IDs to Logical Interfaces": ``vlan-id``,
#: ``vlan-tags``, ``vlan-id-range``, ``vlan-id-list``).
_UNIT_TAG_STATEMENTS: frozenset[str] = frozenset({
    "vlan-id", "vlan-tags", "vlan-id-range", "vlan-id-list",
})


def _a_vlan_tags_value(word: str) -> int | None:
    """A ``vlan-tags`` value as an 802.1Q tag: ``<vlan-id>``, or
    ``<tpid>.<vlan-id>`` with the 802.1Q TPID ``0x8100`` (the TPID
    "set to a value of 0x8100 in order to identify the frame as an IEEE
    802.1Q-tagged frame", Juniper's ``vlan-tags``).  Another TPID is
    not an 802.1Q tag, and the tree has no form for it."""
    tpid, dot, vid = word.rpartition(".")
    if dot and tpid.lower() != "0x8100":
        return None
    return a_tag(vid)


def _tags_of_unit(statements: list[list[str]]) -> Tags | str:
    """The tags a unit's tag statements state, read whole; else the
    statement that is not, for the unit's row.

    ``vlan-id <tag>`` is a unit of one tag and ``vlan-tags outer <tag>
    inner <tag>`` one of two (the TPID ``0x8100`` may be written
    before a tag).  ``vlan-tags`` given an ``inner-range`` or an
    ``inner-list``, or another TPID, and ``vlan-id-range`` /
    ``vlan-id-list``, match more than the tree can say, and a unit
    with both forms, or an inner tag and no outer one, is not one
    unit Junos takes.  Each such unit is left out -- written with
    fewer tags than it matches it is another unit -- and its row says
    the statement.

    Args:
        statements: Each tag statement of the unit, as its words from
            the statement's own keyword on, in the order met.
    """
    outer: int | None = None
    inner: int | None = None
    forms: set[str] = set()
    for words in ticked(statements):
        forms.add(words[0])
        if words[0] == "vlan-id" and len(words) == 2:
            vid = a_tag(words[1])
            if vid is not None:
                outer = vid
                continue
        elif words[0] == "vlan-tags" and len(words) in (3, 5):
            keys, values = words[1::2], words[2::2]
            read = [_a_vlan_tags_value(v) for v in values]
            if (
                len(set(keys)) == len(keys)
                and set(keys) <= {"outer", "inner"}
                and None not in read
            ):
                for key, vid in zip(keys, read, strict=True):
                    if key == "outer":
                        outer = vid
                    else:
                        inner = vid
                continue
        return " ".join(words)
    if len(forms) > 1 or outer is None:
        return "; ".join(" ".join(words) for words in statements[:2])
    return (outer, inner)


def _apply_interfaces(  # noqa: C901
    tokens: list[str],
    iface_state: dict[str, dict[str, Any]],
    range_state: dict[str, dict[str, Any]] | None = None,
    lag_state: dict[str, dict[str, Any]] | None = None,
    irb_state: dict[int, dict[str, Any]] | None = None,
    found: _Found | None = None,
    *,
    unit_0_only: bool = False,
) -> None:
    """Parse ``interfaces <name> ...`` variants.

    Special case: ``interfaces interface-range <rname> ...`` routes to
    the structural-collapse accumulator so shared attrs apply to each
    member interface at materialisation time.

    Phase 4 rank-4 additions (when *lag_state* / *irb_state* are
    provided):

    * ``interfaces ae<N> aggregated-ether-options lacp <mode>`` —
      captured into *lag_state* under the ae-name; the materialiser
      turns it into a :class:`CanonicalLAG` record.
    * ``interfaces <member> <container> 802.3ad ae<N>`` — sets the
      member's ``lag_member_of`` and registers the member with
      *lag_state*; the container is ``ether-options``,
      ``gigether-options`` or ``fastether-options``.  Another word
      after ``802.3ad`` (``primary``, ``backup``, ``lacp ...``), a
      ``redundant-parent`` and a reth's ``redundant-ether-options``
      are said (:func:`_bundle_rows`), with *found*.
    * ``interfaces <name> unit 0 family ethernet-switching ...`` —
      switchport semantics (interface-mode + vlan members).
    * ``interfaces <name> native-vlan-id <vid>`` — trunk native VLAN.
    * ``interfaces irb unit <vid> family inet address <ip>/<prefix>`` —
      VLAN SVI L3 address; captured into *irb_state* keyed by vid.

    ``found`` is the per-parse lookup (:class:`_Found`); its ``once``
    appends a value to a list of one record unless the list has it,
    and its ``stated`` is given the name of the interface the line
    configures -- the first word for a line on the device itself or
    on its unit 0, ``<name>.<N>`` for a line under unit N -- whether
    or not anything below reads the line.  A caller that has none
    may leave it out.

    A line under unit 0 configures the device's own record, and is
    read a second time, with *unit_0_only*, into a bucket of the
    unit's own (``_UNIT_0`` in the device's state); a line on the
    device itself puts its description, and that it is disabled,
    apart as well (``_OWN``).  A unit 0 that carries a tag is made a
    record of its own from them (:func:`_tagged_units_0`).
    """
    if not tokens:
        return
    # Interface-range special case: ``interfaces interface-range
    # <rname> ...`` declares shared config across multiple members.
    if (
        tokens[0] == "interface-range"
        and len(tokens) >= 2
        and range_state is not None
    ):
        _apply_interface_range(tokens[1:], range_state, found)
        return
    once = found.once if found is not None else Uniques()
    stated = found.stated if found is not None else set()
    name = tokens[0]
    state = iface_state.setdefault(name, {})
    if len(tokens) < 2 or tokens[1] != "unit":
        # A line on the device itself.  (A line under a unit says
        # which interface it configures where the unit is read.)
        stated.add(name)

    if len(tokens) < 2:
        # bare ``set interfaces <name>`` — unusual but valid, ensures
        # the interface exists.
        return

    second = tokens[1]

    # ``interfaces <name> disable``
    if second == "disable":
        state["enabled"] = False
        state.setdefault(_OWN, {})["enabled"] = False
        return

    # ``interfaces <name> description "<desc>"``
    if second == "description" and len(tokens) >= 3:
        state["description"] = tokens[2]
        state.setdefault(_OWN, {})["description"] = tokens[2]
        return

    # ``interfaces <name> vlan-tagging`` (``stacked-vlan-tagging``,
    # ``flexible-vlan-tagging``): how many tags the device's frames
    # carry, which its media MTU counts (:func:`_tags_of_devices`).
    if second in TAGGING_STATEMENT_TAGS and len(tokens) == 2:
        if found is not None:
            found.tagging[name] = second
        return

    # ``interfaces <name> encapsulation <type>``: the device's own
    # encapsulation (``flexible-ethernet-services``, ``ethernet-ccc``,
    # ``ethernet-bridge`` and the like), which the tree has no form
    # for: said (:func:`_encapsulation_row`).
    if second == "encapsulation" and len(tokens) >= 3:
        if found is not None:
            found.encapsulated[name] = None
        return

    # ``interfaces <name> mtu <N>`` — shared attribute the
    # structural-collapse render auto-detects.
    if second == "mtu" and len(tokens) >= 3:
        try:
            state["mtu"] = int(tokens[2])
        except ValueError:
            pass
        return

    # --- Phase 4 rank-4: LAG ae<N> aggregated-ether-options ---
    if (
        second == "aggregated-ether-options"
        and len(tokens) >= 4
        and tokens[2] == "lacp"
        and lag_state is not None
    ):
        ae_name = name
        mode = tokens[3]
        entry = lag_state.setdefault(ae_name, {"members": [], "mode": "static"})
        # Only an explicit ``lacp active`` / ``lacp passive`` sets the mode.
        # Other ``aggregated-ether-options lacp <sub>`` lines — notably
        # ``lacp periodic <interval>`` — do NOT enable/disable LACP and must
        # NOT clobber an already-seen ``passive`` (nor promote a static bundle
        # to active).  The prior code coerced ``periodic`` → ``active`` and
        # overwrote, corrupting a real ``lacp passive`` that preceded it.
        if mode in ("active", "passive"):
            entry["mode"] = mode
        return

    # --- A port's bundle: ``<container> 802.3ad ae<N>`` ---
    #
    # Juniper documents the statement under ``ether-options`` on EX
    # switches and under ``gigether-options`` / ``fastether-options``
    # on routers (``802.3ad``, the EX Series and the routing pages).
    # Only the router form went unread, and the bundle came out with
    # no member on every target in a job that said ``completed``.
    # The statement also takes ``primary`` / ``backup`` (link
    # protection) and a member's own ``lacp`` block: the word after
    # ``802.3ad`` is a bundle's name only where it IS one (an ``ae<N>``,
    # no unit).  Taken whatever it was, ``802.3ad lacp force-up`` made
    # a bundle called ``lacp`` and moved the port into it.
    if (
        second in _MEMBER_OPTIONS
        and len(tokens) >= 3
        and tokens[2] == "802.3ad"
        and lag_state is not None
    ):
        ae_name = tokens[3] if len(tokens) >= 4 else ""
        if not _is_a_bundles_name(ae_name):
            if found is not None:
                found.bundle_options[name] = None
            return
        if len(tokens) > 4 and found is not None:
            # ``802.3ad ae1 primary`` typed on one line.
            found.bundle_options[name] = None
        state["lag_member_of"] = ae_name
        # Members join via ``802.3ad ae<N>`` with no mode of their own —
        # a bundle seen ONLY through its members (no lacp line) is
        # static, so seed the default ``static`` (an explicit lacp line, if
        # present, overwrites it above).
        entry = lag_state.setdefault(ae_name, {"members": [], "mode": "static"})
        once.add(entry["members"], name)
        return

    # An SRX chassis cluster's redundant Ethernet interface: a child
    # link names it with ``redundant-parent reth<N>`` (under the two
    # router containers, Juniper ``redundant-parent``), and the reth
    # states ``redundant-ether-options``.  The tree has no form for
    # one; both are said (:func:`_bundle_rows`), the reth's units are
    # translated.
    if (
        second in _MEMBER_OPTIONS
        and len(tokens) >= 3
        and tokens[2] == "redundant-parent"
    ):
        if found is not None:
            found.redundant_parent[name] = None
        return
    if second == "redundant-ether-options":
        if found is not None:
            found.redundant_ether[name] = None
        return

    # --- Phase 4 rank-4: trunk native VLAN ---
    if second == "native-vlan-id" and len(tokens) >= 3:
        try:
            state["trunk_native_vlan"] = int(tokens[2])
        except ValueError:
            pass
        return

    # ``interfaces <name>.<unit> family inet dhcp`` — the dotted-unit
    # shorthand for ``unit <N> family inet dhcp``.  Wave-6 render
    # symmetry: only the bare-unit-0 form is currently emitted, but
    # operators can paste either form and we should round-trip both.
    # Any other ``family`` payload on the dotted-unit form falls
    # through to parse-and-ignore (the regular sub-finding for IPv4
    # / IPv6 addresses on dotted-unit names is out of scope here).
    if second == "family" and _is_a_dhcp_client(tokens[2:]):
        # Resolve dotted-unit ``<name>.<unit>`` to the right state
        # bucket: unit 0 collapses onto the parent interface (matching
        # the ``unit 0 family inet dhcp`` branch above); units 1+ are
        # distinct sub-interfaces with compound names.
        m = re.match(r"^(.+)\.(\d+)$", name)
        if m:
            parent, unit_str = m.group(1), m.group(2)
            try:
                unit_num = int(unit_str)
            except ValueError:
                return
            if unit_num == 0:
                target_state = iface_state.setdefault(parent, {})
                # The bucket originally created under the dotted name
                # is empty / spurious — drop it so it doesn't leak
                # an empty ``ge-0/0/0.0`` interface into materialisation.
                iface_state.pop(name, None)
                # A line of unit 0, kept apart as every other is (below).
                _read_dhcp_client(
                    target_state.setdefault(_UNIT_0, {}), tokens[2:], parent, found,
                )
                _read_dhcp_client(target_state, tokens[2:], parent, found)
                return
        # A unit above 0, or no unit suffix — treat as bare interface
        # (rare but possible for non-physical names).
        _read_dhcp_client(state, tokens[2:], name, found)
        return

    # ``interfaces <name> unit <N> ...``
    if second == "unit" and len(tokens) >= 3:
        try:
            unit_num = int(tokens[2])
        except ValueError:
            return
        # GAP 4: Units 1+ materialise as distinct CanonicalInterface
        # entries with compound name ``<parent>.<unit>`` — matches
        # Cisco's dot1Q sub-interface convention (e.g.
        # ``GigabitEthernet0/1.100``).  Unit 0 still collapses into
        # the parent because that's the non-tagged L3 pathway and
        # every Junos interface has one.  The line configures that
        # interface whatever follows the unit's number, a bare ``set
        # interfaces st0 unit 1`` included: the name is stated, and
        # the unit has its bucket, before anything is read of it.
        if unit_num == 0:
            target_state = state
            stated.add(name)
            if not unit_0_only:
                # The same line again, into the unit's own bucket: a
                # unit 0 that carries a tag is a record of its own,
                # which nothing is known of until every line is read
                # (:func:`_tagged_units_0`).
                _apply_interfaces(
                    tokens, {name: state.setdefault(_UNIT_0, {})},
                    found=found, unit_0_only=True,
                )
        else:
            sub_name = f"{name}.{unit_num}"
            target_state = iface_state.setdefault(sub_name, {})
            stated.add(sub_name)
        if len(tokens) < 4:
            return
        # ``unit <N> tunnel source|destination <address>``: the two
        # ends of a ``gr-`` or ``ip-`` tunnel.
        if tokens[3] == "tunnel":
            _read_tunnel_statement(
                target_state, tokens[4:],
                name if unit_num == 0 else f"{name}.{unit_num}", found,
            )
            return
        # ``unit <N> family <F>`` and ``unit <N> encapsulation <type>``:
        # what the unit carries, which decides whether the tree has a
        # form for it (:func:`_a_unit_the_tree_holds`).  A set of the
        # unit's own: each line adds one word.
        if tokens[3] == "family" and len(tokens) >= 5:
            target_state.setdefault(_FAMILIES, set()).add(tokens[4])
        elif tokens[3] == "encapsulation" and len(tokens) >= 5:
            target_state[_ENCAPSULATION] = True
        # ``unit <N> family inet|inet6 mtu <M>``: the largest packet of
        # the family, which Junos sets per family, on any unit:
        # ``family inet``'s is the record's IP MTU (``ip_mtu``),
        # ``family inet6``'s its IPv6 MTU (``ipv6_mtu``).  Up to 0.8.2
        # the second was read as the MTU of a unit above 0, and not
        # read on unit 0.
        if (
            len(tokens) == 7
            and tokens[3] == "family"
            and tokens[4] in ("inet", "inet6")
            and tokens[5] == "mtu"
        ):
            try:
                target_state[f"{tokens[4]}_mtu"] = int(tokens[6])
            except ValueError:
                pass
            return
        # ``unit <N> family inet address <ip>/<prefix>`` and the
        # Wave-B/C extensions on the same line:
        #   * ``... virtual-gateway-address <vga>`` (Wave C anycast)
        #   * ``... vrrp-group <gid> <sub-token> <args...>`` (Wave B
        #     classic FHRP redundancy group bound to the address)
        if (
            len(tokens) >= 7
            and tokens[3] == "family"
            and tokens[4] == "inet"
            and tokens[5] == "address"
        ):
            addr = tokens[6]
            if "/" in addr:
                ip_str, prefix_str = addr.split("/", 1)
                try:
                    prefix = int(prefix_str)
                    existing = target_state.setdefault("ipv4", [])
                    # De-dup: GAP 8's two-pass and GAP 9b's group-
                    # content render both emit the same address
                    # line; we don't want it to accumulate.
                    pair = (ip_str, prefix)
                    once.add(existing, pair)
                    # Wave C: ``family inet address <ip>/<prefix>
                    # virtual-gateway-address <vga>`` — capture the
                    # per-address anycast companion.  Multiple address
                    # lines with different vga's are stored separately
                    # by the (ip, prefix) key.
                    if (
                        len(tokens) >= 9
                        and tokens[7] == "virtual-gateway-address"
                    ):
                        target_state.setdefault(
                            "ipv4_anycast", {},
                        )[pair] = tokens[8]
                    if _says_primary(tokens[7:]):
                        target_state["ipv4_primary"] = pair
                    # Wave B: ``family inet address <ip>/<prefix>
                    # vrrp-group <gid> <sub> <args...>`` — record
                    # the group keyed by gid and dispatch the
                    # sub-token onto the per-group scratch dict.
                    if (
                        len(tokens) >= 9
                        and tokens[7] == "vrrp-group"
                    ):
                        try:
                            gid = int(tokens[8])
                        except ValueError:
                            gid = None
                        # The id is named where it is a number; a
                        # word of the config that is not is not quoted.
                        at = (
                            (name if unit_num == 0 else f"{name}.{unit_num}")
                            + " vrrp-group"
                            + ("" if gid is None else f" {gid}")
                        )
                        if gid is None:
                            _say_a_vrrp_statement(_VRRP6_NO_ID, found, at)
                        elif _a_vrrp_statement_read(tokens[9:]):
                            _apply_vrrp_group_sub(
                                target_state, gid, "vrrp",
                                tokens[9:],
                                addr_anchor=pair, once=once,
                            )
                        elif _a_fast_interval(tokens[9:]):
                            _say_a_vrrp_statement(_VRRP_FAST_INTERVAL, found, at)
                        else:
                            _say_a_vrrp_statement(_VRRP6_UNREAD, found, at)
                except ValueError:
                    pass
        # ``unit <N> family inet dhcp`` and ``family inet6
        # dhcpv6-client``: Junos models a DHCP client as a property of
        # the family, in the place of its ``address``.
        if tokens[3] == "family" and _is_a_dhcp_client(tokens[4:]):
            _read_dhcp_client(
                target_state, tokens[4:],
                name if unit_num == 0 else f"{name}.{unit_num}", found,
            )
        # GAP-EVPN-3: ``unit <N> family inet6 address <ipv6>/<prefix>``.
        # Junos treats global / link-local uniformly here (unlike
        # Cisco / Arista which keyword-tag link-local); we infer the
        # canonical scope from the fe80::/10 prefix at materialisation
        # time so render-side scope handling is loss-free.  Wave C:
        # also detect the ``virtual-gateway-address <vga>`` trailer
        # for IPv6 anycast SVIs.
        if (
            len(tokens) >= 7
            and tokens[3] == "family"
            and tokens[4] == "inet6"
            and tokens[5] == "address"
        ):
            addr = tokens[6]
            if "/" in addr:
                ip_str, prefix_str = addr.split("/", 1)
                try:
                    prefix = int(prefix_str)
                    existing = target_state.setdefault("ipv6", [])
                    pair = (ip_str, prefix)
                    once.add(existing, pair)
                    if tokens[7:8] == ["eui-64"]:
                        target_state.setdefault(_MADE, {})[pair] = None
                    # Wave C: ``family inet6 address <ip>/<prefix>
                    # virtual-gateway-address <vga>``.
                    if (
                        len(tokens) >= 9
                        and tokens[7] == "virtual-gateway-address"
                    ):
                        target_state.setdefault(
                            "ipv6_anycast", {},
                        )[pair] = tokens[8]
                    # ``family inet6 address <ip>/<prefix>
                    # vrrp-inet6-group <gid> <sub> <args...>``: an IPv6
                    # VRRP group, the form Juniper documents for one.
                    if (
                        len(tokens) >= 9
                        and tokens[7] == "vrrp-inet6-group"
                    ):
                        _apply_vrrp6_group_sub(
                            target_state, tokens[8], tokens[9:], pair,
                            name if unit_num == 0 else f"{name}.{unit_num}",
                            once, found,
                        )
                except ValueError:
                    pass
        # ``unit <N> description "<desc>"`` — some configs place it here.
        if (
            len(tokens) >= 5
            and tokens[3] == "description"
            and not target_state.get("description")
        ):
            target_state["description"] = tokens[4]
        # ``unit <N> disable`` — disable on the sub-interface level.
        if len(tokens) >= 4 and tokens[3] == "disable":
            target_state["enabled"] = False
        # Wave C: ``unit <N> virtual-gateway-v4-mac <MAC>`` /
        # ``virtual-gateway-v6-mac <MAC>`` — per-unit MAC override for
        # the anycast gateway.  Applies to EVERY address record on the
        # same unit (one MAC per family per unit per the Junos
        # grammar; QFX10K2 fixture lines 98/99 + 104/105 etc).  Order-
        # independent with respect to address lines (the fixture has
        # the MAC after the address lines, but a different operator
        # could write them first; the materialiser stamps records at
        # build time so either ordering is loss-free).
        if (
            len(tokens) >= 5
            and tokens[3] == "virtual-gateway-v4-mac"
        ):
            target_state["v4_mac"] = tokens[4]
        if (
            len(tokens) >= 5
            and tokens[3] == "virtual-gateway-v6-mac"
        ):
            target_state["v6_mac"] = tokens[4]
        # GAP 7: ``unit <N> vlan-id <tag>`` — the per-unit 802.1Q tag on a
        # ROUTED sub-interface.  Cisco ``encapsulation dot1Q N`` equivalent;
        # stores as CanonicalInterface.dot1q_vlan (a DEDICATED L3 surface),
        # NOT access_vlan — a routed sub-interface must never mis-render as
        # ``switchport access vlan N`` on a switchport-centric target.  Does
        # NOT set switchport_mode (these are L3-on-a-tagged-VLAN, not L2
        # access ports).  access_vlan stays reserved for the genuine L2
        # ``family ethernet-switching`` access case.  ``vlan-tags`` is a
        # unit of two tags, ``vlan-id-range`` / ``vlan-id-list`` one of
        # many: every statement is kept, and read whole when the unit is
        # made (:func:`_tags_of_unit`).
        if tokens[3] in _UNIT_TAG_STATEMENTS:
            target_state.setdefault("tag_statements", []).append(tokens[3:])
            target_state["tags_of"] = f"interfaces {name} unit {unit_num}"

        # ``unit 0 family ethernet-switching ...``: the mode, the VLANs
        # and the older grammar's native VLAN.
        if unit_num == 0 and tokens[3:5] == ["family", "ethernet-switching"]:
            read_switching(target_state, tokens[5:])

        # --- Phase 4 rank-4: IRB SVI L3 ---
        # ``set interfaces irb unit <vid> family inet address <ip>/<prefix>``
        # — Wave C extension: detect the ``virtual-gateway-address
        # <vga>`` trailer for the anycast-gateway companion.
        if (
            name == "irb"
            and irb_state is not None
            and len(tokens) >= 7
            and tokens[3] == "family"
            and tokens[4] == "inet"
            and tokens[5] == "address"
        ):
            addr = tokens[6]
            if "/" in addr:
                ip_str, prefix_str = addr.split("/", 1)
                try:
                    prefix = int(prefix_str)
                    entry = irb_state.setdefault(unit_num, {"ipv4": []})
                    pair = (ip_str, prefix)
                    once.add(entry["ipv4"], pair)
                    if (
                        len(tokens) >= 9
                        and tokens[7] == "virtual-gateway-address"
                    ):
                        entry.setdefault(
                            "ipv4_anycast", {},
                        )[pair] = tokens[8]
                    if _says_primary(tokens[7:]):
                        entry["ipv4_primary"] = pair
                    # A ``vrrp-group`` on the IRB address is read by
                    # the unit's own branch above, onto the unit's
                    # record (``irb.<vid>``); a unit with a group is
                    # not folded onto its VLAN
                    # (:func:`_states_more_than_a_vlan_holds`).
                except ValueError:
                    pass
        # Wave C: ``set interfaces irb unit <vid> family inet6
        # address <ipv6>/<prefix>`` (plus optional
        # ``virtual-gateway-address`` trailer).  Symmetric to the
        # family-inet branch above; routes IPv6 addresses through the
        # ``irb_state`` accumulator so the VLAN-fold pass picks them
        # up the same way the v4 addresses do.
        if (
            name == "irb"
            and irb_state is not None
            and len(tokens) >= 7
            and tokens[3] == "family"
            and tokens[4] == "inet6"
            and tokens[5] == "address"
        ):
            addr = tokens[6]
            if "/" in addr:
                ip_str, prefix_str = addr.split("/", 1)
                try:
                    prefix = int(prefix_str)
                    entry = irb_state.setdefault(unit_num, {"ipv4": []})
                    pair = (ip_str, prefix)
                    existing_v6 = entry.setdefault("ipv6", [])
                    once.add(existing_v6, pair)
                    if (
                        len(tokens) >= 9
                        and tokens[7] == "virtual-gateway-address"
                    ):
                        entry.setdefault(
                            "ipv6_anycast", {},
                        )[pair] = tokens[8]
                except ValueError:
                    pass
        # Wave C: per-IRB-unit MAC overrides.  ``set interfaces irb
        # unit <vid> virtual-gateway-v4-mac <MAC>`` /
        # ``virtual-gateway-v6-mac <MAC>`` — applies to every address
        # on that family for that unit.  Order-independent of address
        # lines (QFX10K2 fixture has the MACs after the addresses; a
        # different operator could write them first).
        if (
            name == "irb"
            and irb_state is not None
            and len(tokens) >= 5
            and tokens[3] == "virtual-gateway-v4-mac"
        ):
            entry = irb_state.setdefault(unit_num, {"ipv4": []})
            entry["v4_mac"] = tokens[4]
        if (
            name == "irb"
            and irb_state is not None
            and len(tokens) >= 5
            and tokens[3] == "virtual-gateway-v6-mac"
        ):
            entry = irb_state.setdefault(unit_num, {"ipv4": []})
            entry["v6_mac"] = tokens[4]
        # ``set interfaces irb unit <vid> mac <MAC>``: the unit's own
        # MAC, which makes its addresses anycast gateways in a fabric
        # (:func:`_gateways_by_their_mac`).
        if (
            name == "irb"
            and irb_state is not None
            and len(tokens) >= 5
            and tokens[3] == "mac"
        ):
            entry = irb_state.setdefault(unit_num, {"ipv4": []})
            entry["own_mac"] = _normalise_mac_to_colon_hex(tokens[4])


def _apply_interface_range(
    tokens: list[str],
    range_state: dict[str, dict[str, Any]],
    found: _Found | None = None,
) -> None:
    """Parse ``interfaces interface-range <rname> ...`` variants.

    Supported sub-paths (subset of Junos full grammar — we capture
    the attributes the render side auto-collapses, plus members):

    * ``interface-range <rname> member <iface>`` and ``member-range
      <iface> to <iface>`` (:mod:`.interface_ranges`)
    * ``interface-range <rname> description "<desc>"``
    * ``interface-range <rname> mtu <N>``
    * ``interface-range <rname> disable``
    * ``interface-range <rname> <container> 802.3ad ae<N>`` (each
      member joins the bundle), and what is said of it
      (``802.3ad`` with another word, ``redundant-parent``)
    * ``interface-range <rname> unit 0 family inet address <ip>/<prefix>``
    * ``interface-range <rname> unit 0 family inet dhcp`` and ``family
      inet6 dhcpv6-client`` (each member is a client)
    * ``interface-range <rname> unit 0 family ethernet-switching ...``
      and ``native-vlan-id <N>``, as a port states them
      (:func:`.interface_ranges.give_switching`)

    Collected state gets applied to each member interface at
    materialisation time so the canonical tree looks identical
    whether the operator wrote interface-range blocks or flat
    per-interface lines.  Unknown sub-paths parse-and-ignore.

    ``found`` is the per-parse lookup (:class:`_Found`); its ``once``
    appends a value to a list of one record unless the list has it.
    A caller that has none may leave it out.
    """
    if not tokens:
        return
    rname = tokens[0]
    state = range_state.setdefault(
        rname, {"members": [], "ranges": [], "attrs": {}, "states": False, "round": 0},
    )
    if found is not None and state["round"] != found.round:
        state["round"] = found.round
        range_state[rname] = range_state.pop(rname)
    if len(tokens) < 2:
        return
    sub = tokens[1]
    if sub == "member-range":
        state["ranges"].append(tokens[2:])
        return
    if sub != "member":
        state["states"] = True
    if sub == "member" and len(tokens) >= 3:
        member = tokens[2]
        (found.once if found is not None else Uniques()).add(state["members"], member)
        return
    if sub == "description" and len(tokens) >= 3:
        state["attrs"]["description"] = tokens[2]
        return
    if sub == "mtu" and len(tokens) >= 3:
        try:
            state["attrs"]["mtu"] = int(tokens[2])
        except ValueError:
            pass
        return
    if sub == "disable":
        state["attrs"]["enabled"] = False
        return
    # The range's members join a bundle as a port does
    # (``<container> 802.3ad ae<N>``, :func:`_apply_interfaces`):
    # given to each member where the ranges are folded.  Unread, the
    # bundle came out with no member and nothing said.  What is not a
    # bundle's name, and a ``redundant-parent``, is said under the
    # range's name (:func:`_bundle_rows`).
    if sub in _MEMBER_OPTIONS and len(tokens) >= 3:
        where = f"interface-range {rname}"
        if tokens[2] == "802.3ad":
            ae_name = tokens[3] if len(tokens) >= 4 else ""
            if _is_a_bundles_name(ae_name):
                state["attrs"]["bundle"] = (sub, ae_name)
            if found is not None and (
                not _is_a_bundles_name(ae_name) or len(tokens) > 4
            ):
                found.bundle_options[where] = None
            return
        if tokens[2] == "redundant-parent":
            if found is not None:
                found.redundant_parent[where] = None
            return
    # ``unit 0 family inet address <ip>/<prefix>`` — shared IP
    # across members is rare but legal; collect for post-pass.
    if (
        sub == "unit"
        and len(tokens) >= 7
        and tokens[2] == "0"
        and tokens[3] == "family"
        and tokens[4] == "inet"
        and tokens[5] == "address"
    ):
        state["attrs"].setdefault("ipv4", []).append(tokens[6])
    # GAP-EVPN-3: ``unit 0 family inet6 address <ipv6>/<prefix>``.
    if (
        sub == "unit"
        and len(tokens) >= 7
        and tokens[2] == "0"
        and tokens[3] == "family"
        and tokens[4] == "inet6"
        and tokens[5] == "address"
    ):
        state["attrs"].setdefault("ipv6", []).append(tokens[6])
        if tokens[7:8] == ["eui-64"]:
            state["attrs"].setdefault(_MADE, {})[tokens[6]] = None
    # ``unit 0 family inet dhcp`` and ``family inet6 dhcpv6-client``.
    if tokens[1:4] == ["unit", "0", "family"] and _is_a_dhcp_client(tokens[4:]):
        _read_dhcp_client(state["attrs"], tokens[4:], f"interface-range {rname}", found)
    if tokens[1:5] == ["unit", "0", "family", "ethernet-switching"]:
        read_switching(state["attrs"], tokens[5:])
    if sub == "native-vlan-id" and len(tokens) >= 3:
        try:
            state["attrs"]["trunk_native_vlan"] = int(tokens[2])
        except ValueError:
            pass
    # Everything else parses-and-ignores.


def _apply_vlans(
    tokens: list[str],
    intent: CanonicalIntent,
    irb_state: dict[int, dict[str, Any]] | None = None,
    vlan_by_id: dict[int, CanonicalVlan] | None = None,
    vlan_by_name: dict[str, CanonicalVlan] | None = None,
    found: _Found | None = None,
) -> None:
    """``set vlans <NAME> vlan-id <N>``
    ``set vlans <NAME> description <TEXT>``
    ``set vlans <NAME> vxlan vni <VNI>``  (GAP 6)
    ``set vlans <NAME> l3-interface irb.<unit>``  (Phase 4 rank-4;
    the unit's number need not be the VLAN's:
    :func:`_units_by_their_vlans_number`)

    Any other statement of a VLAN is a row (:data:`_READ`), and so is
    a VLAN whose ``vlan-id`` is no number (``none``, ``all``) or is
    not stated (:func:`_vlans_of_no_number_row`).

    A description is kept by the VLAN's name and given to its record
    when the whole config has been read (``_describe_vlans``): a
    set-form config may state it ahead of ``vlan-id``, which makes
    the record.  A handler called with no ``found`` gives it to a
    record that is there already.

    ``vlan_by_id`` / ``vlan_by_name`` are the O(1) indices threaded from
    ``parse_intent`` (2026-07-06 review MEDIUM #32).  Legacy/isolated callers
    may omit them; we then build one-shot indices from ``intent.vlans`` so the
    lookup stays correct (just not amortised — fine for small test inputs).
    """
    if tokens and found is not None:
        found.vlans_named.setdefault(tokens[0])
    if len(tokens) < 3:
        return
    if vlan_by_id is None:
        vlan_by_id = {v.id: v for v in intent.vlans}
    if vlan_by_name is None:
        vlan_by_name = {v.name: v for v in intent.vlans if v.name}
    vlan_name = tokens[0]
    if tokens[1] == "description":
        if found is not None:
            found.vlan_descriptions[vlan_name] = tokens[2]
        elif vlan_name in vlan_by_name:
            vlan_by_name[vlan_name].description = tokens[2]
        return
    if tokens[1] == "vlan-id":
        try:
            vid = int(tokens[2])
        except ValueError:
            return
        if found is not None:
            found.vlans_numbered[vlan_name] = vid
        existing = vlan_by_id.get(vid)
        if existing is None:
            new_vlan = CanonicalVlan(id=vid, name=vlan_name)
            intent.vlans.append(new_vlan)
            vlan_by_id[vid] = new_vlan
            vlan_by_name.setdefault(vlan_name, new_vlan)
        else:
            # Re-key the by-name index on rename so keep-first semantics
            # stay consistent with the (single) renamed VLAN object.
            vlan_by_name.pop(existing.name, None)
            existing.name = vlan_name
            vlan_by_name.setdefault(vlan_name, existing)
        return
    # Phase 4 rank-4: l3-interface binding.  Capture the name->vid
    # link so the post-pass can attach IRB addresses to the right
    # CanonicalVlan.
    if tokens[1] == "l3-interface" and irb_state is not None:
        irb_target = tokens[2]
        if found is not None:
            found.l3_interfaces[vlan_name] = irb_target
        if irb_target.startswith("irb."):
            try:
                vid = int(irb_target[4:])
            except ValueError:
                return
            entry = irb_state.setdefault(vid, {"ipv4": []})
            entry["vlan_name"] = vlan_name
        return
    if (
        tokens[1] == "vxlan"
        and len(tokens) >= 4
        and tokens[2] == "vni"
    ):
        # GAP 6: look up VLAN by name to get its ID.  A set-form
        # config may state the VNI ahead of ``vlan-id``, which makes
        # the VLAN: it is kept by the name, and given to its VLAN when
        # the whole config has been read (``_vnis_of_later_vlans``).
        try:
            vni = int(tokens[3])
        except ValueError:
            return
        existing_vlan = vlan_by_name.get(vlan_name)
        if existing_vlan is not None:
            # Don't duplicate if already recorded.
            already = (existing_vlan.id, vni) in (found or _Found(intent)).vnis
            if not already:
                intent.vxlan_vnis.append(CanonicalVxlan(
                    vlan_id=existing_vlan.id, vni=vni,
                ))
        elif found is not None:
            found.vnis_of_no_vlan_yet.setdefault(vlan_name, {})[vni] = None
        return


#: How many port names the row for access ports in several VLANs
#: shows; it counts the rest.
IN_SEVERAL_SHOWN = 3


#: Unit 0 of a port, which a routing instance names for the port itself
#: when the unit is no record of its own.
_PORT_UNIT_0_RE = re.compile(r"^([A-Za-z]+-\d+/\d+/\d+)\.0$")

#: Where a device's state keeps the lines of its unit 0, read a second
#: time (:func:`_apply_interfaces`), and the description and the
#: ``disable`` of its own lines.
_UNIT_0 = "unit 0"
_OWN = "own"

#: What only a line on a device itself puts in its state: kept on the
#: device's record when its unit 0 is a record of its own.  (Its
#: description and ``disable`` are kept apart, in ``_OWN``: a unit's
#: lines state those too.)
_DEVICE_KEYS = ("mtu", "lag_member_of", "trunk_native_vlan")

#: What a unit's ``family ethernet-switching`` lines put in its state.
_SWITCHING_KEYS = ("switchport_mode", "l2_vlan_member_names", "unit_native_vlan")

#: Where a unit's state keeps the families it states, and that it
#: states an ``encapsulation`` (:func:`_a_unit_the_tree_holds`).
_FAMILIES = "families"
_ENCAPSULATION = "encapsulation"

#: The key of a unit's state for the IPv6 addresses it states with
#: ``eui-64``: a prefix whose last 64 bits the device makes.
_MADE = "ipv6_made"

#: The families a routed unit states.  A unit that states another is
#: no sub-interface the tree holds.
_ROUTED_FAMILIES = frozenset({"inet", "inet6", "iso", "mpls"})

#: Of those, the families that carry addresses: a unit that states an
#: ``encapsulation`` and neither routes nothing the tree can hold.
_INET_FAMILIES = frozenset({"inet", "inet6"})


def _a_unit_the_tree_holds(state: dict[str, Any], *, unit_0: bool) -> bool:
    """Whether the tree has a form for the unit whose state is *state*.

    The tree holds a unit as a routed sub-interface, and unit 0 as its
    device's own record, a switchport included (``family
    ethernet-switching``).  A unit that states any other family is a
    unit of another kind: ``bridge`` and ``vpls`` units are a bridge
    domain's and a VPLS instance's, ``ccc`` and ``tcc`` a
    cross-connect's, and ``ethernet-switching`` above unit 0 is a
    switching unit, which a port takes under ``encapsulation
    flexible-ethernet-services`` ("allows the ethernet-switching family
    to be configured on any logical interface unit number instead of
    only unit 0", Juniper, Flexible Ethernet Services).  And a unit
    that states an ``encapsulation`` and no inet family routes nothing
    the tree can hold: such a unit's encapsulation is often all it
    states (``vlan-bridge``, ``vlan-ccc``, ``vlan-vpls``: "you can
    configure the ``ccc`` family only", Juniper, ``encapsulation
    (Logical Interface)``).  Each was read as a routed sub-interface
    with its tag, or as an empty one, in a job that said
    ``completed``.

    Such a unit is left out, and said.  A routed unit that states an
    ``encapsulation`` (``ethernet`` on a logical tunnel: "The logical
    tunnel interfaces are configured to behave as Ethernet interfaces
    with the encapsulation ethernet statement", Juniper, Configuring
    Logical Tunnel Interfaces) is kept, and its encapsulation is said
    (:func:`_encapsulation_row`): the tree has no form for it.  A
    family word is compared as it was written: one this list does not
    know is a family of a unit the tree does not hold.

    Args:
        state: The unit's state.
        unit_0: The unit is unit 0, whose ``ethernet-switching`` is
            its device's switchport.
    """
    families = state.get(_FAMILIES, set())
    for family in families:
        if family not in _ROUTED_FAMILIES and not (
            unit_0 and family == "ethernet-switching"
        ):
            return False
    return _ENCAPSULATION not in state or bool(families & _INET_FAMILIES)


def _routed_with_no_address(name: str, state: dict[str, Any]) -> bool:
    """Whether the device *name* is an Ethernet port or a bundle that is
    routed and that no address says it of: its unit 0 states ``family
    inet`` or ``inet6``, has no address in the tree and takes none by
    DHCP.  The port is in no VLAN, and nothing else in the tree says so.
    One that borrows its address (``unnumbered-address``), or whose
    address the device makes itself (``eui-64``), is such a port.

    A channel of a port and a cluster's ``reth`` are among them
    (:func:`.port_names.takes_vlan_tagging`).  The classifier does not
    read those two names, so an operator's map is what names them on the
    target, and the note goes there with the interface.  Not a unit that
    is a record of its own, a device that switches as well, a member of
    a bundle, a management port, ``irb``, ``lo0`` or a tunnel.  *state*
    is the device's own once a unit 0 with a tag has left it
    (:func:`_tagged_units_0`), so such a unit does not count.
    """
    return (
        "." not in name
        and bool(state.get(_FAMILIES, set()) & _INET_FAMILIES)
        and not any(state.get(key) for key in (
            "ipv4", "ipv6", "dhcp_client", "dhcp_client_v6",
            "lag_member_of", "access_vlan", *_SWITCHING_KEYS,
        ))
        and takes_vlan_tagging(name)
    )


def _down_with_its_device(name: str, disabled_devices: set[str]) -> bool:
    """Whether *name* is a unit (``<device>.<unit>``) of a device in
    *disabled_devices*: one a line of its own disables (``set interfaces
    <device> disable``), or a range that does (``interface-range <r>
    disable``).

    A unit of a disabled device is down with it: Juniper's page on
    disabling a physical interface says that logical interfaces use the
    physical interface to reach the network, and that a disabled one is
    marked down.  (It says nothing of ``irb`` or ``lo0`` in so many
    words; the reading is the same.)  Read as up, a unit that is a
    record of its own came out live on every target where it is an
    interface of its own -- ``lo0.1`` as ``Loopback1``, ``irb.10`` as
    ``Vlan10`` -- in jobs that said ``completed``.  Unit 0 is the
    device's own record, and a ``unit 0 disable`` disables no other
    unit: it is not the device's own line.
    """
    if "." not in name:
        return False
    return name.rpartition(".")[0] in disabled_devices


def _units_0_the_tree_does_not_hold(
    iface_state: dict[str, dict[str, Any]],
) -> list[str]:
    """Leave out each unit 0 the tree has no form for
    (:func:`_a_unit_the_tree_holds`), and return their names
    (``<device>.0``), in the order read.

    Unit 0's lines are read onto its device's record as well as into
    the unit's bucket (``_UNIT_0``); the device keeps what its own
    lines state (``_DEVICE_KEYS``, and ``_OWN``), as it does when a
    tagged unit 0 is a record of its own (:func:`_tagged_units_0`),
    and the port is there with nothing of the unit on it.
    """
    left_out: list[str] = []
    for name, state in ticked(list(iface_state.items())):
        unit = state.get(_UNIT_0)
        if not unit or _a_unit_the_tree_holds(unit, unit_0=True):
            continue
        device = {key: state[key] for key in _DEVICE_KEYS if key in state}
        device.update(state.get(_OWN, {}))
        iface_state[name] = device
        left_out.append(f"{name}.0")
    return left_out


def _tagged_units_0(
    iface_state: dict[str, dict[str, Any]], stated: set[str],
) -> list[str]:
    """Make each unit 0 that carries a tag a record of its own
    (``<device>.0``), and return the devices whose unit 0 is left out.

    Junos names a unit of every device, and on a device whose frames
    carry no tag unit 0 is what every other platform calls the
    interface: its lines make the device's record.  With
    ``vlan-tagging`` on the device a unit 0 can be given a ``vlan-id``
    like any other unit (Juniper's router examples tag unit 0; the EX
    and QFX references say a tag "cannot be configured on logical
    interface unit 0"), and then it is a sub-interface of the device:
    it takes the frames of its tag, and its addresses are on them.
    Read onto the device's record, the tag and the addresses were the
    port's own on every target -- ``encapsulation dot1q`` on a main
    interface, a port made a VLAN of itself -- in jobs that said
    ``completed``.

    So the unit's lines (``_UNIT_0``) make a record of the unit, and
    the device keeps what its own lines state (``_DEVICE_KEYS``, and
    ``_OWN``).  A unit 0 that carries no tag is the device, as it was,
    and so is a tagged unit 0 of a device that takes no tagging
    statement (:func:`.port_names.takes_vlan_tagging`): the renderer
    writes a record of another vendor's VLAN interface (a FortiGate
    ``VL_100``, a RouterOS ``gn-mgmt``, tagged) as unit 0 of a device
    of that name, and so reads it back.
    The translator names the record by its tag across vendors (the
    port translator's rule for a unit 0 with a tag): ``.0`` is the
    port itself to every other platform, and no unit 0 is tagged on
    the EX and QFX.  A unit 0 with a tag and ``family
    ethernet-switching`` has no form in the tree: it is left out,
    with its device's record kept, and said.

    Every device's state loses the two buckets here, whatever its unit
    0: nothing after this pass reads them.

    Args:
        iface_state: The parser's state, by interface name; changed in
            place.
        stated: The names a line configures; given each record made.

    Returns:
        The devices whose unit 0 is left out, in the order read.
    """
    left_out: list[str] = []
    for name, state in ticked(list(iface_state.items())):
        unit = state.pop(_UNIT_0, None)
        own = state.pop(_OWN, {})
        if not unit or not unit.get("tag_statements") or not takes_vlan_tagging(name):
            continue
        device = {key: state[key] for key in _DEVICE_KEYS if key in state}
        device.update(own)
        iface_state[name] = device
        if any(key in unit for key in _SWITCHING_KEYS):
            left_out.append(name)
            continue
        iface_state[f"{name}.0"] = unit
        stated.add(f"{name}.0")
    return left_out


def _switching_units_0_row(names: list[str]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for the devices whose
    unit 0 carries a tag and ``family ethernet-switching``
    (:func:`_tagged_units_0`), a few named and the rest counted."""
    if not names:
        return []
    shown = ", ".join(names[:IN_SEVERAL_SHOWN])
    rest = len(names) - IN_SEVERAL_SHOWN
    if rest > 0:
        shown += f" and {rest} more"
    return [
        f"interfaces {shown}: unit 0 with a tag and family "
        f"ethernet-switching -- a tagged unit that switches has no form "
        f"in the tree, so the unit is not translated"
    ]


def _units_not_held_row(names: list[str]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for every unit the tree
    has no form for (:func:`_a_unit_the_tree_holds`), a few named and
    the rest counted."""
    if not names:
        return []
    shown = ", ".join(names[:IN_SEVERAL_SHOWN])
    rest = len(names) - IN_SEVERAL_SHOWN
    if rest > 0:
        shown += f" and {rest} more"
    return [
        f"interfaces {shown}: a unit that states a family other than "
        f"inet, inet6, iso and mpls (ethernet-switching above unit 0 "
        f"among them), or an encapsulation and no inet family -- a "
        f"bridge, a cross-connect, a VPLS circuit or a switching unit, "
        f"which the tree has no form for, so the unit is not translated"
    ]


def _encapsulation_row(names: list[str]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for every ``encapsulation``
    that is not translated -- a device's own, and a routed unit's
    (:func:`_a_unit_the_tree_holds`) -- a few named and the rest
    counted.  A unit left out is in its own row, and not here."""
    if not names:
        return []
    shown = ", ".join(names[:IN_SEVERAL_SHOWN])
    rest = len(names) - IN_SEVERAL_SHOWN
    if rest > 0:
        shown += f" and {rest} more"
    return [
        f"interfaces {shown}: encapsulation -- the tree has no form for "
        f"an interface's encapsulation, so the statement is not translated"
    ]


#: The containers a port's ``802.3ad`` and ``redundant-parent`` are
#: stated under: ``ether-options`` (EX), ``gigether-options`` and
#: ``fastether-options`` (routers and SRX).
_MEMBER_OPTIONS: frozenset[str] = frozenset({
    "ether-options", "gigether-options", "fastether-options",
})


def _is_a_bundles_name(word: str) -> bool:
    """Whether *word* names an aggregated Ethernet bundle: an
    ``ae<N>`` with no unit, by the port classifier."""
    return "." not in word and classify_port_name(word).kind == "lag"


#: The statements of a unit's ``tunnel`` block that the tree has no
#: form for, as Juniper's ``tunnel (Interfaces)`` statement and its GRE
#: pages name them.  Each is a row by its name; a word not listed is a
#: row that shows none of it.
_TUNNEL_STATEMENTS = frozenset({
    "allow-fragmentation", "backup-destination", "copy-tos-to-outer-ip-header",
    "do-not-fragment", "encapsulation", "flow-label", "key",
    "path-mtu-discovery", "routing-instance", "traffic-class", "ttl",
})


def _an_address(word: str) -> bool:
    """Whether *word* is an IPv4 or IPv6 address, and nothing else."""
    try:
        ipaddress.ip_address(word)
    except ValueError:
        return False
    return True


def _read_tunnel_statement(
    state: dict[str, Any], words: list[str], where: str, found: _Found | None,
) -> None:
    """Read one statement of a unit's ``tunnel`` block into *state*.

    Juniper's statement page: "The source and destination options
    support IPv4 addresses", and its GRE page puts IPv6 ones at the same
    level on MX routers from 17.3R1.  So ``source <address>`` and
    ``destination <address>`` are the tunnel's ends.  The page also
    says an interface name may stand for the source address, and shows
    no such line: a source that is not an address is a row, and so is
    a destination that is not one.  Every other statement of the block
    (a key, a TTL, the routing instance of the destination, ...) is a
    row by its name, a few interfaces named, and the tunnel is
    translated without it.  Up to 0.8.2 no ``tunnel`` line was read and
    no row said so: a GRE tunnel came out with no ends, in a job that
    said ``completed``.
    """
    if len(words) == 2 and words[0] in ("source", "destination"):
        if _an_address(words[1]):
            key = (
                "tunnel_source_address" if words[0] == "source"
                else "tunnel_destination"
            )
            state[key] = words[1]
            return
        label = (
            f"tunnel {words[0]} that is not an address -- the parser reads "
            f"an address there"
        )
    elif words and words[0] in _TUNNEL_STATEMENTS:
        label = f"tunnel {words[0]} -- the tree has no form for it"
    else:
        label = "a tunnel statement of another kind -- not read"
    if found is not None:
        found.tunnel_unread.setdefault(label, {})[where] = None


#: The statement of a unit's family that makes it a DHCP client.
#: ``dhcp`` was ``dhcp-client`` on an SRX before 17.3R1 (Juniper, "dhcp
#: (DHCP Client)": the name changed, "the functionality" did not), and a
#: config that states it so is still read.
_DHCP_CLIENT = (
    ("inet", "dhcp"), ("inet", "dhcp-client"), ("inet6", "dhcpv6-client"),
)

#: The options of such a client the tree has no form for: those of
#: Juniper's "DHCP Client" and "DHCPv6 Client" topics, and ``vendor-id``
#: of the IPv6 client, which a committed config states.  A row names
#: these, and any other word of the text as ``another``.
_CLIENT_OPTIONS = frozenset({
    "client-identifier", "force-discover", "interface-identifier",
    "lease-time", "prefix-delegating", "rapid-commit", "req-option",
    "retransmission-attempt", "retransmission-interval", "server-address",
    "update-router-advertisement", "update-server", "use-ra-prefix",
    "vendor-id",
})


#: How many words a line has, at most, up to the ``family`` of a DHCP
#: client: ``groups <G> interfaces interface-range <R> unit <N>
#: family``.
_CLIENT_AT = 8


def _says_primary(words: list[str]) -> bool:
    """Whether *words*, what follows an address on its line, state that
    it is the unit's ``primary`` one (``preferred``, which may stand
    beside it, says which of the addresses of one subnet is used)."""
    return "primary" in words and set(words) <= {"primary", "preferred"}


def _is_a_dhcp_client(words: list[str]) -> bool:
    """Whether *words*, a line from its family's name on, are of a DHCP
    client's block."""
    return tuple(words[:2]) in _DHCP_CLIENT


def _client_of_an_option(line: list[str], deactivated: int) -> list[str] | None:
    """The DHCP client's own statement, of a *line* whose first
    *deactivated* words are deactivated, where they are an option of the
    client and not the client; else ``None``.

    ``dhcp { inactive: vendor-id X; }`` is a client with no option in
    force: the block stands, and only its line in ``display set`` is
    gone.
    """
    for at, word in enumerate(line[:_CLIENT_AT]):
        if word == "family" and _is_a_dhcp_client(line[at + 1:]):
            return line[:at + 3] if deactivated > at + 3 else None
    return None


def _read_dhcp_client(
    state: dict[str, Any], words: list[str], where: str, found: _Found | None,
) -> None:
    """Read one line of a unit's DHCP client: the unit takes its address
    from the network.

    ``display set`` prints a block by its leaves, so a client with an
    option has no line of its own and each option's line states it.  Up
    to 0.8.2 the IPv4 client was read from the bare line alone, and a
    port whose client had an option, or was spelled ``dhcp-client``, had
    no address on any target and no row that said so.

    IPv6: ``client-type autoconfig`` takes the address from a router's
    advertisements; any other, or a block whose ``client-type`` is on
    another line, from a DHCPv6 server.

    Args:
        state: The unit's bucket.
        words: The line from its family's name on.
        where: The interface, for the row.
        found: The parse's own record, or ``None``.
    """
    family, options = words[0], words[2:]
    if family == "inet":
        state["dhcp_client"] = True
    elif options[:2] == ["client-type", "autoconfig"]:
        state["dhcp_client_v6"] = "slaac"
    else:
        state.setdefault("dhcp_client_v6", "dhcp6")
    if not options or found is None:
        return
    option = options[0]
    if family == "inet6":
        # Three statements each IPv6 client has to make.  An address is
        # what the tree's client asks for; a prefix it has no form for.
        # And each platform makes an identifier of its own.
        if option in ("client-type", "client-identifier"):
            return
        if option == "client-ia-type":
            if options[1:2] != ["ia-pd"]:
                return
            option = "client-ia-type ia-pd"
    if option not in _CLIENT_OPTIONS and option != "client-ia-type ia-pd":
        option = "another"
    stated, names = found.client_options.setdefault(family, ({}, {}))
    stated[option] = None
    names[where] = None


def _client_option_rows(found: _Found) -> list[str]:
    """A row of ``dropped_tier3_sections`` for each family whose DHCP
    clients state an option the tree has no form for: a few interfaces
    named, the rest counted, the options by name and no value."""
    rows = []
    for family, (stated, names) in sorted(found.client_options.items()):
        listed = list(names)
        shown = ", ".join(listed[:IN_SEVERAL_SHOWN])
        rest = len(listed) - IN_SEVERAL_SHOWN
        if rest > 0:
            shown += f" and {rest} more"
        rows.append(
            f"interfaces {shown}: family {family} DHCP client options "
            f"({', '.join(sorted(stated))}) -- the tree has no form for "
            f"them, so the client is translated without them"
        )
    return rows


def _tunnel_rows(found: _Found) -> list[str]:
    """A row of ``dropped_tier3_sections`` for each kind of ``tunnel``
    statement not read (:func:`_read_tunnel_statement`): a few
    interfaces named, the rest counted, and no value."""
    rows = []
    for label, names in found.tunnel_unread.items():
        listed = list(names)
        shown = ", ".join(listed[:IN_SEVERAL_SHOWN])
        rest = len(listed) - IN_SEVERAL_SHOWN
        if rest > 0:
            shown += f" and {rest} more"
        rows.append(
            f"interfaces {shown}: {label}, so the tunnel is translated "
            f"without it"
        )
    return rows


def _bundle_rows(found: _Found) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for what a port states
    of its bundle that the tree has no form for: an ``802.3ad``
    statement other than the bundle's name, a ``redundant-parent``,
    and a reth's ``redundant-ether-options`` -- a row each, a few
    ports named and the rest counted."""
    def shown(names: dict[str, None]) -> str:
        listed = list(names)
        text = ", ".join(listed[:IN_SEVERAL_SHOWN])
        rest = len(listed) - IN_SEVERAL_SHOWN
        if rest > 0:
            text += f" and {rest} more"
        return text

    rows = []
    if found.bundle_options:
        rows.append(
            f"interfaces {shown(found.bundle_options)}: an 802.3ad "
            f"statement other than the bundle's name (primary, backup, "
            f"lacp) -- a member's link protection and its own LACP "
            f"settings have no form in the tree, so the statement is not "
            f"translated; the port is still a member of its bundle"
        )
    if found.redundant_parent:
        rows.append(
            f"interfaces {shown(found.redundant_parent)}: redundant-parent "
            f"-- a chassis cluster's redundant Ethernet interface has no "
            f"form in the tree, so the port is not translated as its "
            f"child link"
        )
    if found.redundant_ether:
        rows.append(
            f"interfaces {shown(found.redundant_ether)}: "
            f"redundant-ether-options -- a chassis cluster's redundant "
            f"Ethernet interface has no form in the tree, so its "
            f"redundancy group and options are not translated; its units "
            f"are"
        )
    return rows


def _in_several_vlans_row(names: list[str]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for every access port
    whose ``vlan members`` name more than one VLAN, or none.

    Such a port is written in its first VLAN.  The row names a few
    of the ports and counts the rest, so a config of thousands of
    them is one row.

    Args:
        names: The ports, in the order they were read.

    Returns:
        ``[]`` or the one row.
    """
    if not names:
        return []
    shown = ", ".join(names[:IN_SEVERAL_SHOWN])
    rest = len(names) - IN_SEVERAL_SHOWN
    if rest > 0:
        shown += f" and {rest} more"
    return [
        f"interfaces {shown}: family ethernet-switching vlan members -- an "
        f"access port (no interface-mode is access) that names more than "
        f"one VLAN is written in its first VLAN only"
    ]


#: Why an older-grammar ``native-vlan-id`` is not translated
#: (:func:`_older_grammar_native`), in the order of the rows.
OLDER_NATIVE_ON_THE_MEMBERS = (
    "also on the trunk's vlan members, where it is received untagged "
    "and sent tagged (Juniper KB17419), which the tree has no form for"
)
OLDER_NATIVE_BESIDE_ITS_OWN = "beside a native-vlan-id on the interface itself"
OLDER_NATIVE_NOT_A_TRUNK = "on a port that is not a trunk"
OLDER_NATIVE_NOT_AN_ID = "not one VLAN id"
OLDER_NATIVE_REASONS = (
    OLDER_NATIVE_ON_THE_MEMBERS, OLDER_NATIVE_BESIDE_ITS_OWN,
    OLDER_NATIVE_NOT_A_TRUNK, OLDER_NATIVE_NOT_AN_ID,
)


def _older_grammar_native(
    iface_state: dict[str, dict[str, Any]],
    iface_by_name: dict[str, CanonicalInterface],
) -> list[tuple[str, str]]:
    """Read the older grammar's native VLAN onto its trunk, and return
    each such statement that is not translated.

    The grammar of EX switches before ELS states a trunk's native VLAN
    under the unit, ``unit 0 family ethernet-switching native-vlan-id
    <id>`` ("Configure the VLAN identifier to associate with untagged
    packets received on the interface", Juniper, the statement's page
    for EX Series), BESIDE its ``vlan members``: a native VLAN that
    is not a member is carried untagged both ways, and one that is a
    member as well is received untagged and sent tagged (KB17419, for
    non-ELS EX switches).  So the first is the tree's native VLAN,
    put into the trunk's list (``NATIVE_VLAN_AND_THE_LIST`` in
    ``codecs/_helpers.py``: the list is what the trunk carries), and
    the second has no form in the tree: the trunk keeps the VLAN on
    its list, tagged, and the statement is said.  It was not read at
    all, and the trunk's untagged VLAN was lost with nothing said.
    The ELS statement, on the interface itself, is read where it is
    met (``trunk_native_vlan``).

    Returns:
        ``(what is shown, why)`` for each statement not translated,
        in the order of the interfaces: what is shown is the
        interface, and the id in brackets where it is one.
    """
    unread: list[tuple[str, str]] = []
    for name, state in ticked(iface_state.items()):
        word = state.get("unit_native_vlan")
        iface = iface_by_name.get(name)
        if word is None or iface is None:
            continue
        vid = a_tag(word)
        if vid is None:
            unread.append((name, OLDER_NATIVE_NOT_AN_ID))
            continue
        shown = f"{name} ({vid})"
        if iface.switchport_mode != "trunk":
            unread.append((shown, OLDER_NATIVE_NOT_A_TRUNK))
        elif iface.trunk_native_vlan is not None:
            unread.append((shown, OLDER_NATIVE_BESIDE_ITS_OWN))
        elif vid in iface.trunk_allowed_vlans:
            unread.append((shown, OLDER_NATIVE_ON_THE_MEMBERS))
        else:
            # Before the first id greater than it, as
            # ``_helpers.trunk_list_read`` puts it for the platforms
            # that state the untagged VLAN beside the list: a list in
            # rising order stays in rising order.
            listed = iface.trunk_allowed_vlans
            at = next((n for n, held in enumerate(listed) if held > vid), len(listed))
            iface.trunk_native_vlan = vid
            listed.insert(at, vid)
    return unread


def _older_native_rows(unread: list[tuple[str, str]]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for each reason an
    older-grammar ``native-vlan-id`` is not translated
    (:func:`_older_grammar_native`), a few named and the rest counted.

    Returns:
        A row for each reason that has a statement, in the order of
        :data:`OLDER_NATIVE_REASONS`.
    """
    rows: list[str] = []
    for reason in OLDER_NATIVE_REASONS:
        named = [shown for shown, why in unread if why == reason]
        if not named:
            continue
        shown = ", ".join(named[:IN_SEVERAL_SHOWN])
        rest = len(named) - IN_SEVERAL_SHOWN
        if rest > 0:
            shown += f" and {rest} more"
        rows.append(
            f"interfaces {shown}: unit 0 family ethernet-switching "
            f"native-vlan-id -- {reason}, so the statement is not "
            f"translated"
        )
    return rows


def _gateways_by_their_mac(
    intent: CanonicalIntent, irb_state: dict[int, dict[str, Any]],
) -> list[str]:
    """Give the addresses of each IRB unit that is an anycast gateway
    their ``virtual_gateway_address``, and say the other units that
    state a ``mac``.

    Juniper has two ways to put a gateway on every leaf of an
    edge-routed EVPN-VXLAN fabric.  One is ``virtual-gateway-address``,
    beside an address of each leaf's own.  The other gives the IRB unit
    the same address and the same ``mac`` on every leaf, and no other
    word says that it is a gateway.  So a unit with a ``mac`` is read as
    one where the VLAN that names it (``l3-interface irb.<unit>``) has a
    VNI, it has an address, and it states no ``virtual-gateway-address``
    and no VRRP group.

    The MAC of the first is the switch's (``anycast_gateway_mac``),
    unless an address of the config has a gateway beside it: that
    gateway has a MAC of its own, or Junos's.  Any other MAC is the
    address's own.

    Args:
        intent: The tree, with its units folded onto their VLANs.
        irb_state: By unit, what the lines of ``irb`` and the VLANs'
            ``l3-interface`` lines state.

    Returns:
        The row of ``dropped_tier3_sections`` that names the units whose
        MAC is not translated; none where every one is a gateway.
    """
    stated = [(unit, entry) for unit, entry in ticked(irb_state.items()) if "own_mac" in entry]
    if not stated:
        return []
    records = {iface.name: iface for iface in ticked(intent.interfaces)}
    vlans = {vlan.id: vlan for vlan in ticked(intent.vlans)}
    ids: dict[str, int] = {}
    for vlan in ticked(intent.vlans):
        ids.setdefault(vlan.name, vlan.id)
    with_a_vni = {record.vlan_id for record in ticked(intent.vxlan_vnis)}
    others: list[str] = []
    gateways: list[tuple[list[Any], str]] = []
    for unit, entry in ticked(stated):
        unit_record = records.get(f"irb.{unit}" if unit else "irb")
        folded = vlans.get(unit)
        held: list[Any] = []
        if unit_record is not None:
            held = [
                *unit_record.ipv4_addresses,
                *(a for a in unit_record.ipv6_addresses if a.scope == "global"),
            ]
        elif folded is not None:
            held = list(folded.ipv4_addresses)
        if (
            not entry["own_mac"] or not held
            or ids.get(entry.get("vlan_name", "")) not in with_a_vni
            or (unit_record is not None and unit_record.vrrp_groups)
            or any(address.virtual_gateway_address for address in held)
        ):
            others.append(f"irb unit {entry.get('unit', unit)}")
            continue
        gateways.append((held, entry["own_mac"]))
    if gateways and not any(
        address.virtual_gateway_address
        for record in ticked([*intent.interfaces, *intent.vlans])
        for address in (*record.ipv4_addresses, *getattr(record, "ipv6_addresses", ()))
    ):
        intent.anycast_gateway_mac = gateways[0][1]
    for held, mac in ticked(gateways):
        for address in held:
            address.virtual_gateway_address = address.ip
            address.virtual_gateway_mac = mac if mac != intent.anycast_gateway_mac else ""
    if not others:
        return []
    return [
        f"interfaces {a_few_named(others)}: a MAC an IRB unit states (`mac`) "
        "is read only where it is that of an anycast gateway: the unit of a "
        "VLAN that has a VNI, with an address and no other gateway; the MAC "
        "is not translated",
    ]


def _native_units(intent: CanonicalIntent) -> list[str]:
    """Mark the unit a routed device's ``native-vlan-id`` names
    (``dot1q_native``), and return each ``native-vlan-id`` that names
    no unit.

    On a device that is not a switchport (no ``family
    ethernet-switching`` mode) the statement says which unit takes the
    device's untagged frames: "The logical interface on which untagged
    packets are to be received must be configured with the same native
    VLAN ID" (Juniper, "Configuring Tagged Interface with multiple
    tagged vlans and native vlan").  It was kept as the device's
    ``trunk_native_vlan``, a switchport's field: IOS-XE wrote it as
    ``switchport trunk native vlan`` on a routed port, and the other
    targets left it out with nothing said.  A ``native-vlan-id`` with
    no unit of that one tag has no form in the tree, and is said in a
    row (:func:`_no_native_unit_row`).

    Returns:
        ``<device> native-vlan-id <id>`` for each that names no unit,
        in the order of the interfaces.
    """
    units: dict[str, list[CanonicalInterface]] = {}
    for iface in ticked(intent.interfaces):
        device, dot, _unit = iface.name.rpartition(".")
        if dot:
            units.setdefault(device, []).append(iface)
    unplaced: list[str] = []
    for iface in ticked(intent.interfaces):
        if (
            "." in iface.name
            or iface.switchport_mode is not None
            or iface.trunk_native_vlan is None
        ):
            continue
        vid, iface.trunk_native_vlan = iface.trunk_native_vlan, None
        for unit in units.get(iface.name, []):
            if unit.dot1q_vlan == vid and unit.dot1q_inner_vlan is None:
                unit.dot1q_native = True
                break
        else:
            unplaced.append(f"{iface.name} native-vlan-id {vid}")
    return unplaced


def _no_native_unit_row(statements: list[str]) -> list[str]:
    """One row of ``dropped_tier3_sections`` for every routed
    device whose ``native-vlan-id`` names no unit of that one tag
    (:func:`_native_units`), a few named and the rest counted.

    Returns:
        ``[]`` or the one row.
    """
    if not statements:
        return []
    shown = ", ".join(statements[:IN_SEVERAL_SHOWN])
    rest = len(statements) - IN_SEVERAL_SHOWN
    if rest > 0:
        shown += f" and {rest} more"
    return [
        f"interfaces {shown} -- no unit of that one vlan-id is in the "
        f"output to take the device's untagged frames, so the statement is "
        f"not translated"
    ]


def _describe_vlans(intent: CanonicalIntent, descriptions: dict[str, str]) -> None:
    """Give each VLAN of *intent* the description its name was given
    (``set vlans <NAME> description``), the last one read.  A name
    no VLAN of the tree has (a VLAN with no ``vlan-id``) is no
    record, and its description goes nowhere.

    Args:
        intent: The tree, every ``set vlans`` line read.
        descriptions: Each description by the VLAN's name.
    """
    if not descriptions:
        return
    for vlan in intent.vlans:
        if vlan.name in descriptions:
            vlan.description = descriptions[vlan.name]


#: The numbers a VLAN can have.
_VLAN_NUMBERS = range(1, 4095)

#: A routed unit's name: ``irb.<unit>``, or ``vlan.<unit>`` in the
#: older grammar.
_ROUTED_UNIT_RE = re.compile(r"(irb|vlan)\.([0-9]{1,10})")


def _units_by_their_vlans_number(
    intent: CanonicalIntent,
    irb_state: dict[int, dict[str, Any]],
    server_groups: ServerGroups,
    found: _Found,
) -> list[str]:
    """Give each routed unit the number of the VLAN that names it in
    ``l3-interface``, or of the bridge domain that names it in
    ``routing-interface``, everywhere the tree has the unit's name.

    A unit's number is any number the operator picks: Juniper calls it
    arbitrary, and matching it to the VLAN's a convention.  The tree
    knows a VLAN's interface by its number (``irb.101`` is ``Vlan101``
    on the other platforms), and the fold onto the VLAN reads it from
    there.  Up to 0.8.2 the unit's own number was taken for the
    VLAN's: with ``vlan-id 101`` and ``l3-interface irb.5`` the address
    was VLAN 5's on every target.

    A unit whose number another VLAN's unit takes so -- one no VLAN
    names, one of a VLAN with no number of its own, the second of two
    units of one VLAN -- has no number of its own to go by.  It is left
    out, with what refers to it, and said.

    Args:
        intent: The tree with every interface made, none folded yet.
            Changed in place.
        irb_state: By unit, what the lines of ``irb`` and the VLANs'
            ``l3-interface`` lines state.  Keyed again by the number
            each unit now goes by; ``unit`` in an entry is its own.
        server_groups: The DHCP server groups;
            changed likewise.
        found: What the lines stated, the VLANs' and the bridge
            domains' numbers and routed units among it.

    Returns:
        The rows of ``dropped_tier3_sections``: the units that go by
        another number, and those left out.  None where every unit has
        its VLAN's number.
    """
    from ...canonical.transforms import _natural_port_sort_key

    domains = found.bridge_domains
    numbers = {**found.vlans_numbered, **domains.numbers}
    routed = {**found.l3_interfaces, **domains.routed}
    if all(numbers.get(vlan) == _unit_number(unit) for vlan, unit in ticked(routed.items())):
        return []
    numbered = set(numbers.values())
    moves: dict[str, str] = {}
    # The units left out: of a VLAN with no number, of a VLAN whose number
    # another VLAN has, and of no VLAN.
    unnumbered: dict[str, None] = {}
    doubled: dict[str, None] = {}
    idle: dict[str, None] = {}
    taken: set[str] = set()
    for vlan, unit in ticked(routed.items()):
        number = _unit_number(unit)
        if number is None:
            continue
        vid = numbers.get(vlan)
        if vid is None and number not in numbered:
            # A VLAN with no number, whose unit's is no other VLAN's:
            # the VLAN takes it (the fold's stub).
            continue
        name = f"{unit.partition('.')[0]}.{vid}"
        if vid is None or name in taken:
            (unnumbered if vid is None else doubled).setdefault(unit)
            continue
        taken.add(name)
        if name != unit:
            moves[unit] = name
    named = set(routed.values())
    held = [iface.name for iface in ticked(intent.interfaces)]
    held.extend(f"irb.{unit}" for unit in ticked(irb_state))
    # A group can state a unit by a line that no reader takes: its lines are
    # written back, and would be the other unit's.
    held.extend(
        unit
        for body in intent.group_content.values() for line in ticked(body)
        for unit in units_named_in(line)
    )
    for unit in ticked(held):
        if unit in taken and unit not in named:
            idle.setdefault(unit)
    left_out = {**unnumbered, **doubled, **idle}
    if not moves and not left_out:
        return []
    # A group's body is written back between two Junos configs, and names
    # the unit as the tree does.
    group_rows = _rows_of_groups(*rename_units_in_groups(intent, moves, left_out))
    # Unit 0 is held as the device's own record.
    of_unit_0 = {unit[:-2]: name for unit, name in moves.items() if unit.endswith(".0")}
    out = {*left_out, *(unit[:-2] for unit in left_out if unit.endswith(".0"))}
    if out:
        _without_units(intent, out)
        server_groups.rename(lambda unit: None if unit in out else unit)
    names = {**of_unit_0, **moves}
    rewrite_port_names(intent, lambda name: names.get(name, name), units=False)
    intent.interfaces.sort(key=lambda i: _natural_port_sort_key(i.name))
    server_groups.rename(lambda unit: names.get(unit, unit))
    entries = list(irb_state.items())
    irb_state.clear()
    for number, entry in ticked(entries):
        unit = f"irb.{number}"
        if unit not in left_out:
            entry["unit"] = number
            irb_state[_unit_number(moves.get(unit, unit)) or number] = entry
    rows: list[str] = []
    by = "`l3-interface`"
    if domains.routed:
        by = "`l3-interface` or `routing-interface`" if found.l3_interfaces else "`routing-interface`"
    if moves:
        rows.append(
            f"interfaces {a_few_named([f'{unit} -> {name}' for unit, name in moves.items()])}: "
            "a routed unit goes by the number of the VLAN that names it in "
            f"{by}; a statement added to the output by hand names "
            "the unit by that number"
        )
    return rows + _rows_of_units_left_out(by, unnumbered, doubled, idle) + group_rows


def _rows_of_units_left_out(
    by: str, unnumbered: dict[str, None], doubled: dict[str, None], idle: dict[str, None],
) -> list[str]:
    """The rows for the units :func:`_units_by_their_vlans_number` leaves
    out, by the reason for each.

    A unit that a VLAN names routes for that VLAN, so its address is
    missing from the output and its row holds the job ``partial``.  One
    in no VLAN carries no frame, and its row holds none.

    Args:
        by: The statements that name a unit, as a row says them.
        unnumbered: The units of a VLAN or a bridge domain that states
            no number.
        doubled: The units of one whose number another has, as the
            bridge domains of two virtual switches can.
        idle: The units that no VLAN names.
    """
    gone = (
        "so it is not translated, nor is a route, a DHCP group or a "
        "tracked interface that names it"
    )
    no_number = (
        f"the unit has the number of a VLAN whose {by} is another unit, "
        f"and is that of no VLAN with a number of its own, {gone}"
    )
    rows = []
    if unnumbered:
        rows.append(row_that_holds_the_job(f"interfaces {a_few_named(list(unnumbered))}: {no_number}"))
    if doubled:
        rows.append(row_that_holds_the_job(
            f"interfaces {a_few_named(list(doubled))}: the unit's VLAN has "
            "the number of another VLAN, as two virtual switches can each "
            "have one, and the output has one VLAN of a number, with the "
            f"other's unit, {gone}"
        ))
    if idle:
        rows.append(f"interfaces {a_few_named(list(idle))}: {no_number}")
    return rows


def _rows_of_groups(lost: dict[str, int], ranges: list[str], whole: list[str]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for what
    :func:`rename_units_in_groups` took out: which groups and how many
    lines, never what a line says, since it can hold a key."""
    rows = []
    if lost:
        rows.append(
            f"groups {a_few_named([f'{group} ({n} line(s))' for group, n in lost.items()])}: "
            "the lines that name a routed unit that is left out, or a group "
            "with no line left, are not translated"
        )
    if ranges:
        rows.append(
            f"groups {a_few_named(ranges)}: a range of interfaces with a routed "
            "unit in it that goes by another number is not translated, for "
            "the units that keep their number as well"
        )
    if whole:
        rows.append(
            f"groups {a_few_named(whole)}: a condition of a filter or a policy "
            "names a routed unit that is left out, and would match another "
            "one: no line of the group is written back; a filter or policy it "
            "defined can still be named elsewhere"
        )
    return rows


def _unit_number(unit: str) -> int | None:
    """The number of the routed unit *unit* (``irb.5``, ``vlan.5``);
    ``None`` where the name is no such unit's."""
    m = _ROUTED_UNIT_RE.fullmatch(unit)
    return int(m.group(2)) if m else None


def _without_units(intent: CanonicalIntent, units: Container[str]) -> None:
    """Take the interfaces named in *units* out of *intent*, with the
    static routes through one and each VRRP group's track of one."""
    intent.interfaces = [i for i in ticked(intent.interfaces) if i.name not in units]
    intent.static_routes = [
        r for r in ticked(intent.static_routes)
        if r.interface not in units and r.gateway not in units
    ]
    for iface in ticked(intent.interfaces):
        for group in iface.vrrp_groups:
            group.track_interfaces = [t for t in group.track_interfaces if t not in units]
            group.track_decrements = {
                t: cost for t, cost in group.track_decrements.items() if t not in units
            }


def _vlans_of_no_number_row(intent: CanonicalIntent, found: _Found) -> list[str]:
    """One row of ``dropped_tier3_sections`` for the VLANs with no
    number: ``vlan-id none`` or ``all``, a list or a range of them, or
    no ``vlan-id`` at all.  The tree knows a VLAN by its number, so
    such a VLAN is no record of it, nor are its description and its
    VNI.  A few are named and the rest counted.  A VLAN that took its
    number from the unit its ``l3-interface`` names is in the tree,
    and is none of these.

    Args:
        intent: The tree, every line read.
        found: What the lines stated, the names of the VLANs among it.

    Returns:
        ``[]`` or the one row.
    """
    if len(found.vlans_named) == len(found.vlans_numbered):
        return []
    held = {vlan.name for vlan in ticked(intent.vlans)}
    names = [
        name for name in ticked(found.vlans_named)
        if name not in found.vlans_numbered and name not in held
    ]
    if not names:
        return []
    return [
        f"vlans {a_few_named(names)}: no number in `vlan-id` -- the tree "
        "knows a VLAN by its number, so the VLAN is not translated, nor "
        "its description and its VNI",
    ]


def _vnis_of_later_vlans(
    intent: CanonicalIntent, vlan_by_name: dict[str, CanonicalVlan], found: _Found,
) -> None:
    """Record each VNI that was stated ahead of its VLAN's ``vlan-id``.
    A name no VLAN of the tree has (a VLAN with no ``vlan-id``) is no
    record, and neither is its VNI, as its description is none.

    Args:
        intent: The tree, every ``set vlans`` line read.
        vlan_by_name: Its VLANs, by name.
        found: What the lines stated, the VNIs kept by name among it.
    """
    for name, vnis in ticked(found.vnis_of_no_vlan_yet.items()):
        vlan = vlan_by_name.get(name)
        for vni in ticked(vnis):
            if vlan is not None and (vlan.id, vni) not in found.vnis:
                intent.vxlan_vnis.append(CanonicalVxlan(vlan_id=vlan.id, vni=vni))


def _apply_switch_options(tokens: list[str], intent: CanonicalIntent) -> None:
    """GAP-EVPN-2: ``set switch-options vtep-source-interface <NAME>``
    and ``set switch-options vxlan-port <N>`` are switch-level globals
    that apply to every CanonicalVxlan record.  Stash on a scratch
    attribute on *intent*; a post-pass after the dispatcher finishes
    stamps the value onto every CanonicalVxlan record.

    The post-pass is needed (rather than stamping inline) because Junos
    set-form is order-independent — operators sometimes emit
    ``set vlans <NAME> vxlan vni <N>`` BEFORE the corresponding
    ``set switch-options vtep-source-interface <iface>`` line.

    Other sub-paths under ``switch-options`` (route-distinguisher,
    vrf-target, vtep-remote-vtep) are intentionally out of scope for
    cross-vendor translation and parse-and-ignore here.  These are
    EVPN-VXLAN underlay / overlay primitives that Junos QFX expresses
    on a switch-options scope rather than a routing-instances scope —
    semantically related to ``CanonicalRoutingInstance.route_distinguisher``
    / ``rt_imports`` / ``rt_exports`` but bound to the switch-global
    L2 domain rather than to a named L3 VRF.  Cross-vendor targets
    (Arista EOS, Cisco NX-OS) model the same intent under different
    scopes (per-VLAN ``vxlan vrf`` on Arista, per-VRF
    ``address-family ipv4 unicast`` RT-EVPN on NX-OS) and the
    mapping requires deployment-topology context (which switch is
    a leaf, which is a spine, what the VTEP source-loopback should
    be on the target chassis) that the canonical model deliberately
    does not carry.

    This is a documented architectural boundary, not a defect: EVPN
    underlay configuration is platform-deployment data that operators
    re-author on the target chassis after migration — the same way
    Tier-3 firewall / NAT / VPN sections are surfaced as "detected
    but not translated" rather than auto-rendered.  Operators who
    need the values preserved verbatim can capture them in the
    Tier-3 ``raw_sections`` carry-through; that's still wired
    end-to-end via the ``dropped_tier3_sections`` notification
    surface.
    """
    if len(tokens) < 2:
        return
    head = tokens[0]
    if head == "vtep-source-interface":
        # Stash on intent for the post-pass to consume.
        intent._pending_vxlan_source_interface = tokens[1]
        return
    if head == "vxlan-port":
        try:
            port = int(tokens[1])
        except ValueError:
            return
        intent._pending_vxlan_udp_port = port
        return
    # Other switch-options paths — parse-and-ignore.


# ---------------------------------------------------------------------------
# Cluster E.1-B: DHCP-server appliers (modern + legacy grammars)
# ---------------------------------------------------------------------------


def _reading_of(entry: Mapping[str, Any], own: Callable[[], OwnAddresses]) -> Reading:
    """The addresses the pool *entry* hands out, *entry* being what
    :func:`apply_access` or :func:`apply_system_services_dhcp` has
    read of it and *own* the device's own addresses."""
    return pool_reading(
        entry.get("ranges", {}), entry.get("network", ""),
        entry.get("excluded_addresses", {}), entry.get("excluded_ranges", {}), own,
    )


def pool_of_entry(
    entry: Mapping[str, Any], own: Callable[[], OwnAddresses], reading: Reading | None = None,
) -> CanonicalDHCPPool:
    """The tree's record of the pool *entry*, on no interface.

    Args:
        entry: What the parser has read of the pool.
        own: The device's own addresses.
        reading: The addresses it hands out, where they are read already.

    Returns:
        The record; the lease of a pool that states none is the
        model's default.
    """
    if reading is None:
        reading = _reading_of(entry, own)
    pool = CanonicalDHCPPool(
        network=entry.get("network", ""),
        start_ip=reading.start_ip,
        end_ip=reading.end_ip,
        gateway=entry.get("gateway", ""),
        dns_servers=list(entry.get("dns_servers", [])),
        domain_name=entry.get("domain_name", ""),
        more_ranges=[CanonicalDHCPRange(start_ip=low, end_ip=high) for low, high in reading.more],
    )
    if "lease_time" in entry:
        pool.lease_time = entry["lease_time"]
    return pool


def apply_access(
    tokens: list[str],
    dhcp_pool_state: dict[str, dict[str, Any]] | None,
    found: _Found | None = None,
) -> None:
    """Modern Junos DHCP grammar: ``set access address-assignment
    pool <P> family inet ...``.

    Junos doc reference: "Configuring Address-Assignment Pools"
    (Junos OS Network Management Library — address-assignment-pool
    sub-stanza of the access hierarchy).

    Sub-paths recognised on ``family inet``:

    * ``network <CIDR>`` - pool network.
    * ``range <RNAME> low <ip>`` / ``range <RNAME> high <ip>`` -
      the ends of a range, kept by the range's name (a line that sets
      both, ``range <RNAME> low <ip> high <ip>``, as typed, is read
      whole; an end set again replaces the one before, as on the
      device).  The finished parse holds every run of its ranges, the
      largest as the pool's range and the others in ``more_ranges``,
      and a row says a range it cannot read (``dhcp_pools.one_range``).
    * ``excluded-address <ip>`` and ``excluded-range <RNAME> low|high
      <ip>`` - what the pool does not hand out, read as ``range`` is;
      the finished parse takes them out of the pool's range
      (``dhcp_pools.pool_reading``).
    * ``dhcp-attributes router <ip>`` - default gateway.
    * ``dhcp-attributes name-server <ip>`` - DNS server (additive).
    * ``dhcp-attributes maximum-lease-time <sec>`` - lease seconds.
    * ``dhcp-attributes domain-name <name>`` - DNS suffix.

    Other ``family inet6`` / non-DHCP ``access`` sub-paths (profile,
    radius-server) parse-and-ignore — out of Cluster E DHCP scope.

    ``found`` is the per-parse lookup (:class:`_Found`); its ``once``
    appends a value to a list of one record unless the list has it.
    A caller that has none may leave it out.
    """
    if dhcp_pool_state is None:
        return
    # ``address-assignment pool <P> family inet ...``
    if (
        len(tokens) < 5
        or tokens[0] != "address-assignment"
        or tokens[1] != "pool"
    ):
        return
    pool_name = tokens[2]
    rest = tokens[3:]
    # Only the inet family is wired (Cluster E DHCP-only scope; v6
    # DHCP defers to Tier 3).
    if rest[0] != "family" or rest[1] != "inet":
        return
    sub = rest[2:]
    if not sub:
        return
    entry = dhcp_pool_state.setdefault(pool_name, {})
    head = sub[0]
    if head == "network" and len(sub) >= 2:
        entry["network"] = sub[1]
        return
    if head == "range" and len(sub) >= 4:
        ends = {b: v for b, v in zip(sub[2::2], sub[3::2], strict=False) if b in ("low", "high")}
        if ends:
            entry.setdefault("ranges", {}).setdefault(sub[1], {}).update(ends)
        return
    # What the pool does not hand out (Junos 18.1R1 on): an address a
    # line, and ranges by name, read as ``range`` is.
    if head == "excluded-address" and len(sub) >= 2:
        entry.setdefault("excluded_addresses", {})[sub[1]] = None
        return
    if head == "excluded-range" and len(sub) >= 4:
        ends = {b: v for b, v in zip(sub[2::2], sub[3::2], strict=False) if b in ("low", "high")}
        if ends:
            entry.setdefault("excluded_ranges", {}).setdefault(sub[1], {}).update(ends)
        return
    if head == "dhcp-attributes" and len(sub) >= 3:
        attr = sub[1]
        val = sub[2]
        if attr == "router":
            entry["gateway"] = val
            _note_router(entry, val, found)
            return
        if attr == "name-server":
            servers = entry.setdefault("dns_servers", [])
            (found.once if found is not None else Uniques()).add(servers, val)
            return
        if attr == "maximum-lease-time":
            try:
                entry["lease_time"] = int(val)
            except ValueError:
                pass
            return
        if attr == "domain-name":
            entry["domain_name"] = val
            return
    # Other sub-paths (boot-server, propagate-settings, etc.)
    # parse-and-ignore -- Tier 3.


def _note_router(entry: dict[str, Any], router: str, found: _Found | None) -> None:
    """Note a router of a pool, and whether an ``apply-groups`` group
    states it: the tree holds one, the last
    (:func:`.dhcp_pools.more_routers`)."""
    if found is not None:
        routers = entry.setdefault("routers", {})
        routers[router] = routers.get(router, False) or found.in_a_group


def apply_system_services_dhcp(
    tokens: list[str],
    dhcp_pool_state: dict[str, dict[str, Any]] | None,
    server_groups: ServerGroups | None,
    found: _Found | None = None,
) -> None:
    """Two grammars share this entry point:

    * ``services dhcp-local-server group <G> interface <iface>`` --
      modern form group-to-interface binding.  Recorded in
      *server_groups*; resolved into the ``interface`` field of the
      pool that serves it after parse() has read every line.

    * ``services dhcp pool <network> ...`` -- legacy EX 4.x form.
      Each ``set system services dhcp pool <CIDR> ...`` line is a
      flat sub-path that we map onto the same accumulator the
      modern form uses (keyed by the network CIDR).

    ``found`` is the per-parse lookup (:class:`_Found`); its ``once``
    appends a value to a list of one record unless the list has it.
    A caller that has none may leave it out.
    """
    if not tokens:
        return
    if tokens[0] == "dhcp-local-server" and server_groups is not None:
        # ``dhcp-local-server group <G> interface <iface>``
        server_groups.read(
            tokens[1:], round_=found.round if found is not None else 0,
            in_a_group=found is not None and found.in_a_group,
        )
        return
    if tokens[0] == "dhcp" and dhcp_pool_state is not None:
        # Legacy ``services dhcp pool <CIDR> ...`` form.
        if len(tokens) < 4 or tokens[1] != "pool":
            return
        network = tokens[2]
        sub = tokens[3:]
        # Use the network CIDR as the pool key (legacy form has no
        # explicit pool name).  This avoids colliding with modern-form
        # pool names while keeping the same accumulator shape.
        entry = dhcp_pool_state.setdefault(f"_legacy:{network}", {})
        entry.setdefault("network", network)
        head = sub[0]
        if head == "address-range" and len(sub) >= 3:
            # One range, with no name.  Juniper's own example types
            # it on one line (``address-range low <ip> high <ip>``),
            # and an end set again replaces the one before.
            ends = {b: v for b, v in zip(sub[1::2], sub[2::2], strict=False) if b in ("low", "high")}
            if ends:
                entry.setdefault("ranges", {}).setdefault("", {}).update(ends)
            return
        # An address the pool does not hand out, one a line.
        if head == "exclude-address" and len(sub) >= 2:
            entry.setdefault("excluded_addresses", {})[sub[1]] = None
            return
        if head == "router" and len(sub) >= 2:
            entry["gateway"] = sub[1]
            _note_router(entry, sub[1], found)
            return
        if head == "name-server" and len(sub) >= 2:
            servers = entry.setdefault("dns_servers", [])
            (found.once if found is not None else Uniques()).add(servers, sub[1])
            return
        if head == "maximum-lease-time" and len(sub) >= 2:
            try:
                entry["lease_time"] = int(sub[1])
            except ValueError:
                pass
            return
        if head == "domain-name" and len(sub) >= 2:
            entry["domain_name"] = sub[1]
            return


def _apply_routing_instances(
    tokens: list[str], intent: CanonicalIntent, found: _Found | None = None,
) -> None:
    """GAP 6: ``set routing-instances <name> ...`` grammar.

    Supported sub-paths:

    * ``routing-instances <name> instance-type <type>``
    * ``routing-instances <name> route-distinguisher <rd>``
    * ``routing-instances <name> vrf-target target:<rt>``  (both import + export)
    * ``routing-instances <name> vrf-target auto``  (both, as the
      keyword the render writes back)
    * ``routing-instances <name> vrf-target import target:<rt>``
    * ``routing-instances <name> vrf-target export target:<rt>``
    * ``routing-instances <name> interface <iface>``
    * ``routing-instances <name> description "<text>"``
    * ``routing-instances <name> protocols evpn ip-prefix-routes vni <N>``
      — populates :attr:`CanonicalRoutingInstance.l3_vni`.

    Everything else under routing-instances (``protocols bgp``, the
    other ``routing-options``, ``vrf-import``, the VLANs of a virtual
    switch) makes the instance and nothing more, and is a row
    (:data:`_READ`, :func:`_what_no_reader_takes`).
    """
    if len(tokens) < 2:
        return
    ri_name = tokens[0]
    rest = tokens[1:]
    if not rest:
        return

    head = rest[0]

    # Per-VRF static routes (next-hop form) harvest onto
    # CanonicalStaticRoute.vrf and return WITHOUT materialising a
    # routing-instance.  An instance implied solely by a static route
    # carries no canonical metadata (instance-type / RD / RT /
    # interface binding), and inventing an empty one would drift
    # cross-vendor — a Cisco ``ip route vrf X`` source declares no VRF,
    # so cisco -> junos round-trips must not conjure one.  A VRF that
    # ALSO carries instance-type / RD / RT / interface / a non-static
    # ``routing-options`` line still materialises via those paths
    # (Junos set-lines are order-independent).  A next hop, a
    # qualified next hop and a route's preference are read;
    # ``next-table`` and ``discard`` / ``reject`` / ``receive`` are
    # left out and counted, as in the global routing table
    # (:func:`_apply_static_route`), and so is the preference of the
    # block's ``defaults`` (:func:`_apply_static_defaults`).  (v0.2.0
    # — graduates /routing/static-route/vrf from lossy to supported.)
    # The same of ``routing-options rib <name>.inet.0`` and
    # ``<name>.inet6.0`` (:func:`_apply_rib_static_route`).
    if head == "routing-options" and (
        (
            len(rest) >= 4
            and rest[1] == "static"
            and rest[2] == "route"
            and _apply_static_route(rest[3:], ri_name, intent, found)
        )
        or (
            rest[1:3] == ["static", "defaults"]
            and _apply_static_defaults(rest[3:], ri_name, "inet", found)
        )
        or (
            rest[1:2] == ["rib"]
            and _apply_rib_static_route(rest[2:], ri_name, intent, found)
        )
    ):
        return
    # Other routing-options (``autonomous-system`` and the like), and
    # a route's other lines (a route the tree has no form for among
    # them, or of another table, counted above), fall through to
    # routing-instance materialisation + parse-and-ignore below —
    # unchanged from prior behaviour.

    # All other sub-paths describe the routing-instance itself —
    # materialise (or find) it.
    ri = (found or _Found(intent)).instances.get(ri_name)
    if ri is None:
        ri = CanonicalRoutingInstance(name=ri_name)
        intent.routing_instances.append(ri)
    if head == "instance-type" and len(rest) >= 2:
        ri.instance_type = rest[1]
        return
    if head == "route-distinguisher" and len(rest) >= 2:
        ri.route_distinguisher = rest[1]
        return
    if head == "description" and len(rest) >= 2:
        ri.description = rest[1]
        return
    if head == "vrf-target":
        # Three variants: ``target:...`` (both), ``import target:...``,
        # ``export target:...``.
        # Junos derives the target of ``vrf-target auto`` itself: the
        # keyword is what the render writes for a target another
        # platform derives, and is read back as that.
        derived = rest[1:] == ["auto"]
        if derived or (len(rest) >= 2 and rest[1].startswith("target:")):
            rt = "auto" if derived else rest[1][len("target:"):]
            once = (found or _Found(intent)).once
            once.add(ri.rt_imports, rt)
            once.add(ri.rt_exports, rt)
            return
        if (
            len(rest) >= 3
            and rest[1] == "import"
            and rest[2].startswith("target:")
        ):
            rt = rest[2][len("target:"):]
            (found or _Found(intent)).once.add(ri.rt_imports, rt)
            return
        if (
            len(rest) >= 3
            and rest[1] == "export"
            and rest[2].startswith("target:")
        ):
            rt = rest[2][len("target:"):]
            (found or _Found(intent)).once.add(ri.rt_exports, rt)
            return
        return
    if head == "interface" and len(rest) >= 2:
        # Per-interface VRF membership — look up the interface by
        # name (may be a sub-interface like ``ge-0/0/1.0`` or
        # ``irb.100``) and mark it as belonging to this VRF.  If
        # the interface doesn't exist yet (set-line ordering), we
        # resolve later in a post-pass.  For now, stash on a
        # sentinel key so the parse loop can resolve later.
        iface_name = rest[1]
        # Kept as written: whether ``ge-0/0/1.0`` is the port itself
        # or a unit 0 that carries a tag, a record of its own, is
        # known only once every line is read (the post-pass in
        # :func:`parse` resolves it).
        canonical_iface_name = iface_name
        # Stash on the routing-instance record temporarily so the
        # parse() main loop's materialisation pass can apply the
        # vrf field after interfaces materialise.  We use a private
        # mutable list via setattr since pydantic models don't have
        # arbitrary attributes by default — but wait, they DO accept
        # extra attributes via model_config.  Simpler: stash on
        # intent using a private list outside CanonicalIntent.
        # Actually simpler: apply immediately if the interface
        # already materialised; otherwise cache.  In practice Junos
        # emits ``set interfaces ...`` lines BEFORE
        # ``set routing-instances ... interface ...`` so we expect
        # the interface already exists in iface_state — but we only
        # see intent.interfaces (already materialised) here, which
        # won't have happened yet during the dispatch loop.  The
        # parse() loop resolves this AFTER materialisation — see
        # post-pass comment in parse().
        pending = getattr(ri, "_pending_interfaces", None)
        if pending is None:
            pending = []
            # Attach as a model_extra attribute; pydantic v2
            # allows this when Config.model_config permits.  Use
            # object.__setattr__ to bypass validation.
            object.__setattr__(ri, "_pending_interfaces", pending)
        pending.append(canonical_iface_name)
        return
    if (
        len(rest) >= 5
        and rest[0] == "protocols"
        and rest[1] == "evpn"
        and rest[2] == "ip-prefix-routes"
        and rest[3] == "vni"
    ):
        try:
            ri.l3_vni = int(rest[4])
        except ValueError:
            pass
        return
    # Every other sub-path is a row (:func:`_what_no_reader_takes`).


def _apply_routing_options(
    tokens: list[str], intent: CanonicalIntent, found: _Found | None = None,
) -> None:
    """``set routing-options static route <dest>/<prefix> next-hop <gw>``
    (:func:`_apply_static_route`), and the same under ``rib inet.0``
    or ``rib inet6.0`` (:func:`_apply_rib_static_route`); ``static
    defaults preference <n>`` (:func:`_apply_static_defaults`)."""
    if len(tokens) >= 3 and tokens[0] == "static" and tokens[1] == "route":
        _apply_static_route(tokens[2:], "", intent, found)
    elif tokens[:2] == ["static", "defaults"]:
        _apply_static_defaults(tokens[2:], "", "inet", found)
    elif tokens[:1] == ["rib"]:
        _apply_rib_static_route(tokens[1:], "", intent, found)


def _apply_rib_static_route(
    words: list[str], vrf: str, intent: CanonicalIntent,
    found: _Found | None = None,
) -> bool:
    """One ``rib <table> static route`` line of the global table (*vrf*
    empty) or of a routing instance: *words* are what follows ``rib``.

    Juniper's examples put an IPv6 static route under ``rib inet6.0``
    ("set routing-options rib inet6.0 static route ::/0 next-hop ...",
    Example: Configuring IPv6 Static Routes), and "In a routing
    instance, the routing table name must include the routing
    instance name" (rib (Routing Options)): ``<instance>.inet6.0``.
    A route of the main tables -- ``inet.0`` and ``inet6.0``, or the
    instance's own -- is read as :func:`_apply_static_route` reads
    one of ``static``.  A route of any other table (``inet.3``,
    ``inet.2``, a table of another instance) is not a route the
    tree holds: it is counted on *found*, once by VRF, table and
    destination, and left out (:func:`_routes_of_other_tables_row`).
    Up to 0.7.7 no ``rib`` line was read, and such a route of the
    main tables was lost with nothing said.  The ``static defaults``
    of a main table are read as those of ``static`` are, for the
    table's family (:func:`_apply_static_defaults`).

    Returns:
        Whether the line was a line of a route the tree holds.
    """
    if len(words) < 4 or words[1] != "static" or words[2] not in ("route", "defaults"):
        return False
    own = f"{vrf}." if vrf else ""
    family = {f"{own}inet.0": "inet", f"{own}inet6.0": "inet6"}.get(words[0])
    if words[2] == "defaults":
        return family is not None and _apply_static_defaults(words[3:], vrf, family, found)
    if family is not None:
        return _apply_static_route(words[3:], vrf, intent, found)
    if found is not None and "/" in words[3]:
        found.routes_of_other_tables.add((vrf, words[0], words[3]))
    return False


#: The words after ``static route <destination>`` that make a route
#: the tree has no form for, by the kind of row that counts it
#: (Juniper, "static (Routing Options)"): ``next-table`` names "the
#: next routing table to the destination", a table a canonical
#: route cannot name; ``reject`` drops what it matches and answers
#: with an ICMP unreachable, which the tree's route that discards does
#: not, and ``receive`` sends it to the Routing Engine.  ``discard``,
#: which drops it and answers nothing, IS that route (a route out of
#: :data:`~netcanon.migration.canonical.intent.DISCARD_HOP`), and is
#: read by :func:`_apply_static_route`; up to 0.8.2 it was a row.  (A
#: ``qualified-next-hop`` is read too: it is a next hop at a
#: preference of its own.)
_STATIC_ROUTE_KINDS_NOT_HELD: dict[str, str] = {
    "next-table": "next-table",
    "reject": "no-next-hop",
    "receive": "no-next-hop",
}
#: The word of the route that discards (above).
_DISCARD = "discard"
#: How the word of a next hop that is a label-switched path ends:
#: ``lsp-next-hop``, ``static-lsp-next-hop``, ``p2mp-lsp-next-hop``,
#: ``spring-te-lsp-next-hop``.  (``next-hop`` and
#: ``qualified-next-hop``, which name an address, are asked first.)
_A_PATH = "-next-hop"

#: The preference of a static route that states none (Juniper,
#: "preference (Routing Options)": "Default: 5 (for static
#: routes)").
_STATIC_DEFAULT_PREFERENCE = 5

#: The distances the tree holds.  Junos takes a preference of 0 to
#: 4,294,967,295; 0 is "not stated" in the tree, and the other
#: platforms take a distance of at most 255, which a Cisco router
#: does not install (and IOS XR does not take), where Junos
#: installs any preference.
_LOWEST_HELD_PREFERENCE = 1
_HIGHEST_HELD_PREFERENCE = 254


def _preference(word: str) -> int:
    """A preference as the line states it, or -1 for a word that is
    no preference Junos takes (which no distance of the tree is)."""
    if word.isascii() and word.isdigit() and len(word) <= 10:
        return int(word)
    return -1


def _apply_static_route(
    words: list[str], vrf: str, intent: CanonicalIntent,
    found: _Found | None = None,
) -> bool:
    """One ``static route`` line of the global table (*vrf* empty) or
    of a routing instance: *words* are what follows ``route``.

    ``<dest> next-hop <gw>`` and ``<dest> qualified-next-hop <gw>``
    are read as a next hop, and ``<dest> discard`` as the tree's route
    that discards; what a qualified next hop states of its
    own preference and metric, and the route's ``preference <n>``,
    are kept on *found* for :func:`_resolve_static_preferences`.  A
    route of a form the tree has no form for
    (:data:`_STATIC_ROUTE_KINDS_NOT_HELD`) is counted on *found*,
    once by VRF and destination, and is left out.  Any other line of
    a route (``tag``, ``metric``, ``no-readvertise``) is not read, and
    states the route all the same: one no line gives a next hop is
    counted once every line is read
    (:func:`_count_routes_with_no_next_hop`).

    Returns:
        Whether the line was a line of a route the tree holds.
    """
    dest = words[0]
    if "/" not in dest:
        return False
    if found is not None:
        found.stated_routes.add((vrf, dest))
    if len(words) < 2:
        return False
    form = words[1]
    if form == "preference":
        if len(words) < 3:
            return False
        if found is not None:
            found.route_preferences[(vrf, dest)] = _preference(words[2])
        return True
    if form in ("next-hop", "qualified-next-hop"):
        if len(words) < 3:
            return False
        gateway = words[2]
        if form == "qualified-next-hop" and found is not None:
            # "The qualified next-hop preference and metric override
            # the route preference and metric" (Juniper, "Static
            # Route Preferences and Qualified Next Hops").
            own = found.qualified.setdefault((vrf, dest, gateway), [None, False])
            if words[3:4] == ["preference"] and len(words) >= 5:
                own[0] = _preference(words[4])
            elif words[3:4] == ["metric"]:
                own[1] = True
        # De-dup: if GAP 8's two-pass parse or GAP 9b's group-
        # content render replays the same route at both levels,
        # we don't want to double up in the canonical list.
        if (dest, gateway, vrf) not in (found or _Found(intent)).routes:
            intent.static_routes.append(CanonicalStaticRoute(
                destination=dest,
                gateway=gateway,
                interface="",
                vrf=vrf,
            ))
        return True
    if form == _DISCARD and len(words) == 2:
        if (dest, "", vrf) not in (found or _Found(intent)).routes:
            intent.static_routes.append(CanonicalStaticRoute(
                destination=dest, interface=DISCARD_HOP, vrf=vrf,
            ))
        return True
    kind = _STATIC_ROUTE_KINDS_NOT_HELD.get(form)
    if found is None:
        return False
    if kind is not None:
        found.routes_not_held[kind].add((vrf, dest, ""))
    elif form.endswith(_A_PATH):
        found.path_hops.add((vrf, dest, " ".join(words[1:3])))
    return False


def _count_routes_with_no_next_hop(intent: CanonicalIntent, found: _Found) -> None:
    """Count on *found* the static routes a line states and no line
    gives a next hop the tree holds.

    Asked once every line is read and the preferences are resolved: a
    route's lines come in any order.  A route that is in the tree, or
    that another kind of row counts, is not one of them.  A
    label-switched path beside a next hop that IS in the tree is
    counted by itself: the route is in the output, one of its paths is
    not.
    """
    in_the_tree = {(route.vrf, route.destination) for route in ticked(intent.static_routes)}
    counted = {
        (vrf, dest)
        for routes in found.routes_not_held.values() for vrf, dest, _ in ticked(routes)
    }
    for vrf, dest in ticked(found.stated_routes - in_the_tree - counted):
        found.routes_not_held["no-hop-read"].add((vrf, dest, ""))
    for vrf, dest, path in ticked(found.path_hops):
        if (vrf, dest) in in_the_tree:
            found.routes_not_held["path-beside"].add((vrf, dest, path))


def _apply_static_defaults(
    words: list[str], vrf: str, family: str, found: _Found | None = None,
) -> bool:
    """One ``static defaults`` line of the global table (*vrf* empty)
    or of a routing instance, of the routes of *family* (``inet`` or
    ``inet6``): *words* are what follows ``defaults``.

    ``preference <n>`` is the preference of a route of the block that
    states none of its own ("default attributes inherited by all
    newly created static routes", Juniper, "static (Routing
    Options)").
    It is kept on *found* for :func:`_resolve_static_preferences`;
    any other default is not read.

    Returns:
        Whether the line was read.
    """
    if words[:1] != ["preference"] or len(words) < 2:
        return False
    if found is not None:
        found.static_defaults[(vrf, family)] = _preference(words[1])
    return True


def _resolve_static_preferences(intent: CanonicalIntent, found: _Found) -> None:
    """Give each static route of *intent* the distance its lines state.

    A next hop's preference is the qualified next hop's own, else the
    route's ``preference``, else the block's ``defaults``.  Where no
    next hop of a route states one, each keeps the tree's "not
    stated" (0), which a target writes as its own default; where
    some do and some do not, the others are given Junos's own
    default for a static route, 5, so that which of them is the
    backup is the same on every target.

    Two kinds of next hop are left out, and counted on *found*:

    * one at a preference the tree does not hold
      (:data:`_LOWEST_HELD_PREFERENCE` to
      :data:`_HIGHEST_HELD_PREFERENCE`);
    * a qualified next hop that states a metric of its own, at the
      preference of another next hop of the route (the route's own
      next hops are one): the tree holds no such metric, and
      Juniper says that it overrides the route's metric without
      saying whether it decides which next hop of one preference
      is used, so neither reading is written.
    """
    if not (found.route_preferences or found.static_defaults or found.qualified):
        return
    groups: dict[tuple[str, str], list[CanonicalStaticRoute]] = {}
    for route in ticked(intent.static_routes):
        groups.setdefault((route.vrf, route.destination), []).append(route)
    left_out: set[int] = set()
    for (vrf, dest), routes in ticked(groups.items()):
        family = "inet6" if ":" in dest else "inet"
        stated = found.route_preferences.get(
            (vrf, dest), found.static_defaults.get((vrf, family)),
        )
        owns = [found.qualified.get((vrf, dest, route.gateway)) for route in routes]
        preferences = [
            own[0] if own is not None and own[0] is not None else stated
            for own in owns
        ]
        if None in preferences and any(p is not None for p in preferences):
            preferences = [
                _STATIC_DEFAULT_PREFERENCE if p is None else p for p in preferences
            ]
        # How many next hops are at each preference, the route's own
        # next hops counted once.
        at: dict[int | None, int] = {}
        own_counted = False
        for own, preference in zip(owns, preferences, strict=True):
            if own is None:
                if own_counted:
                    continue
                own_counted = True
            at[preference] = at.get(preference, 0) + 1
        for route, own, preference in zip(routes, owns, preferences, strict=True):
            if preference is not None and not (
                _LOWEST_HELD_PREFERENCE <= preference <= _HIGHEST_HELD_PREFERENCE
            ):
                found.routes_not_held["preference"].add((vrf, dest, route.gateway))
                left_out.add(id(route))
            elif own is not None and own[1] and at[preference] > 1:
                found.routes_not_held["qualified-next-hop"].add((vrf, dest, route.gateway))
                left_out.add(id(route))
            else:
                route.metric = preference or 0
    if left_out:
        intent.static_routes = [
            route for route in intent.static_routes if id(route) not in left_out
        ]


def _servers_of_the_global_table(intent: CanonicalIntent, found: _Found) -> list[str]:
    """Leave out of *intent* the DNS, NTP and syslog servers reached in
    a routing instance, and give the rows that count them.

    ``routing-instance <name>`` after a ``name-server``, an ``ntp
    server`` or a ``syslog host`` -- or at the ``syslog`` level, for
    every host that names none -- puts the server in that instance
    (Juniper, "System Logging": a host's own instance first, then
    the ``syslog`` level's, and with neither the default instance
    and inet.0).  A canonical server is an address, written in the
    target's global table, so such a server is one the tree has no
    form for: read past its instance, a ``mgmt_junos`` server was
    written in the global table on every target.  It is left out,
    and one row a kind says how many (``server_elsewhere_rows``).
    The server is in force on the device, so each row is a section.
    """
    held = found.servers_in_an_instance
    if found.syslog_in_an_instance:
        held["syslog"] = set(intent.syslog_servers)
    intent.dns_servers = [s for s in intent.dns_servers if s not in held["name-server"]]
    intent.ntp_servers = [s for s in intent.ntp_servers if s not in held["ntp"]]
    intent.syslog_servers = [s for s in intent.syslog_servers if s not in held["syslog"]]
    form = "routing-instance <name>"
    return [
        *server_elsewhere_rows("system name-server", len(held["name-server"]), form),
        *server_elsewhere_rows("system ntp server", len(held["ntp"]), form),
        *server_elsewhere_rows(
            "system syslog host", len(held["syslog"]),
            "routing-instance <name>, of the host or of syslog",
        ),
    ]


def _trap_hosts_of_the_global_table(intent: CanonicalIntent, found: _Found) -> list[str]:
    """Leave out of *intent* the v1 / v2c trap hosts of a trap group
    that sends its traps elsewhere, and give the row that counts them.

    A trap group's ``destination-port``, ``routing-instance`` and
    ``logical-system`` say where its targets are sent (the
    ``junos-conf-snmp`` YANG module).  A canonical trap host is an
    address and a community, written in the target's global table, to
    port 162, so a host sent to another port, in a routing instance or
    for a logical system is one the tree has no form for: read past
    them, such a host was written on every target where its traps
    reach nothing, in a job that said nothing.  Its hosts are left
    out, and one row says how many, never an address or a group's
    name.  The group is in force on the device, so the row is a
    section.  (A host sent SNMPv3 notifications through such a
    statement is a row of :mod:`.snmp_notify`.)
    """
    if intent.snmp is None or not found.trap_groups_elsewhere:
        return []
    moved = {
        id(host)
        for group in ticked(found.trap_groups_elsewhere)
        for host in found.trap_group_hosts.get(group, ())
    }
    if not moved:
        return []
    intent.snmp.trap_hosts = [
        host for host in intent.snmp.trap_hosts if id(host) not in moved
    ]
    return [
        f"snmp trap-group: {len(moved)} trap host(s) of a group that sends "
        "its traps to a port other than 162, in a routing instance or for "
        "a logical system (destination-port <n>, routing-instance <name>, "
        "logical-system <name>): the tree holds no host's port or "
        "instance, and every output writes a host in the global table, to "
        "port 162; not translated"
    ]


def _routes_of_other_tables_row(routes: set[tuple[str, str, str]]) -> list[str]:
    """The row of ``dropped_tier3_sections`` for the static routes of
    a table other than the main ones (:func:`_apply_rib_static_route`):
    counted, never a table or a destination.  Each is in force on the
    device, so the row is a section, not a statement left out, and it
    holds the job."""
    if not routes:
        return []
    return [row_that_holds_the_job(
        f"routing-options rib: {len(routes)} static route(s) of a "
        "routing table other than inet.0 and inet6.0 (<instance>.inet.0 "
        "and <instance>.inet6.0 in a routing instance): the tree holds "
        "the routes of those tables alone; not translated"
    )]


def _static_routes_not_held_rows(
    routes_not_held: dict[str, set[tuple[str, str, str]]],
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the static routes
    the tree has no form for (:func:`_apply_static_route`): one a
    kind, counted, never a destination.  Each route is in force on
    the device, so each row is a section, not a statement left out,
    and holds the job -- also where the route's other next hops are in
    the output."""
    head = "routing-options static"
    rows = next_hop_elsewhere_rows(
        head, len(routes_not_held["next-table"]), "next-table <table>",
    )
    if routes_not_held["no-next-hop"]:
        rows.append(row_that_holds_the_job(
            f"{head}: {len(routes_not_held['no-next-hop'])} reject or "
            "receive route(s): the tree's route that discards answers "
            "nothing and goes to no Routing Engine; not translated"
        ))
    if routes_not_held["qualified-next-hop"]:
        rows.append(row_that_holds_the_job(
            f"{head}: {len(routes_not_held['qualified-next-hop'])} "
            "qualified next hop(s) with a metric of their own at the "
            "preference of another next hop of the route "
            "(qualified-next-hop <address> metric <n>): the tree holds "
            "no such metric, and whether it decides which of them Junos "
            "uses is not established; not translated"
        ))
    if routes_not_held["preference"]:
        rows.append(row_that_holds_the_job(
            f"{head}: {len(routes_not_held['preference'])} next hop(s) "
            "at a preference the tree does not hold (preference 0, or "
            "255 and above): the tree holds a distance of 1 to 254; "
            "not translated"
        ))
    if routes_not_held["no-hop-read"]:
        rows.append(row_that_holds_the_job(
            f"{head}: {len(routes_not_held['no-hop-read'])} route(s) with "
            "no next hop that is an address (none stated, or a "
            "label-switched path alone, lsp-next-hop <name>): the tree has "
            "no form for one; not translated"
        ))
    if routes_not_held["path-beside"]:
        rows.append(row_that_holds_the_job(
            f"{head}: {len(routes_not_held['path-beside'])} next hop(s) "
            "that are a label-switched path (lsp-next-hop <name>) of a "
            "route with another next hop: the route is in the output "
            "without them; not translated"
        ))
    return rows


#: The ``clients`` entries that, with ``restrict``, refuse every host
#: not granted: ``default restrict``, which Juniper recommends "to deny
#: access to all SNMP clients for which access is not granted", and the
#: whole IPv4 space, which its example restricts for "all other hosts"
#: (Juniper, SNMP Communities).
_EVERY_OTHER_HOST = frozenset({"default", "0/0", "0.0.0.0/0"})

_Network = ipaddress.IPv4Network | ipaddress.IPv6Network

#: The networks that are every host: a list that grants both answers
#: any manager, and is no list.
_EVERY_HOST = frozenset({
    ipaddress.ip_network("0.0.0.0/0"), ipaddress.ip_network("::/0"),
})


def _community_client(
    found: _Found, community: str, address: str, after: list[str],
) -> None:
    """``set snmp community <community> clients <address> [restrict]``.

    An entry with no ``restrict`` grants its network (a bare address is
    one host, the narrowest reading: the pages say an entry is an
    address and a prefix); one of :data:`_EVERY_OTHER_HOST` with
    ``restrict`` closes the list.  Any other ``restrict`` entry, and an
    entry that is not an address, restrict the community in a way the
    tree has no form for -- how Juniper matches a host that two entries
    hold is not stated -- and it is not read.
    """
    if after == ["restrict"] and address in _EVERY_OTHER_HOST:
        found.communities.state(community)
        found.community_closed.add(community)
        return
    if not after:
        try:
            network = ipaddress.ip_network(address, strict=False)
        except ValueError:
            network = None
        if network is not None:
            found.communities.state(community)
            found.community_granted.setdefault(community, set()).add(network)
            return
    found.communities.state(community, why=RESTRICTED)


def _community_clients(
    granted: set[_Network], closed: bool,
) -> tuple[str, list[str] | None]:
    """What a community's ``clients`` entries say of it, for
    :meth:`.._helpers.Communities.state`: why it is not read (``""``
    where it is), and its list.

    With no ``clients`` statement every client may use the community;
    the entries that grant are the list where the list is closed by an
    entry that restricts every other host (*closed*, Juniper, SNMP
    Communities) -- IPv4 first, each in address order and once, host
    bits cleared, and ``None`` where it grants both whole address
    spaces.  A list closed and granting nothing is a community no host
    may query.  A list that grants and is NOT closed is not read: what
    it does to a host it does not hold is not stated, and either
    reading may be wrong.  Where the list is closed by the IPv4 space
    alone, whether an IPv6 manager it does not grant is refused is not
    stated either; the list read refuses it, which answers no host the
    source does not.
    """
    if not closed:
        return RESTRICTED, None
    if _EVERY_HOST.issubset(granted):
        return "", None
    return "", [str(n) for n in sorted(granted, key=lambda n: (n.version, n))]


def _apply_snmp(
    tokens: list[str], intent: CanonicalIntent, found: _Found | None = None,
) -> None:
    """``set snmp community <name> authorization read-only|read-write``
    ``set snmp location "<loc>"``
    ``set snmp contact "<contact>"``
    ``set snmp trap-group <name> targets <ip>``
    ``set snmp v3 usm local-engine user <name> authentication-<proto>
        authentication-key "<key>"``
    ``set snmp v3 usm local-engine user <name> privacy-<proto>
        privacy-key "<key>"``
    ``set snmp v3 vacm security-to-group security-model usm
        security-name <name> group <group>``

    ``found`` is the per-parse lookup (:class:`_Found`), where an
    SNMPv3 user is found by name; a caller that has none may leave it
    out.
    """
    if not tokens:
        return
    head = tokens[0]
    if intent.snmp is None:
        intent.snmp = CanonicalSNMP()
    if head == "community" and len(tokens) >= 2:
        # Every community, read-only unless a statement of it says
        # ``authorization read-write`` (Juniper, ``authorization``).  A
        # ``clients`` entry grants or restricts (:func:`_community_client`);
        # any other statement under it (``client-list-name``, ``view``,
        # ``routing-instance``) restricts it in a way the tree has no
        # form for, and it is not read.
        found = found or _Found(intent)
        rest = tokens[2:]
        if not rest:
            found.communities.state(tokens[1])
        elif rest == ["authorization", "read-only"]:
            found.communities.state(tokens[1], False)
        elif rest == ["authorization", "read-write"]:
            found.communities.state(tokens[1], True)
        elif rest[0] == "clients" and len(rest) in (2, 3):
            _community_client(found, tokens[1], rest[1], rest[2:])
        else:
            found.communities.state(tokens[1], why=RESTRICTED, by=held_by(rest))
    elif head == "location" and len(tokens) >= 2:
        intent.snmp.location = tokens[1]
    elif head == "contact" and len(tokens) >= 2:
        intent.snmp.contact = tokens[1]
    elif (
        head == "trap-group"
        and len(tokens) >= 4
        and tokens[2] == "targets"
    ):
        # ``set snmp trap-group <name> targets <ip>``: the group's name
        # is the community its v1 / v2c traps are sent with (Juniper,
        # "SNMP Traps").
        host = CanonicalSNMPTrapHost(address=tokens[3], community=tokens[1])
        intent.snmp.trap_hosts.append(host)
        (found or _Found(intent)).trap_group_hosts.setdefault(tokens[1], []).append(host)
    elif (
        head == "trap-group"
        and len(tokens) >= 4
        and (
            tokens[2] in ("routing-instance", "logical-system")
            or (tokens[2] == "destination-port" and tokens[3] != TRAP_PORT)
        )
    ):
        # ``destination-port <n>``, ``routing-instance <name>``,
        # ``logical-system <name>``: where the group's traps go (the
        # ``junos-conf-snmp`` YANG module: "SNMP trap receiver port
        # number", "Routing instance for trap destination"), which the
        # tree does not hold.  The group's hosts are left out after the
        # last line, and a row counts them.
        (found or _Found(intent)).trap_groups_elsewhere.add(tokens[1])
    elif head == "view":
        # ``set snmp view <name> oid <oid> include``: read with the
        # notify view that names it (:mod:`.snmp_notify`), and with the
        # group whose access entry names it (:func:`_v3_view`).
        found = found or _Found(intent)
        found.notifications.view(tokens)
        _v3_view(found.v3_groups, tokens)
    elif head == "v3":
        _apply_snmp_v3(tokens[1:], intent, found)


# Junos authentication-* → canonical auth_protocol short form.
_JUNOS_AUTH_MAP = {
    "authentication-md5": "md5",
    "authentication-sha": "sha",
    "authentication-sha224": "sha224",
    "authentication-sha256": "sha256",
    "authentication-sha384": "sha384",
    "authentication-sha512": "sha512",
    "authentication-none": "",
}
# Junos privacy-* → canonical priv_protocol short form.  Junos has no
# ``privacy-aes192`` (the ``junos-conf-snmp`` YANG module of 21.4R1 and
# of 24.2R1); it is read because releases of this codec up to 0.8.2
# wrote it.
_JUNOS_PRIV_MAP = {
    "privacy-des": "des",
    "privacy-3des": "3des",
    "privacy-aes128": "aes128",
    "privacy-aes192": "aes192",
    "privacy-aes256": "aes256",
    "privacy-none": "",
}


def _get_or_create_v3_user(
    snmp: CanonicalSNMP,
    name: str,
    found: _Found | None = None,
) -> Any:
    """Look up the SNMPv3 user record by name, creating a stub if
    absent.  Merging lets the user's auth key, priv key, and VACM
    group binding arrive in any order (``set snmp v3`` lines can be
    scattered across the config).

    ``found`` is the per-parse lookup (:class:`_Found`): with it the
    user is found by name without the users so far being read for
    every ``set snmp v3`` line.  A caller that has none may leave it
    out, and the list is then read once for this call.
    """
    from ...canonical.intent import CanonicalSNMPv3User
    users = found.v3_users if found is not None else GrowingIndex(
        lambda: snmp.v3_users, lambda user: user.name,
    )
    u = users.get(name)
    if u is not None:
        return u
    u = CanonicalSNMPv3User(name=name)
    snmp.v3_users.append(u)
    return u


#: The view statements of a ``vacm access`` entry, as
#: :meth:`~.._helpers.V3Groups.group` takes them.
_V3_VIEW_KINDS = {"read-view": "read", "write-view": "write", "notify-view": "notify"}

#: The security models of a ``vacm access`` entry, and whether a USM
#: user is under it: ``any`` and ``usm``, never ``v1`` or ``v2c``.
_V3_ACCESS_MODELS = {"any": True, "usm": True, "v1": False, "v2c": False}


def _v3_group_access(groups: V3Groups, rest: list[str]) -> None:
    """One ``vacm access`` statement, *rest* after ``access``: what the
    group's USM users may read, write or be sent.

    ``group <g> default-context-prefix security-model <m>
    security-level <l> read-view | write-view | notify-view <v>``
    (Juniper, "Access Privileges for an SNMP Group") names a view of
    the group's, for the users of a model of ``any`` or ``usm``; an
    entry of ``v1`` or ``v2c`` is a community's, and is not read for a
    user.  An entry under a ``context-prefix`` (a routing instance's
    context), and any statement of another shape, binds the group to
    something the tree has no form for (:meth:`.._helpers.V3Groups.other`).
    An entry that names no view yet (an empty level) names none.
    """
    if len(rest) < 2 or rest[0] != "group":
        return
    group, tail = rest[1], rest[2:]
    if not tail:
        return
    if tail[0] != "default-context-prefix":
        groups.other(group)
        return
    tail = tail[1:]
    if not tail:
        return
    if tail[0] != "security-model" or len(tail) < 2 or tail[1] not in _V3_ACCESS_MODELS:
        groups.other(group)
        return
    if not _V3_ACCESS_MODELS[tail[1]]:
        return
    model = tail[1]
    tail = tail[2:]
    if not tail:
        return
    if tail[0] != "security-level" or len(tail) < 2:
        groups.other(group)
        return
    level = tail[1]
    tail = tail[2:]
    if not tail:
        return
    if len(tail) == 2 and tail[0] in _V3_VIEW_KINDS:
        # Each model and level is an entry of its own; a level Junos
        # does not have is kept as written, and given to no user.
        groups.group(
            group, [_V3_VIEW_KINDS[tail[0]], tail[1]],
            entry=f"{model} {level}", level=_V3_ACCESS_LEVELS.get(level, level),
            own_model=model == "usm",
        )
    else:
        groups.other(group)


def _v3_view(groups: V3Groups, tokens: list[str]) -> None:
    """``view <name> oid <oid> include | exclude``, *tokens* after
    ``snmp``: what the view holds (:meth:`.._helpers.V3Groups.view`).
    A statement of another shape, an ``oid`` with neither word among
    them (Juniper's pages state no default), is not read, and the view
    is not taken for every object."""
    if len(tokens) < 2:
        return
    if len(tokens) == 5 and tokens[2] == "oid" and tokens[4] in ("include", "exclude"):
        groups.view(tokens[1], [tokens[3], "included" if tokens[4] == "include" else "excluded"])
    else:
        groups.unread_view(tokens[1])


def _apply_snmp_v3(
    tokens: list[str], intent: CanonicalIntent, found: _Found | None = None,
) -> None:
    """Handle ``set snmp v3 ...`` tails.

    Two families:

    * ``usm local-engine user <name> authentication-<proto>
      authentication-key "<key>"`` and
      ``usm local-engine user <name> privacy-<proto>
      privacy-key "<key>"`` — populate auth / priv fields.
    * ``vacm security-to-group security-model usm security-name
      <name> group <group>`` — populate group on the matching user.

    And the statements that make an SNMPv3 trap host --
    ``target-address``, ``target-parameters``, ``notify`` and ``vacm
    access`` -- are gathered, and read after the last line
    (:class:`~.snmp_notify.V3Notifications`).  What is not read of
    them is a row of the parse, as any other ``set snmp v3`` statement
    no reader takes is.  A ``vacm access`` entry is also what restricts
    a group's users (:func:`_v3_group_access`).

    ``found`` is the per-parse lookup (:class:`_Found`), where a user
    is found by name; a caller that has none may leave it out.
    """
    if intent.snmp is None:
        intent.snmp = CanonicalSNMP()
    if tokens[:1] in (["target-address"], ["target-parameters"], ["notify"]) or (
        tokens[:2] == ["vacm", "access"]
    ):
        found = found or _Found(intent)
        found.notifications.statement(tokens)
        if tokens[:2] == ["vacm", "access"]:
            _v3_group_access(found.v3_groups, tokens[2:])
        return
    # ``usm local-engine user <name> ...``
    if (
        len(tokens) >= 6
        and tokens[0] == "usm"
        and tokens[1] == "local-engine"
        and tokens[2] == "user"
    ):
        name = tokens[3]
        attr = tokens[4]
        # Drop the trailing ``authentication-key`` / ``privacy-key``
        # sentinel if present (``authentication-sha
        # authentication-key "<hash>"`` lands as 6 tokens).
        if attr in _JUNOS_AUTH_MAP and len(tokens) >= 7:
            key_tok = tokens[5]
            key_val = tokens[6]
            # ``authentication-password`` is the leaf the render uses to
            # carry a portable passphrase into Junos (#465); a leaf the
            # render emits but the parser ignores is a silent loss.
            if key_tok in ("authentication-key", "authentication-password"):
                from ..._usm_keys import LOCALISED, PLAINTEXT
                u = _get_or_create_v3_user(intent.snmp, name, found)
                u.auth_protocol = _JUNOS_AUTH_MAP[attr]
                u.auth_passphrase = key_val
                # WHICH leaf carried the value IS the kind: Junos derives the
                # key from ``-password`` and stores ``-key`` already derived.
                u.auth_kind = (
                    PLAINTEXT if key_tok.endswith("-password") else LOCALISED
                )
                return
        if attr in _JUNOS_PRIV_MAP and len(tokens) >= 7:
            key_tok = tokens[5]
            key_val = tokens[6]
            if key_tok in ("privacy-key", "privacy-password"):
                from ..._usm_keys import LOCALISED, PLAINTEXT
                u = _get_or_create_v3_user(intent.snmp, name, found)
                u.priv_protocol = _JUNOS_PRIV_MAP[attr]
                u.priv_passphrase = key_val
                u.priv_kind = (
                    PLAINTEXT if key_tok.endswith("-password") else LOCALISED
                )
                return
        # Bare ``authentication-none`` / ``privacy-none`` (no key
        # follows) — clears the corresponding field.
        if attr == "authentication-none":
            u = _get_or_create_v3_user(intent.snmp, name, found)
            u.auth_protocol = ""
            u.auth_passphrase = ""
            return
        if attr == "privacy-none":
            u = _get_or_create_v3_user(intent.snmp, name, found)
            u.priv_protocol = ""
            u.priv_passphrase = ""
            return
    # ``vacm security-to-group security-model usm security-name <n>
    # group <g>``
    if (
        len(tokens) >= 8
        and tokens[0] == "vacm"
        and tokens[1] == "security-to-group"
        and tokens[2] == "security-model"
        and tokens[3] == "usm"
        and tokens[4] == "security-name"
        and tokens[6] == "group"
    ):
        name = tokens[5]
        group = tokens[7]
        u = _get_or_create_v3_user(intent.snmp, name, found)
        u.group = group


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _apply_vrrp_group_sub(
    target_state: dict[str, Any],
    gid: int,
    mode: str,
    rest_tokens: list[str],
    addr_anchor: tuple[str, int] | None = None,
    once: Uniques | None = None,
) -> None:
    """Dispatch a single ``vrrp-group <gid> <sub-token> <args...>``
    sub-line into the per-group scratch dict stored on
    *target_state* under the ``"vrrp_groups"`` key.

    The scratch dict is keyed by group_id; each entry carries the
    fields a :class:`CanonicalVRRPGroup` needs.  Address anchor
    (the ``(ip, prefix)`` of the parent ``family inet address``
    line) is captured the first time the group is created so the
    render side knows which address line to nest under.

    Junos sub-tokens recognised:

    * ``virtual-address <vip>`` — append to ``virtual_ips``.
      Repeated lines accumulate (Junos supports multiple).
    * ``virtual-inet6-address <vip>`` — append to ``virtual_ipv6s``.
    * ``priority <N>`` — override the default (100).
    * ``preempt`` — set ``preempt=True`` (the default).
    * ``no-preempt`` / ``preempt no`` — set ``preempt=False``.
    * ``accept-data`` — Junos enable-bit; informational, ignored.
    * ``advertise-interval <N>`` — heartbeat seconds.
    * ``fast-interval <ms>`` — the same, in milliseconds, which is how
      version 3 states it; read where it is whole seconds
      (:func:`_fast_interval_seconds`).
    * ``track interface <iface>`` — append to ``track_interfaces``;
      a ``priority-cost <N>`` after it is the interface's entry in
      ``track_decrements``.
    * ``authentication-type <scheme>`` + ``authentication-key
      <val>`` — combined into ``<scheme>:<value>``, which
      :func:`_materialise_vrrp_group` makes the tree's.

    The caller hands this only a statement it reads whole
    (:func:`_a_vrrp_statement_read`); any other is named in a row.

    ``once`` appends a value to a list of the group unless the list
    has it (:class:`.._helpers.Uniques`); the caller's own is handed
    in so that many lines for one group do not each read the list.
    """
    groups = target_state.setdefault("vrrp_groups", {})
    g = groups.setdefault(gid, {
        "group_id": gid,
        "mode": mode,
        "virtual_ips": [],
        "virtual_ipv6s": [],
        "virtual_mac": "",
        "priority": 100,
        "preempt": True,
        "advertisement_interval": 1,
        "authentication": "",
        "track_interfaces": [],
        "description": "",
        "_addr_anchor": addr_anchor,
    })
    if not rest_tokens:
        return
    sub = rest_tokens[0]
    if sub == "virtual-address" and len(rest_tokens) >= 2:
        vip = rest_tokens[1]
        (once if once is not None else Uniques()).add(g["virtual_ips"], vip)
        return
    if sub == "virtual-inet6-address" and len(rest_tokens) >= 2:
        vip = rest_tokens[1]
        (once if once is not None else Uniques()).add(g["virtual_ipv6s"], vip)
        return
    if sub == "priority" and len(rest_tokens) >= 2:
        try:
            g["priority"] = int(rest_tokens[1])
        except ValueError:
            pass
        return
    if sub == "preempt":
        # ``vrrp-group N preempt`` (no further tokens) — the default
        # is preempt=True; a trailing ``hold-time <N>`` is lossy.
        g["preempt"] = True
        return
    if sub in ("no-preempt", "preempt-disable"):
        g["preempt"] = False
        return
    if sub == "advertise-interval" and len(rest_tokens) >= 2:
        try:
            g["advertisement_interval"] = int(rest_tokens[1])
        except ValueError:
            pass
        return
    if sub == "fast-interval":
        seconds = _fast_interval_seconds(rest_tokens)
        if seconds is not None:
            g["advertisement_interval"] = seconds
        return
    if (
        sub == "track"
        and len(rest_tokens) >= 3
        and rest_tokens[1] == "interface"
    ):
        track_iface = rest_tokens[2]
        (once if once is not None else Uniques()).add(g["track_interfaces"], track_iface)
        if len(rest_tokens) == 5 and _a_track_read(rest_tokens):
            g.setdefault("track_decrements", {})[track_iface] = int(rest_tokens[4])
        return
    if sub == "authentication-type" and len(rest_tokens) >= 2:
        scheme = rest_tokens[1]
        existing = g.get("authentication", "")
        existing_value = (
            existing.split(":", 1)[1] if ":" in existing else ""
        )
        g["authentication"] = f"{scheme}:{existing_value}"
        return
    if sub == "authentication-key" and len(rest_tokens) >= 2:
        existing = g.get("authentication", "")
        scheme = (
            existing.split(":", 1)[0] if ":" in existing else "simple"
        )
        g["authentication"] = f"{scheme}:{rest_tokens[1]}"
        return
    if sub == "accept-data":
        # Enable-bit on the group; no canonical equivalent — drop
        # silently (informational; parse-and-ignore).
        return
    if sub == "description" and len(rest_tokens) >= 2:
        # Juniper's syntax has none; this codec wrote one up to 0.8.2.
        g["description"] = rest_tokens[1]
        return


#: Where a unit's IPv6 VRRP groups are gathered: a state of their own,
#: in the shape :func:`_apply_vrrp_group_sub` makes, so that a
#: ``vrrp-inet6-group`` and a ``vrrp-group`` of one id stay apart until
#: the unit is made (:func:`_vrrp_group_of_both`).
_VRRP6 = "vrrp6"

#: The fields of an IRB unit that a VLAN record holds when the unit
#: is folded onto it: its name, its kind and its IPv4 addresses (the
#: VLAN's own, their gateways with them).  A ``vlan-id`` is held as
#: well where it is the VLAN's own id (the renderer writes one).
_A_FOLD_KEEPS = frozenset({"name", "interface_type", "ipv4_addresses"})


def _units_another_record_names(
    intent: CanonicalIntent, server_groups: ServerGroups,
) -> set[str]:
    """The names a static route goes out of, a DHCP group serves, a VTEP
    sends from or a VRRP group tracks."""
    names = {getattr(intent, "_pending_vxlan_source_interface", ""), *server_groups.units()}
    for route in ticked(intent.static_routes):
        names |= {route.gateway, route.interface}
    for iface in ticked(intent.interfaces):
        for group in iface.vrrp_groups:
            names.update(group.track_interfaces, group.track_decrements)
    return names


def _states_more_than_a_vlan_holds(iface: CanonicalInterface, vid: int) -> bool:
    """Whether the IRB unit *iface*, bound to VLAN *vid*, states
    anything a VLAN record does not hold: any field outside
    :data:`_A_FOLD_KEEPS` that is not at its default, but for a
    ``dot1q_vlan`` that is *vid* itself.  Such a unit keeps its
    record.

    Asked of the schema, not of a list of fields typed by hand: the
    list this replaces named the VRF, the description, the IPv6
    addresses, the LAG, the MTUs and the state, and a unit with a
    VRRP group or a DHCP client was folded and lost it, in jobs that
    said ``completed``.
    """
    plain = CanonicalInterface(name=iface.name, dot1q_vlan=iface.dot1q_vlan)
    if iface.dot1q_vlan not in (None, vid):
        return True
    return any(
        getattr(iface, field) != getattr(plain, field)
        for field in CanonicalInterface.model_fields
        if field not in _A_FOLD_KEEPS
    )

#: A group id or a priority of a ``vrrp-inet6-group``: Juniper's range
#: for each is within 0 through 255, in ASCII digits.
_VRRP6_BYTE_RE = re.compile(r"[0-9]{1,3}")

#: An ``inet6-advertise-interval``, in milliseconds (Juniper: 100
#: through 40,000).
_VRRP6_MS_RE = re.compile(r"[0-9]{1,5}")

#: The rows of :func:`_vrrp6_rows`, by what each says of the groups it
#: names.
_VRRP6_NO_ID = (
    "an id that is not one of 0 through 255 -- the group is not read"
)
_VRRP6_UNREAD = (
    "a statement of another kind -- not read, so the group is translated "
    "without it"
)
_VRRP6_INTERVAL = (
    "an inet6-advertise-interval that is not whole seconds -- the tree "
    "holds seconds, so the group is translated without it"
)
_VRRP_FAST_INTERVAL = (
    "a fast-interval that is not whole seconds -- the tree holds "
    "seconds, so the group is translated without it"
)
_VRRP6_DIFFERS = (
    "a priority, preemption, interval or tracking other than the "
    "vrrp-group of the same id states -- the tree holds one group for "
    "both, translated with the vrrp-group's"
)


def _apply_vrrp6_group_sub(
    target_state: dict[str, Any],
    gid_word: str,
    rest: list[str],
    anchor: tuple[str, int],
    where: str,
    once: Uniques | None,
    found: _Found | None,
) -> None:
    """Read one ``vrrp-inet6-group <gid> <sub> <args...>`` line of the
    unit *where* into the unit's IPv6 groups (:data:`_VRRP6`).

    Juniper documents IPv6 VRRP as a ``vrrp-inet6-group`` under a
    ``family inet6 address``, with a range of 0 through 255 for its id.
    Read: ``virtual-inet6-address`` and ``virtual-link-local-address``
    (each an IPv6 virtual address of the group, the link-local one in
    ``fe80::/10``), ``priority``, ``preempt`` / ``no-preempt``,
    ``accept-data`` (no canonical form, as for IPv4), ``track interface
    <name> [priority-cost <cost>]`` (as for IPv4), and
    ``inet6-advertise-interval`` in whole seconds.  Up to 0.8.2 no line
    of the group was read and no row said so: the group was in no tree,
    in a job that said ``completed``.  Anything else is named in a row
    (:func:`_vrrp6_rows`), and the group is read without it.

    Args:
        target_state: The unit's parse state.
        gid_word: The word after ``vrrp-inet6-group``.
        rest: The words after the group id.
        anchor: The ``(ip, prefix)`` of the address the line is under.
        where: The unit's name, for a row.
        once: The parse's :class:`.._helpers.Uniques`.
        found: Where a row is said; ``None`` says nothing.
    """
    def say(label: str, at: str) -> None:
        if found is not None:
            found.vrrp6_unread.setdefault(label, {})[at] = None

    if not (_VRRP6_BYTE_RE.fullmatch(gid_word) and int(gid_word) <= 255):
        say(_VRRP6_NO_ID, f"{where} vrrp-inet6-group")
        return
    gid = int(gid_word)
    at = f"{where} vrrp-inet6-group {gid}"
    six = target_state.setdefault(_VRRP6, {})

    def read(words: list[str]) -> None:
        _apply_vrrp_group_sub(
            six, gid, "vrrp", words, addr_anchor=anchor, once=once,
        )

    sub = rest[0] if rest else ""
    if not rest or rest in (["preempt"], ["no-preempt"], ["accept-data"]):
        read(rest)
        return
    if len(rest) == 2 and sub == "virtual-inet6-address":
        read(rest)
        return
    if len(rest) == 2 and sub == "virtual-link-local-address":
        read(["virtual-inet6-address", rest[1]])
        return
    if (
        len(rest) == 2 and sub == "priority"
        and _VRRP6_BYTE_RE.fullmatch(rest[1]) and int(rest[1]) <= 255
    ):
        read(rest)
        return
    if sub == "track" and _a_track_read(rest):
        read(rest)
        return
    if (
        len(rest) == 2 and sub == "inet6-advertise-interval"
        and _VRRP6_MS_RE.fullmatch(rest[1])
    ):
        milliseconds = int(rest[1])
        if milliseconds and milliseconds % 1000 == 0:
            read(["advertise-interval", str(milliseconds // 1000)])
            return
        read([])
        say(_VRRP6_INTERVAL, at)
        return
    read([])
    say(_VRRP6_UNREAD, at)


def _vrrp_group_of_both(
    name: str,
    gid: int,
    four: dict[str, Any] | None,
    six: dict[str, Any] | None,
    found: _Found | None,
) -> CanonicalVRRPGroup:
    """The group *gid* of the interface *name*, from its ``vrrp-group``
    (*four*) and its ``vrrp-inet6-group`` (*six*), either of which may
    be absent.

    The tree holds one group for an id, with its IPv4 and its IPv6
    virtual addresses, as the other parsers make it (EOS ``vrrp <id>
    ipv6``, IOS-XE ``vrrp <id> ipv6``).  Where Junos states both, the
    IPv6 group's addresses are added to the IPv4 group; a priority,
    preemption, interval or tracking the two state otherwise is named
    in a row, and the IPv4 group's is kept.
    """
    if four is None:
        assert six is not None
        return _materialise_vrrp_group(gid, six)
    group = _materialise_vrrp_group(gid, four)
    if six is None:
        return group
    other = _materialise_vrrp_group(gid, six)
    held = set(group.virtual_ipv6s)
    for vip in other.virtual_ipv6s:
        if vip not in held:
            held.add(vip)
            group.virtual_ipv6s.append(vip)
    settings = (
        group.priority, group.preempt, group.advertisement_interval,
        group.track_interfaces, group.track_decrements,
    )
    if settings != (
        other.priority, other.preempt, other.advertisement_interval,
        other.track_interfaces, other.track_decrements,
    ) and found is not None:
        found.vrrp6_unread.setdefault(_VRRP6_DIFFERS, {})[
            f"{name} vrrp-inet6-group {gid}"
        ] = None
    return group


#: A ``priority-cost``: Juniper's range is 1 through 254.
_VRRP_COST_RE = re.compile(r"[0-9]{1,3}")


def _a_track_read(words: list[str]) -> bool:
    """Whether *words* are ``track interface <name>``, or that and
    ``priority-cost <cost>`` with a cost of 1 through 254, which the
    tree holds (``track_decrements``).  Up to 0.8.2 the cost was not
    held, and a row said so."""
    if len(words) == 3:
        return words[0] == "track" and words[1] == "interface"
    return (
        len(words) == 5 and words[0] == "track" and words[1] == "interface"
        and words[3] == "priority-cost"
        and _VRRP_COST_RE.fullmatch(words[4]) is not None
        and 1 <= int(words[4]) <= 254
    )


#: A priority or an ``advertise-interval`` of a ``vrrp-group``, in
#: ASCII digits; Juniper's range for each is within 0 through 255.
_VRRP_NUMBER_RE = re.compile(r"[0-9]{1,3}")


def _a_fast_interval(words: list[str]) -> bool:
    """Whether *words* are a ``fast-interval`` of a ``vrrp-group``: a
    number of milliseconds, in ASCII digits."""
    return (
        len(words) == 2 and words[0] == "fast-interval"
        and _VRRP6_MS_RE.fullmatch(words[1]) is not None
    )


def _fast_interval_seconds(words: list[str]) -> int | None:
    """The advertisement interval a ``fast-interval`` of a
    ``vrrp-group`` states, in the whole seconds the tree holds, or
    ``None`` for one that is not (:func:`_a_fast_interval`).

    Juniper's "Configuring VRRP" (High Availability guide): under
    ``protocols vrrp version-3`` the interval is set with
    ``fast-interval``, in milliseconds, and ``advertise-interval``
    does not set it.  So ``fast-interval 2000`` is two seconds, and
    ``fast-interval 1500`` is a time the tree cannot hold.
    """
    if not _a_fast_interval(words):
        return None
    milliseconds = int(words[1])
    if milliseconds and milliseconds % 1000 == 0:
        return milliseconds // 1000
    return None


def _a_vrrp_statement_read(words: list[str]) -> bool:
    """Whether :func:`_apply_vrrp_group_sub` reads *words*, the words
    after a ``vrrp-group`` id under ``family inet``, whole.

    Read: ``virtual-address``, ``virtual-inet6-address``, ``priority``
    and ``advertise-interval`` (a number up to 255), a
    ``fast-interval`` of whole seconds (:func:`_fast_interval_seconds`),
    ``preempt`` / ``no-preempt``, ``accept-data`` (no canonical form),
    ``track interface <name>`` with or without a ``priority-cost``
    (:func:`_a_track_read`), ``authentication-type``,
    ``authentication-key`` and ``description``.  Anything else --
    ``preempt hold-time``, a ``fast-interval`` that is not whole
    seconds, ``track route``, ``track priority-hold-time``, a priority
    that is not a number -- the caller names in a row
    (:func:`_vrrp6_rows`).  Up to 0.8.2 such a statement was dropped
    and nothing said so, in a job that said ``completed``.
    """
    if _fast_interval_seconds(words) is not None:
        return True
    if not words or words in (
        ["preempt"], ["no-preempt"], ["preempt-disable"], ["accept-data"],
    ):
        return True
    sub = words[0]
    if len(words) == 2 and sub in (
        "virtual-address", "virtual-inet6-address", "authentication-type",
        "authentication-key", "description",
    ):
        return True
    if (
        len(words) == 2 and sub in ("priority", "advertise-interval")
        and _VRRP_NUMBER_RE.fullmatch(words[1]) is not None
        and int(words[1]) <= 255
    ):
        return True
    return _a_track_read(words)


def _say_a_vrrp_statement(label: str, found: _Found | None, where: str) -> None:
    """Say, in a row of *found* (:func:`_vrrp6_rows`), the group
    *where* for a ``vrrp-group`` statement that is not read."""
    if found is not None:
        found.vrrp6_unread.setdefault(label, {})[where] = None


def _vrrp6_rows(found: _Found) -> list[str]:
    """A row of ``dropped_tier3_sections`` for each kind of
    ``vrrp-inet6-group`` statement not read (:func:`_apply_vrrp6_group_sub`,
    :func:`_vrrp_group_of_both`), and for each kind of ``vrrp-group``
    statement not read: a few groups named, the rest counted, and no
    value."""
    rows = []
    for label, groups in found.vrrp6_unread.items():
        listed = list(groups)
        shown = ", ".join(listed[:IN_SEVERAL_SHOWN])
        rest = len(listed) - IN_SEVERAL_SHOWN
        if rest > 0:
            shown += f" and {rest} more"
        rows.append(f"interfaces {shown}: {label}")
    return rows


def _materialise_vrrp_group(
    gid: int, scratch: dict[str, Any],
) -> CanonicalVRRPGroup:
    """Build a :class:`CanonicalVRRPGroup` from a parse-time scratch
    dict.  Defensive about missing keys (parse-tolerance).
    """
    held = scratch.get("authentication", "")
    return CanonicalVRRPGroup(
        group_id=gid,
        mode=scratch.get("mode", "vrrp"),
        virtual_ips=list(scratch.get("virtual_ips", [])),
        virtual_ipv6s=list(scratch.get("virtual_ipv6s", [])),
        virtual_mac=scratch.get("virtual_mac", ""),
        priority=scratch.get("priority", 100),
        preempt=scratch.get("preempt", True),
        advertisement_interval=scratch.get("advertisement_interval", 1),
        # ``simple`` is ``plain`` in the tree, and a key in the form
        # Junos stores one is marked as that.
        authentication=key_of_junos(*held.split(":", 1)) if held else "",
        track_interfaces=list(scratch.get("track_interfaces", [])),
        track_decrements=dict(scratch.get("track_decrements", {})),
        description=scratch.get("description", ""),
    )


def _infer_iface_type(name: str) -> str:
    """Infer IANA iftype from a Junos interface name."""
    lower = name.lower()
    if lower.startswith(("ge-", "xe-", "et-", "fe-", "mge-", "xle-")):
        return "ianaift:ethernetCsmacd"
    if lower.startswith(("em", "me", "fxp")):
        return "ianaift:ethernetCsmacd"
    if lower.startswith("lo"):
        return "ianaift:softwareLoopback"
    if lower.startswith("ae"):
        return "ianaift:ieee8023adLag"
    if lower.startswith(("irb", "vlan.")):
        return "ianaift:l3ipvlan"
    if lower.startswith(("gr-", "ip-", "st0")):
        return "ianaift:tunnel"
    return ""


def _infer_tunnel_type(name: str) -> str:
    """Infer ``CanonicalInterface.tunnel_type`` from a Junos interface
    name.  Junos encodes the tunnel encapsulation in the name prefix:

    * ``gr-<fpc>/<pic>/<port>``  — GRE tunnel ``ianaift:tunnel`` /
      ``tunnel_type="gre"``
    * ``ip-<fpc>/<pic>/<port>``  — IP-in-IP / IP6-in-IP tunnel
      (``tunnel_type="ipip"``)
    * ``st0[.<unit>]``           — IPsec secure-tunnel logical
      interface (``tunnel_type="ipsec"``)

    Other tunnel-like names (``vt-``, ``mt-``, ``lt-``) fall through
    to empty — those are virtual loopback / multilink / logical
    tunnels with no clean cross-vendor mapping.
    """
    lower = name.lower()
    if lower.startswith("gr-"):
        return "gre"
    if lower.startswith("ip-"):
        return "ipip"
    if lower.startswith("st0"):
        return "ipsec"
    return ""
