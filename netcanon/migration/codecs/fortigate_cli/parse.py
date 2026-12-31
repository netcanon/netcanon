"""
FortiGate CLI parser — recursive block model + per-stanza dispatch.

Extracted from ``codec.py`` during the parse/render split.  Everything
that consumes FortiOS text and produces a ``CanonicalIntent`` lives
here; ``render.py`` holds the reverse path.  ``codec.py`` is now a
thin class that delegates ``parse()`` and ``render()`` to module-level
functions here and in the sibling render module.

Public surface (consumed by codec.py's ``parse()`` method):

* :func:`parse_intent` — one-shot parse entry: raw text in, fully-
  populated :class:`CanonicalIntent` out.
* :func:`without_quoted_values` — the text with the lines of every
  quoted value of several lines emptied, each line keeping its number;
  what the Tier-3 detection and the release are read from.
* ``UNENDED_VALUE_MESSAGE`` — the refusal for a quoted value no later
  line ends.
* ``VDOMS_MESSAGE`` — the refusal for the configuration of a FortiGate
  with virtual domains, which this parser does not read.

A statement is read whole, up to the line whose quote no backslash
escapes (:func:`_statements`), so no line of a quoted value -- a
certificate, a key, a replacement message's HTML -- is a statement of
its own.

Each block at the top of the text that no reader takes has a row of
``dropped_tier3_sections`` -- ``config`` and its path, up to the first
word that is no keyword -- and the statements in no block, or in a
block whose path begins with a word no committed input begins one
with, are counted in one row that shows none of their text
(:func:`_unread_block_rows`).

A static route printed with no ``set dst`` is a default route (the
default FortiOS's ``show`` leaves out), and a route the tree cannot
hold -- disabled, of a VRF other than 0, a blackhole, to an address
object, with a gateway learned from DHCP or PPP, or with neither a
gateway nor a device -- is left out and said (:class:`_RoutesNotHeld`).

An interface in a VRF other than 0 (``set vrf <id>``) keeps its
record, and its addresses, its DHCP client, its VRRP groups, the
DHCP pools on it and the routes out it are left out and said
(:func:`_out_of_their_vrf`): the parser reads no VRF, and in the
global table of the output they would route traffic the source
keeps apart.

An interface's **VRRP groups** are in its ``config vrrp`` and, for
IPv6, in the ``config vrrp6`` of its ``config ipv6``; both are read by
:mod:`.vrrp`.

Internal block model (still importable as ``_parse_blocks`` /
``_prefix_to_mask`` / ``_mask_to_prefix`` for tests that pin the
parser's structural contract):

* :class:`_ConfigBlock` + :class:`_EditBlock` — two-tier container
  model reflecting FortiOS's ``config / edit / set / next / end``
  5-keyword grammar.
* :func:`_parse_blocks` — recursive tokeniser producing a list of
  top-level ``_ConfigBlock`` instances.
* ``_apply_<path>`` functions — one per supported ``config <path>``
  stanza; each mutates the passed-in ``CanonicalIntent`` in-place.

IP mask utilities (shared with the render module):

* :func:`_prefix_to_mask`, :func:`_mask_to_prefix`, :func:`_split_cidr`.

The constants ``_FORTIGATE_LACP_TO_CANONICAL`` + the canonical-to-
FortiGate inverse live here (parse consumes the forward map; render
imports the inverse).  Keeping them together next to the parse
logic avoids the circular-import hazard of splitting them across
both modules.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import shlex
from collections.abc import Collection, Iterator
from typing import ClassVar, Literal, NamedTuple

from ..._bonds import ACTIVE_BACKUP, hash_not_read_row
from ..._filters_in_use import rules_in_force
from ..._radius_secrets import FORTIOS_ENVELOPE
from ..._tier3_detection import filter_rows, left_out_rows, row_that_holds_the_job, unread_block_rows
from ..._time_zones import unread_zone_row, zone_name
from ...canonical.intent import (
    DISCARD_HOP,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRADIUSServer,
    CanonicalRemoteLogin,
    CanonicalSNMP,
    CanonicalSNMPTrapHost,
    CanonicalStaticRoute,
    CanonicalVlan,
)
from ...limits import ticked
from .._helpers import (
    RESTRICTED,
    Communities,
    _is_link_local_v6,
    _mask_to_prefix,
    a_few_named,
    a_tag,
    shown_name,
)
from .._helpers import _prefix_to_mask as _shared_prefix_to_mask
from .._input_shape import detect_input_shape
from .._lost_addresses import LostAddresses
from .._made_addresses import stay_routed
from .._scanner import Body, without_text_bodies
from .._snmp_reach import agent_off, answered_in_part, says_nothing
from ..base import ParseError
from .dhcp_pools import pools_of
from .port_names import classify_port_name
from .snmp_notify import (
    SENT,
    community_answers,
    community_rows,
    community_traps,
    reached_another_way,
    read_notify_hosts,
)
from .snmp_notify import rows as notify_rows
from .switches import switch_rows
from .vlan_heuristics import infer_iface_type as _infer_iface_type
from .vrrp import VrrpFound, read_vrrp_groups
from .zone_index import zone_of_index

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# IP helpers (shared with render.py)
# ---------------------------------------------------------------------------


def _prefix_to_mask(prefix: int) -> str:
    """Convert CIDR prefix length to dotted-decimal mask.

    Thin fortigate-vendor binding over
    :func:`netcanon.migration.codecs._helpers._prefix_to_mask` so the
    dotted-mask range-check + math have a single home (run3
    ``duplicated-prefix-to-mask-fortigate``).  Kept as a no-arg shim so
    the render-side call sites + ``_split_cidr`` API stay stable; raises
    the same :class:`RenderError` on an out-of-range prefix.
    """
    return _shared_prefix_to_mask(prefix, vendor="fortigate_cli")


def _split_cidr(destination: str) -> tuple[str, int]:
    """Accept ``A.B.C.D/N`` OR ``A.B.C.D`` (implicit /32)."""
    if "/" in destination:
        ip, prefix = destination.split("/", 1)
        return ip, int(prefix)
    return destination, 32


def _is_unset_address(ip: str) -> bool:
    """Is this FortiOS's "no address configured" sentinel rather than an address?

    An unconfigured FortiOS interface carries ``set ip 0.0.0.0 0.0.0.0``.  No
    interface can legitimately hold ``0.0.0.0``, so the value is unambiguous
    whatever mask accompanies it, and treating it as real produced
    ``ip address 0.0.0.0/0`` in every target render — rejected by EOS / NX-OS
    / IOS-XE, meaningless on IOS-XR and Junos.

    Deliberately narrow: only the all-zeros host. ``0.0.0.0/0`` as a static
    route DESTINATION is a real default route and is parsed elsewhere
    (:func:`_split_cidr`); this helper must never be applied there.
    """
    return ip.strip() == "0.0.0.0"


# ---------------------------------------------------------------------------
# LACP-mode mapping (parse uses forward; render imports the inverse)
# ---------------------------------------------------------------------------


_FORTIGATE_LACP_TO_CANONICAL = {
    "active": "active",
    "passive": "passive",
    "static": "static",
}
_CANONICAL_MODE_TO_FORTIGATE_LACP = {
    "active": "active",
    "passive": "passive",
    "static": "static",
}
# A bond whose peer needs no aggregate (``active-backup``,
# netcanon.migration._bonds) is no aggregate here: it is a redundant
# interface, in which "traffic only goes over one interface at any
# time" (Fortinet, FortiOS Administration Guide, "Aggregation and
# redundancy").  ``set type redundant`` is read as that LAG and the
# renderer writes it back.


# ---------------------------------------------------------------------------
# Block model
# ---------------------------------------------------------------------------


class _ConfigBlock:
    """One ``config <path> ... end`` block, possibly with ``edit``s.

    May also contain nested ``config`` sub-blocks directly (e.g.
    ``config ntpserver`` inside ``config system ntp``).  Most FortiOS
    sub-tables nest inside an ``edit`` entry, but a few live at the
    config level.
    """

    def __init__(self, config_path: str, line: int = 0) -> None:
        self.config_path: str = config_path
        #: The number of the line its ``config`` statement begins on;
        #: 0 for a block made otherwise than from a text.
        self.line: int = line
        #: How many statements a block at the top holds, its own
        #: ``config`` among them and ``end`` and ``next`` not
        #: (:func:`_read_blocks`); 0 for a block inside another.
        self.statements: int = 0
        self.settings: dict[str, list[str]] = {}
        self.edits: list[_EditBlock] = []
        # Nested config-subtables at the config level.
        self.sub_blocks: list[_ConfigBlock] = []


class _EditBlock:
    """One ``edit <id> ... next`` entry inside a ``config`` block."""

    def __init__(self, edit_id: str) -> None:
        self.edit_id: str = edit_id
        self.settings: dict[str, list[str]] = {}
        # Nested config-subtables (e.g. per-policy sub-tables).
        self.sub_blocks: list[_ConfigBlock] = []


#: ``(\S.*)`` (greedy-to-EOL, anchored on a non-space) NOT ``(.+?)\s*$``:
#: a lazy body whose class overlaps the trailing ``\s*$`` backtracks O(n^2)
#: on ``config <x><run of spaces><non-space>`` (the #337 ReDoS shape).  The
#: consumers ``.strip()`` the capture, so dropping the trailing trim from the
#: pattern is behaviour-identical.
_CONFIG_HEADER_RE = re.compile(r"^config\s+(\S.*)$", re.IGNORECASE)
_EDIT_HEADER_RE = re.compile(r"^edit\s+(\S.*)$", re.IGNORECASE)
#: ``re.DOTALL``: a statement whose quoted value runs over several lines
#: (:func:`_statements`) is one ``set``, its line breaks inside the value.
_SET_RE = re.compile(r"^set\s+(\S+)\s*(.*)$", re.IGNORECASE | re.DOTALL)
_COMMENT_RE = re.compile(r"^\s*#")
#: A double quote, or an escape: a backslash and the character after it,
#: which is never a quote that opens or ends a value (``\"``, ``\\``).
_QUOTE_OR_ESCAPE = re.compile(r'\\.|"')

#: Said of a quoted value that no later line ends.  It quotes nothing of
#: the text: a parse failure is logged.
UNENDED_VALUE_MESSAGE = (
    "fortigate_cli: line {line} opens a quoted value that no later line "
    "ends, so where the value ends, and where the configuration goes on, "
    "cannot be told.  Paste the configuration whole, as the FortiGate "
    "prints it (a backup file, or the output of `show`)."
)


def _quotes(line: str) -> int:
    """How many double quotes of *line* open or end a quoted value.

    A line with no backslash holds no escape, and its quotes are
    counted as they stand: the pattern is for the other lines, and
    every line of a config is asked, twice.
    """
    if "\\" not in line:
        return line.count('"')
    return sum(1 for m in _QUOTE_OR_ESCAPE.finditer(line) if m.group() == '"')


def _leaves_a_value_open(line: str) -> bool:
    """Does *line* open a quoted value that runs on over later lines?

    FortiOS prints a value of several lines -- a replacement message's
    HTML, a certificate, a key, as the captures show -- as it is,
    between its quotes, a quote or a backslash in it escaped with a
    backslash.  A ``#`` line is a comment, whatever it holds.
    """
    return _quotes(line) % 2 == 1 and not _COMMENT_RE.match(line)


def _opens_a_quoted_value(text: str, number: int) -> Body | None:
    """``opens`` for :func:`without_text_bodies`: a quoted value that
    runs on is text, and ends with the line that ends its quote."""
    if not _leaves_a_value_open(text):
        return None
    return Body(ends=lambda line, number: _quotes(line) % 2 == 1)


def without_quoted_values(raw: str) -> str:
    """*raw* with every line of a quoted value that runs over several
    lines made empty, each line keeping its number: what the readers of
    the text other than :func:`_parse_blocks` read.

    A line of a replacement message or a certificate is text, never a
    stanza: read as one, ``config firewall policy`` in an HTML page was
    a row of firewall policies the config did not have.

    Raises:
        ParseError: A quoted value is still open at the end of the text
            (:data:`UNENDED_VALUE_MESSAGE`).
    """
    return without_text_bodies(
        raw, _opens_a_quoted_value, UNENDED_VALUE_MESSAGE,
        codec="fortigate_cli", command="show",
    )


def _statements(raw: str) -> Iterator[str]:
    """Each statement of *raw*: a line, or a line whose quoted value runs
    on, with the lines up to the one that ends the value, joined by line
    feeds.

    Read a line at a time, a line of a value is a statement of its own:
    a replacement message that held ``config system admin`` and ``edit``
    was an administrator, and a line of one that read ``end`` closed the
    block it was in.  Where a value ends is decided as in
    :func:`without_quoted_values`, which refuses a value no line ends --
    and is read first.
    """
    for _, statement in _numbered_statements(raw):
        yield statement


def _numbered_statements(raw: str) -> Iterator[tuple[int, str]]:
    """Each statement of *raw* (:func:`_statements`), with the number of
    the line it begins on, counted from 1."""
    # One iterator, which both loops take lines from.
    lines = enumerate(raw.splitlines(), start=1)
    for number, line in ticked(lines):
        if not _leaves_a_value_open(line):
            yield number, line
            continue
        pieces = [line]
        for _, more in ticked(lines):
            pieces.append(more)
            if _quotes(more) % 2 == 1:
                break
        yield number, "\n".join(pieces)


#: FortiOS release from the ``#config-version`` header, e.g.
#: ``#config-version=FG100E-7.2.13-FW-build1762-...`` → ``7.2.13``.  The
#: model token has no fixed length (FGT70G / FGVM64 / FG100E) but is always
#: alphanumeric, so ``[A-Za-z0-9]+`` matches it exactly up to the hyphen
#: delimiter — deliberately NOT ``\S+?`` (whose overlap with the ``-``
#: delimiter is a polynomial-ReDoS backtracking hazard on hostile input).
_VERSION_RE = re.compile(
    r"#config-version=[A-Za-z0-9]+-(\d+\.\d+\.\d+)", re.MULTILINE
)


def _extract_version(raw: str) -> str:
    """Return the FortiOS release from the ``#config-version`` header.

    Stored as :attr:`CanonicalIntent.source_version` (metadata only); the
    render path does not echo it, so it is informational.  Returns ``""``
    when the header is absent.
    """
    m = _VERSION_RE.search(raw)
    return m.group(1) if m else ""


def _tokenize_set(value: str) -> list[str]:
    """Split a ``set`` value into tokens, honouring quoted strings."""
    value = value.strip()
    if not value:
        return []
    try:
        return shlex.split(value, posix=True)
    except ValueError:
        # Unbalanced quote — fall back to whitespace split.
        return value.split()


def _edit_id(text: str) -> str:
    """The id of an ``edit`` line.

    FortiOS quotes a name as it quotes a ``set`` value, with ``\\`` the
    escape inside the quotes (``edit "a\\"b"`` is ``a"b``), so an id
    that is one token is read as :func:`_tokenize_set` reads a value.
    Anything else -- an unbalanced quote, words with no quotes round
    them -- keeps the old reading: the text, its outer quotes stripped.
    A name in quotes with no escape in it, and an id with no quote and
    no white space, are read without shlex, which makes the same of
    them: every ``edit`` line of a config is read here.
    """
    if "\\" not in text and "'" not in text:
        if len(text) > 1 and text[0] == '"' == text[-1] and text.count('"') == 2:
            return text[1:-1]
        if '"' not in text and not any(c in " \t\r\n" for c in text):
            return text
    try:
        tokens = shlex.split(text, posix=True)
    except ValueError:
        tokens = []
    if len(tokens) == 1:
        return tokens[0]
    return text.strip().strip('"').strip("'")


def _parse_blocks(raw: str) -> list[_ConfigBlock]:
    """Parse a FortiOS CLI text into a list of top-level ``config`` blocks
    (:func:`_read_blocks`, without its count of the statements in none).
    """
    return _read_blocks(raw).blocks


class _Blocks(NamedTuple):
    """The ``config`` blocks at the top of a FortiOS text, and the
    statements in none of them (:func:`_read_blocks`)."""

    #: Each block at the top, in the order its ``end`` comes.
    blocks: list[_ConfigBlock]
    #: How many statements are in no block at the top, and the number of
    #: the line the first of them begins on (0 where there is none).
    in_no_block: int
    first_in_no_block: int
    #: How many ``next`` and ``end`` lines close nothing, and the number
    #: of the first of them (0 where there is none).
    closing_nothing: int = 0
    first_closing_nothing: int = 0


#: Said of a text that stops inside a block.  It quotes nothing of the
#: text: a parse failure is logged.
UNENDED_BLOCK_MESSAGE = (
    "fortigate_cli: line {line} opens a block that no later line ends, "
    "so the text stops inside it: what the block holds after the last "
    "line given, and whether the FortiGate would keep an entry the text "
    "leaves open, cannot be told.  Paste the configuration whole, as the "
    "FortiGate prints it (a backup file, or the output of `show`), each "
    "block ended by its `end`."
)


#: Said of an entry opened inside another entry.  It quotes nothing of
#: the text: a parse failure is logged.
ENTRY_IN_AN_ENTRY_MESSAGE = (
    "fortigate_cli: line {line} opens an entry (`edit`) inside an entry "
    "that no `next` has ended.  FortiOS ends each entry with `next`, and "
    "opens a table inside an entry with `config`, so the text lost a "
    "line, and which entry the lines after it belong to cannot be told.  "
    "Paste the configuration whole, as the FortiGate prints it (a backup "
    "file, or the output of `show`)."
)


def _close(stack: list[_ConfigBlock | _EditBlock], blocks: list[_ConfigBlock]) -> None:
    """Close the container at the top of *stack*: an entry goes to the
    ``edits`` of its block, a block to the ``sub_blocks`` of what holds
    it, or to *blocks* where it is at the top.

    Under an entry there is always a block: an ``edit`` is opened only
    with a block open, and never with an entry innermost
    (:data:`ENTRY_IN_AN_ENTRY_MESSAGE`).
    """
    top = stack.pop()
    parent = stack[-1] if stack else None
    if isinstance(top, _EditBlock):
        if isinstance(parent, _ConfigBlock):
            parent.edits.append(top)
    elif parent is not None:
        # Both _EditBlock and _ConfigBlock have ``sub_blocks``.
        parent.sub_blocks.append(top)
    else:
        blocks.append(top)


def _read_blocks(raw: str) -> _Blocks:
    """The ``config`` blocks at the top of a FortiOS text, and the
    statements read into none of them.

    Nested ``config`` blocks inside an ``edit`` attach to the
    enclosing :class:`_EditBlock.sub_blocks`; otherwise they become
    new top-level entries.

    ``next`` ends the entry (``edit``) that is open; ``end`` ends the
    block that is open, and the entry open in it, which it keeps, as
    FortiOS's own description of the command says.  A ``next`` with a
    block innermost -- no entry open in it -- and an ``end`` with
    nothing open close nothing: they are counted where they are, and
    the entries after them are read.  What FortiOS makes of such a line
    is not established; read as the end of the entry beneath, a stray
    ``next`` lost every entry after it in its table.

    A statement at the top that opens no block -- an ``edit``, a
    ``set``, any other line; a comment and an empty line apart -- is in
    no block and is counted.  An ``edit`` at the top opens nothing: had
    it been kept open, each block after it would have been taken into
    it, out of every reader's reach.  So an ``edit`` is only ever open
    inside a block, and the stack is empty exactly when no block is
    open.

    Raises:
        ParseError: The text stops inside a block
            (:data:`UNENDED_BLOCK_MESSAGE`, naming the line of the block
            at the top that is open).  A FortiGate prints every block
            ended, so such a text was cut short, or lost an ``end``,
            and every block after the lost one was read into it.  Or an
            ``edit`` comes with an entry innermost
            (:data:`ENTRY_IN_AN_ENTRY_MESSAGE`): the text lost a
            ``next``.
    """
    blocks: list[_ConfigBlock] = []

    # Stack of "open containers" — either ``_ConfigBlock`` or
    # ``_EditBlock``.  Top of stack is the one receiving new tokens.
    # Never an ``_EditBlock`` at its bottom, so ``outermost`` is
    # ``stack[0]`` whenever the stack is not empty.
    stack: list[_ConfigBlock | _EditBlock] = []
    outermost = _ConfigBlock("")
    in_no_block = 0
    first_in_no_block = 0
    closing_nothing = 0
    first_closing_nothing = 0

    for number, raw_line in _numbered_statements(raw):
        line = raw_line.strip()
        if not line or _COMMENT_RE.match(line):
            continue

        # Stanza terminators.
        if line == "end" and stack:
            # The entry open in the block, then the block.
            if isinstance(stack[-1], _EditBlock):
                _close(stack, blocks)
            _close(stack, blocks)
            continue
        if line == "next" and stack and isinstance(stack[-1], _EditBlock):
            _close(stack, blocks)
            continue
        if line in ("end", "next"):
            closing_nothing += 1
            first_closing_nothing = first_closing_nothing or number
            continue

        cm = _CONFIG_HEADER_RE.match(line)
        if not stack:
            if cm is None:
                in_no_block += 1
                first_in_no_block = first_in_no_block or number
                continue
            outermost = _ConfigBlock(config_path=_header_path(cm), line=number)
            outermost.statements = 1
            stack.append(outermost)
            continue
        outermost.statements += 1

        if cm:
            stack.append(_ConfigBlock(config_path=_header_path(cm), line=number))
            continue

        em = _EDIT_HEADER_RE.match(line)
        if em:
            if isinstance(stack[-1], _EditBlock):
                raise ParseError(
                    ENTRY_IN_AN_ENTRY_MESSAGE.format(line=number),
                    path=f"line {number}", snippet="",
                )
            edit_id = _edit_id(em.group(1))
            stack.append(_EditBlock(edit_id=edit_id))
            continue

        sm = _SET_RE.match(line)
        if sm:
            key = sm.group(1).strip()
            tokens = _tokenize_set(sm.group(2))
            stack[-1].settings[key] = tokens

    if stack:
        raise ParseError(
            UNENDED_BLOCK_MESSAGE.format(line=outermost.line),
            path=f"line {outermost.line}", snippet="",
        )
    return _Blocks(
        blocks, in_no_block, first_in_no_block, closing_nothing, first_closing_nothing,
    )


def _header_path(header: re.Match[str]) -> str:
    """The path of a ``config`` statement *header* matched, its outer
    quotes taken off."""
    return header.group(1).strip().strip('"').strip("'")


# ---------------------------------------------------------------------------
# Per-stanza dispatchers — one ``_apply_<path>`` per supported
# ``config <path>`` at the top level.
# ---------------------------------------------------------------------------


def _apply_system_global(block: _ConfigBlock, intent: CanonicalIntent) -> None:
    hostname = block.settings.get("hostname")
    if hostname:
        intent.hostname = hostname[0]
    # ``set timezone``: a name of the tz database from FortiOS 7.4.2,
    # an index into FortiOS's own table of zones before it -- read where
    # the config says its release and two published tables name one zone
    # for the index (:mod:`.zone_index`), and otherwise said
    # (:mod:`netcanon.migration._time_zones`).
    timezone = block.settings.get("timezone")
    if timezone:
        written = timezone[0] if len(timezone) == 1 else ""
        if written.isascii() and written.isdigit():
            zone, why = zone_of_index(written, intent.source_version)
        else:
            zone = zone_name(written) if written else None
            why = "not a name of the tz database"
        intent.timezone = zone or ""
        if zone is None:
            intent.dropped_tier3_sections.append(
                unread_zone_row("system global timezone", why),
            )


#: The resolver slots of ``config system dns`` by the address family
#: each takes, in the order the tree keeps them: ``primary`` and
#: ``secondary`` take an IPv4 address, ``ip6-primary`` and
#: ``ip6-secondary`` an IPv6 one (Fortinet's CLI reference, 7.6.6).
#: ``alt-primary`` and ``alt-secondary`` are not read: the reference
#: says neither is "used as a failover DNS server".
RESOLVER_SLOTS: dict[int, tuple[str, str]] = {
    4: ("primary", "secondary"),
    6: ("ip6-primary", "ip6-secondary"),
}


def names_a_resolver(value: str) -> bool:
    """Whether a resolver slot holding *value* names a resolver: any
    value but the unspecified address, which is the slot's default
    (``0.0.0.0``, ``::``) and how a printout of the whole configuration
    says that it holds none.  A value that is no address is kept as it
    stands, for the target's renderer to write or to leave out."""
    try:
        return not ipaddress.ip_address(value).is_unspecified
    except ValueError:
        return True


def _apply_system_dns(block: _ConfigBlock, intent: CanonicalIntent) -> None:
    for slots in RESOLVER_SLOTS.values():
        for slot in slots:
            value = block.settings.get(slot)
            if value and names_a_resolver(value[0]):
                intent.dns_servers.append(value[0])
    # ``set domain "<fqdn>"`` is the FortiOS-native domain-name form
    # inside ``config system dns`` (mirrors render emit at
    # ``fortigate_cli/render.py`` ~line 450).  Without this read the
    # renderer-emitted line was silently dropped on parse, breaking
    # round-trip ``parse(render(tree))`` for ``CanonicalIntent.domain``
    # (Phase 4b finding flagged by 3 agents — arista_eos, opnsense,
    # cisco_iosxe_cli source-side).  A DHCP pool's ``set domain``
    # (read in ``dhcp_pools.py``) targets a different field
    # (``CanonicalDHCPPool.domain_name``, the per-pool search domain)
    # and remains unchanged.
    domain = block.settings.get("domain")
    if domain:
        intent.domain = domain[0]


def _apply_system_ntp(block: _ConfigBlock, intent: CanonicalIntent) -> None:
    for sub in block.sub_blocks:
        if sub.config_path != "ntpserver":
            continue
        for edit in sub.edits:
            server = edit.settings.get("server")
            if server:
                intent.ntp_servers.append(server[0])


def _ipv6_setting(edit: _EditBlock, key: str) -> list[str] | None:
    """The words of an interface's IPv6 setting *key*, or ``None``.

    FortiOS keeps an interface's IPv6 settings in a ``config ipv6`` table
    of its edit.  Up to 0.8.2 this codec's renderer wrote two of them in
    the edit itself, so that form is read as well, and first.
    """
    stated = edit.settings.get(key)
    if stated and stated[0]:
        return stated
    for table in edit.sub_blocks:
        if table.config_path == "ipv6":
            stated = table.settings.get(key)
            if stated and stated[0]:
                return stated
    return None


def _ipv6_address(text: str) -> CanonicalIPv6Address | None:
    """The address *text* (``<address>/<prefix>``) states, or ``None``.

    ``::/0`` is FortiOS's "no address", which an export prints on every
    interface that has none.  An address typed with no prefix length is a
    ``/128``, as FortiOS takes it (Fortinet, "How to configure a secondary
    IPv6 address on an interface").  A link-local address is told by its
    prefix, ``fe80::/10``: FortiOS prints no word for it.
    """
    ip, _, prefix = text.partition("/")
    if ip in ("", "::", "0::"):
        return None
    try:
        return CanonicalIPv6Address(
            ip=ip,
            prefix_length=int(prefix) if prefix else 128,
            scope="link-local" if _is_link_local_v6(ip) else "global",
        )
    except ValueError:
        return None


def _ipv6_addresses(edit: _EditBlock) -> list[CanonicalIPv6Address]:
    """The IPv6 addresses an interface's edit states: ``set ip6-address``,
    and then each entry of ``config ip6-extra-addr``, which is named by
    the address (``edit 2001:db8::1/64``)."""
    stated = [(_ipv6_setting(edit, "ip6-address") or [""])[0]]
    for table in edit.sub_blocks:
        if table.config_path != "ipv6":
            continue
        for extra in table.sub_blocks:
            if extra.config_path == "ip6-extra-addr":
                stated.extend(entry.edit_id for entry in extra.edits)
    found = (_ipv6_address(text) for text in ticked(stated))
    return [address for address in found if address is not None]


def _one_status_a_name(blocks: list[_ConfigBlock], intent: CanonicalIntent) -> None:
    """Give each record of an interface the ``set status`` its edits
    state last.  An interface that is edited again is a second record,
    and an edit that says nothing of the status changes nothing: up to
    0.9.0 a port that is down in its first edit was up in the second."""
    last: dict[str, bool] = {}
    for block in ticked(blocks):
        if block.config_path == "system interface":
            for edit in ticked(block.edits):
                status = edit.settings.get("status")
                if status:
                    last[edit.edit_id] = status[0].lower() == "up"
    for iface in intent.interfaces:
        iface.enabled = last.get(iface.name, iface.enabled)


def _apply_system_interface(  # noqa: C901
    block: _ConfigBlock, intent: CanonicalIntent,
) -> None:
    # Name -> interface index for O(1) LAG member reverse-linking.  Holds
    # exactly the interfaces appended so far (the current ``iface`` is added
    # at the end of each iteration), mirroring the previously-appended set the
    # old ``for prev in intent.interfaces`` scan saw — but O(1) instead of the
    # O(members x interfaces) quadratic that pinned a worker on adversarial
    # thousand-aggregate inputs (2026-07-06 review MEDIUM #30).
    iface_by_name: dict[str, CanonicalInterface] = {}
    # The VRRP groups that watch a destination (``set vrdst``).
    vrrp = VrrpFound(release=intent.source_version)
    # The aggregates that state which headers they hash on (``set
    # algorithm``), which the tree has no field for: a row.
    hashed: list[str] = []
    for edit in ticked(block.edits):
        name = edit.edit_id
        iface = CanonicalInterface(name=name, enabled=True)

        # Its own ``set description`` where it states one, and otherwise
        # its alias (:func:`_alias_beside_a_description`).
        alias = edit.settings.get("alias")
        described = edit.settings.get("description")
        if described and described[0]:
            iface.description = described[0]
        elif alias:
            iface.description = alias[0]

        status = edit.settings.get("status")
        if status:
            # FortiOS uses "up" / "down" for interface admin status.
            iface.enabled = status[0].lower() == "up"

        mtu_tokens = edit.settings.get("mtu")
        if mtu_tokens:
            try:
                iface.mtu = int(mtu_tokens[0])
            except ValueError:
                pass
        # FortiOS uses `set mtu-override enable` + `set mtu N` — we
        # capture mtu regardless; the override flag is not canonically
        # modelled.

        ip_tokens = edit.settings.get("ip")
        if ip_tokens and len(ip_tokens) >= 2:
            ip, mask = ip_tokens[0], ip_tokens[1]
            # ``set ip 0.0.0.0 0.0.0.0`` is FortiOS's "no address
            # configured" encoding — the default an unconfigured interface
            # carries — NOT an address.  Taking it literally produced
            # ``ip address 0.0.0.0/0`` on 18 interfaces of one capture,
            # which EOS / NX-OS / IOS-XE reject outright and which is
            # meaningless on IOS-XR and Junos.  No interface can legitimately
            # hold 0.0.0.0, so the sentinel is unambiguous and is skipped
            # whatever mask accompanies it.
            if not _is_unset_address(ip):
                iface.ipv4_addresses.append(CanonicalIPv4Address(
                    ip=ip,
                    prefix_length=_mask_to_prefix(
                        mask, vendor="fortigate_cli",
                    ),
                ))

        # ``set mode {static | dhcp | pppoe}``: with ``dhcp`` the
        # interface takes its IPv4 address from a DHCP server -- the line
        # the renderer writes for ``dhcp_client``, read back.  ``static``
        # is the default; the tree has no form for ``pppoe``
        # (:func:`_addresses_learned_another_way`).
        mode_tokens = edit.settings.get("mode")
        if mode_tokens and mode_tokens[0].lower().strip('"') == "dhcp":
            iface.dhcp_client = True

        # Additional interface IPs live in a nested ``config secondaryip``
        # sub-table (``set secondary-IP enable`` gates it).  Without this
        # every secondary subnet vanishes on parse — a whole-subnet
        # reachability loss (promotion #3).  Harvest each ``set ip <ip>
        # <mask>`` onto a secondary CanonicalIPv4Address.
        for sub in edit.sub_blocks:
            if sub.config_path != "secondaryip":
                continue
            for sec in sub.edits:
                sec_tokens = sec.settings.get("ip")
                if (
                    sec_tokens
                    and len(sec_tokens) >= 2
                    and not _is_unset_address(sec_tokens[0])
                ):
                    iface.ipv4_addresses.append(CanonicalIPv4Address(
                        ip=sec_tokens[0],
                        prefix_length=_mask_to_prefix(
                            sec_tokens[1], vendor="fortigate_cli",
                        ),
                        is_secondary=True,
                    ))

        # How the interface gets an IPv6 address: ``set ip6-mode {static |
        # dhcp | delegated | pppoe}``, with ``static`` the default, and
        # beside it ``set autoconf enable``, an address made from a
        # router's advertisements (``disable`` is the default).  A DHCPv6
        # client is one whatever ``autoconf`` says.  ``delegated`` (a
        # prefix another interface was given, RFC 3633) and ``pppoe`` have
        # no form in the tree (:func:`_addresses_learned_another_way`).
        ip6_mode = (_ipv6_setting(edit, "ip6-mode") or [""])[0].lower()
        autoconf = (_ipv6_setting(edit, "autoconf") or [""])[0].lower()
        if ip6_mode == "dhcp":
            iface.dhcp_client_v6 = "dhcp6"
        elif autoconf == "enable":
            iface.dhcp_client_v6 = "slaac"

        iface.ipv6_addresses.extend(_ipv6_addresses(edit))

        iface_type = edit.settings.get("type")
        vlanid = edit.settings.get("vlanid")
        parent_iface = edit.settings.get("interface")
        member_tokens = edit.settings.get("member")
        type_value = iface_type[0].lower() if iface_type else ""

        # Real FortiOS configs often omit `set type vlan`, leaving
        # vlanid + interface (parent) as the only VLAN signals.  Treat
        # either form as a VLAN subinterface.  Surfaced by
        # KevinGuenay/fortinet-resources FGT-70G-BRANCH.conf: VL_100
        # has no `set type` line but carries vlanid=100 /
        # interface=LAG_INTERNAL and is unambiguously a VLAN iface.
        looks_like_vlan = (
            type_value == "vlan"
            or (vlanid is not None and parent_iface is not None)
        )
        if looks_like_vlan and vlanid:
            iface.interface_type = "ianaift:l3ipvlan"
            # The interface the VLAN rides on, as the config states it:
            # without it the renderer chose one, and every VLAN of the
            # committed captures came back on another port -- a loopback
            # among them.
            if parent_iface and parent_iface[0]:
                iface.vlan_parent = parent_iface[0]
            try:
                vid = int(vlanid[0])
                # Use the iface name as the canonical VLAN name so the
                # render path can map the iface back to its VLAN id
                # via `_vlan_id_for`.  The alias (set via `set alias`)
                # is the VLAN's label, and its interface's where that
                # has no `set description`.
                intent.vlans.append(CanonicalVlan(
                    id=vid, name=name, description=alias[0] if alias else "",
                ))
            except ValueError:
                pass
        elif type_value in ("aggregate", "redundant"):
            # LAG / 802.3ad bundle, or a redundant interface (one
            # member at a time: an active-backup bond).  Members
            # arrive as a space-separated token list on the `set
            # member` line.
            iface.interface_type = "ianaift:ieee8023adLag"
            members: list[str] = []
            if member_tokens:
                for tok in member_tokens:
                    members.extend(m for m in tok.split() if m)
            if type_value == "redundant":
                mode = ACTIVE_BACKUP
            else:
                lacp_mode = edit.settings.get("lacp-mode")
                mode = _FORTIGATE_LACP_TO_CANONICAL.get(
                    lacp_mode[0].lower() if lacp_mode else "active", "active"
                )
            intent.lags.append(CanonicalLAG(
                name=name,
                members=members,
                mode=mode,
            ))
            if edit.settings.get("algorithm"):
                hashed.append(name)
            # Reverse-link on members we already know about.  Members
            # defined later in the same block will be wired up on the
            # second-pass below.  O(1) name lookup — see iface_by_name.
            for m in members:
                prev = iface_by_name.get(m)
                if prev is not None and prev.lag_member_of is None:
                    prev.lag_member_of = name
        elif type_value in _TYPE_IT_STATES:
            # A port, a loopback or a tunnel is what its ``set type``
            # says, whatever its name: FortiOS names a loopback or a
            # tunnel freely (Fortinet's own loopback is
            # ``Lo-BGP-RID``).  Read by the name's shape, a loopback
            # called ``port1.5`` was a port, and went as a unit of
            # ``port1``.
            iface.interface_type = _TYPE_IT_STATES[type_value]
        else:
            iface.interface_type = _infer_iface_type(name)

        # Its VRRP groups, of both families (:mod:`.vrrp`).
        iface.vrrp_groups.extend(read_vrrp_groups(edit, vrrp))

        intent.interfaces.append(iface)
        iface_by_name[name] = iface
    if hashed:
        intent.dropped_tier3_sections.append(
            hash_not_read_row("config system interface / set algorithm", hashed),
        )
    intent.dropped_tier3_sections.extend([
        *vrrp.rows(), *left_out_rows(vrrp.left_out, rest="disabled-vrrp"),
    ])
    # A member defined AFTER its aggregate's edit is linked by
    # ``_link_lag_members``, once, when every block has been read.


def _link_lag_members(intent: CanonicalIntent) -> None:
    """Stamp ``lag_member_of`` on every member an aggregate names that
    the edit of the aggregate could not: one defined after it, or in
    another ``config system interface`` block.

    Run once, after every block.  It used to run at the end of each
    ``config system interface`` block, over every LAG and every
    interface the config had so far: a config with that block written
    N times read its own interfaces N times over.  Once at the end
    gives each interface the same answer -- the first LAG, in the
    order the config defines them, that names it, unless an edit
    already linked it -- because nothing reads the link in between.
    """
    lag_members: dict[str, str] = {}
    for lag in intent.lags:
        for m in lag.members:
            lag_members.setdefault(m, lag.name)
    have: set[str] = set()
    for iface in intent.interfaces:
        have.add(iface.name)
        if iface.lag_member_of is None and iface.name in lag_members:
            iface.lag_member_of = lag_members[iface.name]
    # A member that ``set member`` names and no ``edit`` of its own
    # configures -- a pasted fragment; FortiOS prints every port -- is
    # given the record an edit with nothing in it would make, so that
    # a target that writes a member from its record writes it.
    for m, lag_name in lag_members.items():
        if m not in have:
            intent.interfaces.append(
                CanonicalInterface(name=m, lag_member_of=lag_name),
            )


def _hardware_switch_members(
    blocks: list[_ConfigBlock], intent: CanonicalIntent,
) -> None:
    """Mark ``hardware_switch_member`` on every interface the config
    lists as a port of a hardware switch.

    FortiOS lists a hardware switch's ports in ``config system
    virtual-switch``: ``edit <switch>``, then ``config port`` and an
    ``edit <port>`` for each (Fortinet, FortiOS 6.4.0 Administration
    Guide, "Hardware switch").  The same page says a port can be
    added only once nothing refers to it and its address is set to
    0.0.0.0/0.0.0.0: a member is a switched port with no address of
    its own.  Membership is read from that listing, never from a
    name.  ``internal1`` or ``lan2`` is a port of the switch on one
    model and a routed port on another, and read by its name such a
    port drew the advisory of a member (``translate_port_names``)
    when the config had given it an address of its own.

    The block is still a row of ``dropped_tier3_sections``
    (:func:`_unread_block_rows`): no target is written a hardware
    switch, and its ports are written as ports.  So is each switch,
    with its ports (:mod:`.switches`).  Not reached: a
    port the listing names that no ``edit`` of ``config system
    interface`` configures has no record, and is marked nowhere; the
    members of a software switch (``config system switch-interface``)
    are not marked.

    Run once, after every block.
    """
    listed: set[str] = set()
    for block in ticked(blocks):
        if block.config_path != "system virtual-switch":
            continue
        for switch in ticked(block.edits):
            for table in ticked(switch.sub_blocks):
                if table.config_path == "port":
                    listed.update(port.edit_id for port in ticked(table.edits))
    if not listed:
        return
    for iface in ticked(intent.interfaces):
        if iface.name in listed:
            iface.hardware_switch_member = True


#: What an interface is typed, by the ``set type`` of its own edit,
#: where that type is one the tree has (a VLAN interface, an aggregate
#: and a redundant interface are read above).  Any other type --
#: ``switch``, ``vap-switch``, ``vdom-link`` and the like -- is typed
#: by the name's shape, as before.
_TYPE_IT_STATES = {
    "physical": "ianaift:ethernetCsmacd",
    "loopback": "ianaift:softwareLoopback",
    "tunnel": "ianaift:tunnel",
}

#: What a parent read as a port is typed, by the type its own edit
#: states.
_PORT_BY_STATED_TYPE = {
    "physical": "ianaift:ethernetCsmacd",
    "aggregate": "ianaift:ieee8023adLag",
    "redundant": "ianaift:ieee8023adLag",
}

#: What a parent read as a port is typed, by its name's kind, where
#: its edit states no type.
_PORT_BY_KIND = {
    "physical": "ianaift:ethernetCsmacd",
    "lag": "ianaift:ieee8023adLag",
}


def _a_vlan_on_a_port_is_a_sub_interface(
    blocks: list[_ConfigBlock], intent: CanonicalIntent,
) -> None:
    """A VLAN interface whose ``set interface`` is a port or an
    aggregate is a routed sub-interface of it.

    ``edit "VL_100"`` / ``set vlanid 100`` / ``set interface
    "LAG_INTERNAL"`` tags the frames of one interface on
    ``LAG_INTERNAL``, and only there: FortiOS takes the same VLAN id
    on another interface as another interface.  So its tag is its
    own (``dot1q_vlan``), it is typed as its parent is, and it makes
    no VLAN record -- the form a sub-interface has in the tree, from
    every parser that reads one.  Read as a VLAN interface, it was an
    SVI and a VLAN no port carried on every target that has the two:
    ``interface Vlan100`` on IOS-XE, ``irb.100`` on Junos, and nothing
    on the aggregate.

    The parent is a port where its own edit says ``set type
    physical``, and an aggregate where it says ``set type
    aggregate`` or ``set type redundant`` without ``set fortilink
    enable``.  A FortiLink
    aggregate carries the VLANs of the FortiSwitches it manages, and
    a hardware or software switch (``set type hard-switch``,
    ``switch``) carries VLANs as a bridge does: a VLAN interface on
    one stays a VLAN interface with its VLAN, and so does one on
    anything else.  One on a VLAN interface (``set vlanid``, whatever
    its name looks like) is a second tag:
    :func:`_a_vlan_on_a_vlan_is_two_tags` reads it, or
    :func:`_tags_with_no_form` leaves it out.  Where the parent's edit states no type, or the
    config has no edit for it, its name decides
    (:func:`.port_names.classify_port_name`: ``port4``, ``wan1``, but
    not ``internal`` or ``lan``, which are switches, nor
    ``fortilink``, the FortiLink interface's own name, which the
    classifier reads as a port).  Decided after every block: an
    aggregate may be defined after the VLAN interfaces on it.
    """
    stated: dict[str, tuple[str, bool]] = {}
    for block in blocks:
        if block.config_path != "system interface":
            continue
        for edit in ticked(block.edits):
            kind = edit.settings.get("type")
            fortilink = edit.settings.get("fortilink")
            stated.setdefault(edit.edit_id, (
                "vlan" if "vlanid" in edit.settings
                else kind[0].lower() if kind else "",
                bool(fortilink) and fortilink[0].lower() == "enable",
            ))
    made: dict[str, list[CanonicalVlan]] = {}
    for vlan in intent.vlans:
        made.setdefault(vlan.name, []).append(vlan)
    taken_out: set[int] = set()
    for iface in ticked(intent.interfaces):
        parent = iface.vlan_parent
        if (
            iface.interface_type != "ianaift:l3ipvlan"
            or not parent or parent == iface.name
            or not made.get(iface.name)
        ):
            continue
        kind, fortilink = stated.get(parent, ("", False))
        if fortilink or (not kind and parent.lower() == "fortilink"):
            continue
        port_type = (
            _PORT_BY_STATED_TYPE.get(kind) if kind
            else _PORT_BY_KIND.get(classify_port_name(parent).kind)
        )
        if port_type is None:
            continue
        # The VLAN record its edit made, the one named after it.
        vlan = made[iface.name].pop(0)
        iface.interface_type = port_type
        iface.dot1q_vlan = vlan.id
        taken_out.add(id(vlan))
    if taken_out:
        intent.vlans = [vlan for vlan in intent.vlans if id(vlan) not in taken_out]


def _a_vlan_on_a_vlan_is_two_tags(
    blocks: list[_ConfigBlock], intent: CanonicalIntent,
) -> None:
    """A VLAN interface on a VLAN interface of one 802.1Q tag on a port
    or an aggregate is a sub-interface of that port with two 802.1Q
    tags.

    Fortinet, "QinQ 802.1Q in 802.1Q": an interface ``set
    vlan-protocol 8021q`` / ``set vlanid 100`` on ``port5``, and on it
    one ``set interface "vlan-8021q"`` / ``set vlanid 200`` -- "supported
    for FortiGate VM models".  ``vlan-protocol`` is ``8021q`` where the
    edit does not state it (FortiOS CLI reference, ``config system
    interface``: its Default).  So such an interface is typed as the
    port is, the outer interface's tag outside (``dot1q_vlan``) and its
    own inside (``dot1q_inner_vlan``), on the PORT -- the tree every
    parser that reads such a unit makes of it -- and makes no VLAN.
    Read as a VLAN interface, it was the SVI of its inner tag and a
    VLAN no port carried; since then it was left out.

    Both tags have to be 802.1Q tags of 1-4094, and the outer interface
    one tag on a port or an aggregate (:func:`_a_vlan_on_a_port_is_a_sub_interface`
    has typed it so).  Any other -- an 802.1ad tag on either, a third
    tag, a tag on a switch's VLAN interface -- is left to
    :func:`_tags_with_no_form`, which leaves it out and says so.
    """
    protocol_of: dict[str, str] = {}
    for block in blocks:
        if block.config_path != "system interface":
            continue
        for edit in ticked(block.edits):
            if "vlanid" in edit.settings:
                protocol = edit.settings.get("vlan-protocol")
                protocol_of.setdefault(
                    edit.edit_id, protocol[0].lower() if protocol else "8021q",
                )
    named: dict[str, CanonicalInterface] = {}
    for iface in intent.interfaces:
        named.setdefault(iface.name, iface)
    made: dict[str, list[CanonicalVlan]] = {}
    for vlan in intent.vlans:
        made.setdefault(vlan.name, []).append(vlan)
    taken_out: set[int] = set()
    for iface in ticked(intent.interfaces):
        outer = named.get(iface.vlan_parent or "")
        if (
            iface.interface_type != "ianaift:l3ipvlan"
            or outer is None or outer is iface or not made.get(iface.name)
            or protocol_of.get(iface.name) != "8021q"
            or protocol_of.get(outer.name) != "8021q"
            or outer.interface_type == "ianaift:l3ipvlan"
            or outer.dot1q_vlan is None or outer.dot1q_inner_vlan is not None
            or not 1 <= outer.dot1q_vlan <= 4094
            or not 1 <= made[iface.name][0].id <= 4094
        ):
            continue
        vlan = made[iface.name].pop(0)
        iface.interface_type = outer.interface_type
        iface.vlan_parent = outer.vlan_parent
        iface.dot1q_vlan, iface.dot1q_inner_vlan = outer.dot1q_vlan, vlan.id
        taken_out.add(id(vlan))
    if taken_out:
        intent.vlans = [vlan for vlan in intent.vlans if id(vlan) not in taken_out]


def _alias_beside_a_description(blocks: list[_ConfigBlock], intent: CanonicalIntent) -> list[str]:
    """Keep the alias of each interface that has a ``set description``
    beside the tree (``_alias``), ``""`` where it has none, and give the
    row that names those whose alias is not translated.

    The tree has one text for an interface, and it is the description;
    the FortiOS renderer writes the two lines back as they were.  A VLAN
    interface's alias is its VLAN's label, and is said only where the
    tree has no such VLAN (:func:`_a_vlan_on_a_port_is_a_sub_interface`).
    An alias the description begins with is kept and not said: another
    target has its words in the description.
    """
    kept = {iface.name: iface for iface in intent.interfaces}
    labelled = {vlan.name for vlan in intent.vlans if vlan.description}
    names: list[str] = []
    for block in blocks:
        if block.config_path != "system interface":
            continue
        for edit in ticked(block.edits):
            alias = edit.settings.get("alias") or [""]
            described = edit.settings.get("description") or [""]
            if not described[0] or edit.edit_id not in kept:
                continue
            kept[edit.edit_id]._alias = alias[0]
            if not described[0].startswith(alias[0]) and edit.edit_id not in labelled:
                names.append(edit.edit_id)
    return [
        f"config system interface edit {a_few_named(names)}: set alias beside a "
        "set description: the description is translated, and the alias is "
        "written onto a FortiOS target only"
    ] if names else []


#: How an interface gets its address, by the word of ``set mode`` and
#: ``set ip6-mode``, where the tree has no form for it.  Another word is a
#: way that is not read.
_BY_A_WAY_NOT_HELD: dict[str, str] = {
    "pppoe": "by PPPoE",
    "delegated": "from the prefix another interface is given",
}


def _addresses_learned_another_way(
    blocks: list[_ConfigBlock], intent: CanonicalIntent,
) -> list[str]:
    """The rows for the interfaces that get an address in a way the tree
    has no form for (``set mode pppoe``, ``set ip6-mode delegated``).  The
    last word an interface states is the one in force.  An address beside
    it (``set ip``) is translated as before: Fortinet's CLI reference does
    not say whether it is in use then."""
    modes: dict[tuple[str, str], str] = {}
    for block in ticked(blocks):
        if block.config_path != "system interface":
            continue
        for edit in ticked(block.edits):
            for family, stated in (
                ("IPv4", edit.settings.get("mode")), ("IPv6", _ipv6_setting(edit, "ip6-mode")),
            ):
                if stated and stated[0]:
                    modes[edit.edit_id, family] = stated[0].lower().strip('"')
    is_on = {iface.name: iface.enabled for iface in intent.interfaces}
    lost = LostAddresses()
    lose_theirs: set[str] = set()
    for (name, family), mode in ticked(modes.items()):
        if mode not in ("static", "dhcp"):
            way = _BY_A_WAY_NOT_HELD.get(mode, "in a way that is not read")
            lost.add(
                f"config system interface edit {shown_name(name)}",
                f"takes its {family} address {way}", on=is_on.get(name, True),
            )
            lose_theirs.add(name)
    stay_routed(intent.interfaces, lose_theirs)
    return lost.rows()


def _tags_with_no_form(blocks: list[_ConfigBlock], intent: CanonicalIntent) -> list[str]:
    """Leave out each VLAN interface whose tag the tree has no form
    for, and say which.

    The tree's tags are 802.1Q tags.  ``set vlan-protocol 8021ad``
    makes the VLAN interface's tag an 802.1ad service tag (FortiOS
    prints ``set vlan-protocol 8021q`` for one that is not), and a
    VLAN interface whose ``set interface`` is another VLAN interface
    is a second tag: "QinQ (802.1ad) allows multiple VLAN tags to be
    inserted into a single frame", the outer one a provider tag
    (Fortinet, FortiOS Administration Guide, "QinQ").  Two 802.1Q tags
    on a port are read (:func:`_a_vlan_on_a_vlan_is_two_tags`); a second
    tag on an 802.1ad tag, a third tag, or a tag on a switch's VLAN
    interface has no form in the tree.  Read as one tag, each was
    another interface on every target, in jobs that said
    ``completed``.  A ``set vlanid`` that is no VLAN id (0, 4095)
    made no VLAN, and its interface was one of no tag.  So each is
    left out -- with its VLAN record and
    its addresses, and a VLAN interface on one of them with it -- and
    a row for each reason names a few and counts the rest.  A route
    or a DHCP server that names it keeps the name, as one that names
    any interface the tree does not have does.

    Returns:
        The rows of ``dropped_tier3_sections``.
    """
    service: set[str] = set()
    tagged: set[str] = set()
    no_id: set[str] = set()
    for block in blocks:
        if block.config_path != "system interface":
            continue
        for edit in ticked(block.edits):
            if "vlanid" not in edit.settings:
                continue
            tagged.add(edit.edit_id)
            vlanid = edit.settings["vlanid"]
            if a_tag(vlanid[0] if vlanid else "") is None:
                no_id.add(edit.edit_id)
            protocol = edit.settings.get("vlan-protocol")
            if protocol and protocol[0].lower() == "8021ad":
                service.add(edit.edit_id)
    left_out: dict[str, list[str]] = {reason: [] for reason in _NO_FORM}
    for iface in ticked(intent.interfaces):
        if iface.name not in tagged or (
            iface.interface_type != "ianaift:l3ipvlan" and iface.dot1q_vlan is None
        ):
            continue
        if iface.name in no_id:
            left_out["id"].append(iface.name)
        elif iface.name in service:
            left_out["service"].append(iface.name)
        elif iface.vlan_parent in tagged and iface.vlan_parent != iface.name:
            left_out["stack"].append(iface.name)
    gone = {name for names in left_out.values() for name in names}
    if gone:
        intent.interfaces = [i for i in intent.interfaces if i.name not in gone]
        intent.vlans = [vlan for vlan in intent.vlans if vlan.name not in gone]
    return [
        f"config system interface edit {a_few_named(names)}: "
        f"{_NO_FORM[reason]}, so the interface is not translated"
        for reason, names in left_out.items() if names
    ]


#: Why a VLAN interface is left out (:func:`_tags_with_no_form`).
_NO_FORM = {
    "id": "set vlanid -- a number that is no VLAN id, 1 to 4094",
    "service": (
        "set vlan-protocol 8021ad -- an 802.1ad service tag, not an "
        "802.1Q tag"
    ),
    "stack": (
        "set interface <a VLAN interface> that is not one 802.1Q tag "
        "on a port or an aggregate -- a tag on an 802.1ad tag, a third "
        "tag, or a tag on a switch's VLAN interface"
    ),
}


def _apply_snmp_sysinfo(
    block: _ConfigBlock, intent: CanonicalIntent,
) -> None:
    """Parse ``config system snmp sysinfo`` — contact + location + desc."""
    contact = block.settings.get("contact-info")
    location = block.settings.get("location")
    if contact or location:
        if intent.snmp is None:
            intent.snmp = CanonicalSNMP()
        if contact:
            intent.snmp.contact = contact[0]
        if location:
            intent.snmp.location = location[0]


def _apply_snmp_community(
    block: _ConfigBlock, intent: CanonicalIntent,
) -> None:
    """Parse ``config system snmp community`` — community strings +
    trap host sub-tables.

    Every community is read, and read-only: "The FortiGate SNMP
    implementation is read-only" (Fortinet, SNMP), so FortiOS has no
    form for write access.  A community's ``config hosts`` table is two
    lists in one, by each entry's ``host-type`` (Fortinet, ``config
    system snmp community``; ``any`` where none is set):

    * the managers that may QUERY the community -- a manager has to be
      within an entry's address or range (Fortinet, "SNMP access to
      FortiGate"), and an entry of ``trap`` is not answered -- which are
      the community's ``clients``, in address order.  An entry of the
      whole address space (``0.0.0.0 0.0.0.0``) lets any manager query,
      and the community has no list (``None``).  A table with no entry
      that may query is a community no host may query (``[]``): no
      Fortinet page found says what a community with no hosts answers,
      and the reading that answers fewer is taken;
    * the hosts its traps go to -- an entry of ``any`` or ``trap`` that
      is one address, since "No traps will be sent when IP type is
      subnet" -- which are the tree's trap hosts, each sent the record's
      name.  An entry of ``trap`` that is a subnet does nothing, and a
      row counts it.

    An entry the parser cannot read as an address and a mask, or of a
    ``host-type`` it does not know, restricts the community in a way it
    cannot say: the community is left out, its hosts with it, and a row
    counts it.  ``config hosts6`` (IPv6 managers) is not read, and a row
    counts its entries: the community is then answered from fewer hosts
    than on the source, never more.  A community of ``set status
    disable`` is not in force: it is not read, and a row counts it.

    A record's own settings say whether it answers and where its traps
    go (Fortinet, FortiOS 7.6.4 CLI reference, ``config system snmp
    community``: each status ``enable``, each query port 161 and each
    trap ``rport`` 162 by default):

    * a ``mib-view`` (FortiOS 7.2, "SNMP access control MIB view")
      restricts the community, which is left out as a community
      restricted to a view is on every platform, its hosts with it;
    * a record answers a query where ``query-v1-status`` or
      ``query-v2c-status`` is ``enable`` with its port at 161.  One that
      answers none is read as answered by no host (its entries give no
      ``clients``), and a row counts it;
    * its hosts are sent traps where ``trap-v1-status`` or
      ``trap-v2c-status`` is ``enable``, each version to its ``rport``.
      A record that sends none, or sends a version to a port other than
      162, has no trap host, and nor does a host entry that states an
      outgoing interface or a VRF (:func:`.snmp_notify.reached_another_way`):
      the tree holds no host's port or VRF, and every output writes a
      host in the global table, to port 162.  A row counts each such
      host.
    """
    communities = Communities(default=False)
    # Per community string: the networks that may query it, and whether
    # an entry lets any manager.
    clients_of: dict[str, set[ipaddress.IPv4Network]] = {}
    anyone: set[str] = set()
    inert = v6_hosts = through = unanswered = 0
    # Per way a record sends its traps other than as the tree holds a
    # host: how many hosts it has.
    unsent: dict[str, int] = {}
    for edit in ticked(block.edits):
        name = edit.settings.get("name")
        if not name:
            continue
        if intent.snmp is None:
            intent.snmp = CanonicalSNMP()
        community = name[0]
        set_aside = _community_set_aside(edit)
        if set_aside:
            communities.state(community, why=set_aside)
            continue
        answers = community_answers(edit.settings)
        traps = community_traps(edit.settings)
        clients = clients_of.setdefault(community, set())
        trap_hosts: list[str] = []
        through_here = 0
        unread = False
        for sub in edit.sub_blocks:
            if sub.config_path == "hosts6":
                v6_hosts += len(sub.edits)
                continue
            if sub.config_path != "hosts":
                continue
            for host_edit in sub.edits:
                ip_tokens = host_edit.settings.get("ip")
                if not ip_tokens:
                    continue
                network = _snmp_host_network(ip_tokens)
                kind = (host_edit.settings.get("host-type") or ["any"])[0].lower()
                if network is None or kind not in ("any", "query", "trap"):
                    unread = True
                    continue
                if kind != "trap" and answers:
                    if network.prefixlen == 0:
                        anyone.add(community)
                    else:
                        clients.add(network)
                if kind != "query":
                    if network.prefixlen < 32:
                        inert += kind == "trap"
                    elif int(network.network_address):
                        if reached_another_way(host_edit.settings):
                            through_here += 1
                        else:
                            trap_hosts.append(str(network.network_address))
        if unread:
            communities.state(community, why=(
                "a host entry that is not an IPv4 address and mask, or of a "
                "host-type the parser does not know, restricts who may query "
                "it"
            ))
            continue
        communities.state(community)
        unanswered += not answers
        if traps == SENT:
            through += through_here
        else:
            unsent[traps] = unsent.get(traps, 0) + len(trap_hosts) + through_here
            trap_hosts = []
        # Each host is sent its traps with the record's name.
        intent.snmp.trap_hosts.extend(
            CanonicalSNMPTrapHost(address=address, community=community)
            for address in trap_hosts
        )
    if intent.snmp is not None:
        seen = {c.community for c in intent.snmp.communities}
        for c in communities.read():
            if c.community in seen:
                continue
            if c.community not in anyone:
                c.clients = [
                    str(network) for network in sorted(
                        clients_of.get(c.community, ()),
                        key=lambda n: (int(n.network_address), n.prefixlen),
                    )
                ]
            intent.snmp.communities.append(c)
    intent.dropped_tier3_sections.extend(
        communities.rows("config system snmp community"),
    )
    if inert:
        intent.dropped_tier3_sections.append(
            f"config system snmp community: {inert} host(s) of host-type trap "
            "whose address is a subnet, to which FortiOS sends no traps; not "
            "translated"
        )
    if v6_hosts:
        intent.dropped_tier3_sections.append(
            f"config system snmp community / config hosts6: {v6_hosts} IPv6 "
            "host(s), which may query a community or be sent its traps; not "
            "translated, so a community is answered from fewer hosts than on "
            "the source"
        )
    intent.dropped_tier3_sections.extend(
        community_rows(unanswered, unsent, through),
    )


def _community_set_aside(edit: _EditBlock) -> str:
    """Why the config system snmp community record *edit* is not
    read, or "": set status disable (not in force), or a
    mib-view (FortiOS 7.2, "SNMP access control MIB view"), which
    restricts it as a view does on every platform."""
    if _first(edit, "status").lower() == "disable":
        return "disabled on the source, so not in force"
    if _first(edit, "mib-view"):
        return RESTRICTED
    return ""


def _snmp_host_network(tokens: list[str]) -> ipaddress.IPv4Network | None:
    """The network a ``config hosts`` entry's ``set ip`` gives.

    FortiOS prints ``set ip 10.0.0.1 255.255.255.255``, an address and
    a mask, and a quoted value holds the two as one; an address alone,
    or one with a prefix length, is read as well.

    Returns:
        The network (host bits cleared), or ``None`` where the words are
        not one address and one mask.
    """
    words = " ".join(tokens).split()
    if len(words) == 1:
        text = words[0] if "/" in words[0] else f"{words[0]}/32"
    elif len(words) == 2:
        text = f"{words[0]}/{words[1]}"
    else:
        return None
    try:
        return ipaddress.IPv4Network(text, strict=False)
    except ValueError:
        return None


#: The protocols of a FortiOS SNMPv3 user where its entry prints none:
#: ``show`` leaves out a setting at its default, and the defaults are
#: ``auth-proto sha`` and ``priv-proto aes`` (AES-128, "CFB128-AES-128"),
#: as the tree names them -- Fortinet, FortiOS CLI reference, ``config
#: system snmp user``,
#: https://docs.fortinet.com/document/fortigate/7.0.3/cli-reference/55620
#: (and the 7.4 and 7.6 pages of the same command).  ``security-level``
#: is ``no-auth-no-priv`` by default.
_SNMP_USER_DEFAULT_AUTH = "sha"
_SNMP_USER_DEFAULT_PRIV = "aes128"


def _protocols_by_default(
    settings: dict[str, list[str]],
    auth_proto: str,
    priv_proto: str,
    has_auth_key: bool,
    has_priv_key: bool,
) -> tuple[str, str]:
    """A FortiOS SNMPv3 user's protocols, with the defaults the device
    did not print filled in where its level uses them.

    An entry printed by ``show`` names no ``auth-proto`` where the user
    authenticates with SHA, and no ``priv-proto`` where it encrypts with
    AES-128 (:data:`_SNMP_USER_DEFAULT_AUTH`).  Up to 0.8.2 the parser
    read such a user with no protocol, and every target wrote it as a
    user with neither, its keys dropped.  A default is filled in only
    where the user's ``security-level`` uses the protocol and the entry
    holds its key: an authentication protocol at ``auth-no-priv`` or
    ``auth-priv``, a privacy protocol at ``auth-priv`` beside an
    authentication protocol.  A protocol the entry prints is read as it
    stands, and a level that names a key the entry does not hold is
    read as before.

    Args:
        settings: The user entry's settings.
        auth_proto: The authentication protocol read from the entry,
            or ``""``.
        priv_proto: The privacy protocol read from the entry, or ``""``.
        has_auth_key: Whether the entry holds an ``auth-pwd``.
        has_priv_key: Whether the entry holds a ``priv-pwd``.

    Returns:
        ``(auth_proto, priv_proto)``.
    """
    level = (settings.get("security-level") or ["no-auth-no-priv"])[0].lower()
    if (
        not settings.get("auth-proto") and has_auth_key
        and level in ("auth-no-priv", "auth-priv")
    ):
        auth_proto = _SNMP_USER_DEFAULT_AUTH
    if (
        not settings.get("priv-proto") and has_priv_key and auth_proto
        and level == "auth-priv"
    ):
        priv_proto = _SNMP_USER_DEFAULT_PRIV
    return auth_proto, priv_proto


def _apply_snmp_user(
    block: _ConfigBlock, intent: CanonicalIntent,
) -> None:
    """Parse ``config system snmp user`` — SNMPv3 USM users.

    FortiOS grammar (7.0+ stable; 7.2+ keeps same knobs with added
    SHA-256/384/512 support):

    .. code-block:: text

        config system snmp user
            edit "netadmin"
                set security-level auth-priv
                set auth-proto sha256
                set auth-pwd ENC encrypted-hash-blob==
                set priv-proto aes256
                set priv-pwd ENC encrypted-hash-blob==
            next
        end

    FortiOS doesn't carry an explicit "group" surface — each user is
    self-grouped by its security-level.  ``group`` lands empty on
    canonical; renderers that require one (Cisco, Junos, Aruba)
    synthesise a default.

    The ``ENC`` prefix on password fields is FortiOS's encrypted-
    blob marker.  We carry it verbatim: shlex keeps ``ENC <hash>``
    together as one quoted string when the operator exported with
    quotes, or as two tokens otherwise.  Either shape round-trips
    because the renderer re-quotes on output.

    ``show`` prints no ``auth-proto sha`` and no ``priv-proto aes``, the
    defaults: a user whose level uses a protocol it does not print, and
    whose key it holds, is read with the default
    (:func:`_protocols_by_default`).

    A user's ``notify-hosts`` are the hosts it sends SNMPv3
    notifications to, each read as a trap host sent as the user at its
    ``security-level`` where FortiOS sends it traps on port 162; the
    others are a row (:mod:`.snmp_notify`).
    """
    unread = v6 = 0
    # Per reason: how many users are not read, and the hosts they notify.
    set_aside: dict[str, list[int]] = {}
    for edit in ticked(block.edits):
        name_tokens = [edit.edit_id] if edit.edit_id else (
            edit.settings.get("name") or []
        )
        if not name_tokens:
            continue
        name = name_tokens[0]
        why = _user_set_aside(edit)
        if why:
            counts = set_aside.setdefault(why, [0, 0])
            counts[0] += 1
            hosts, not_read, in_v6 = read_notify_hosts(name, edit.settings)
            counts[1] += len(hosts)
            unread += not_read
            v6 += in_v6
            continue
        if intent.snmp is None:
            intent.snmp = CanonicalSNMP()
        from ...canonical.intent import CanonicalSNMPv3User
        # FortiOS auth-proto → canonical.
        _FG_AUTH_MAP = {
            "md5": "md5",
            "sha": "sha",
            "sha1": "sha",
            "sha224": "sha224",
            "sha256": "sha256",
            "sha384": "sha384",
            "sha512": "sha512",
        }
        # FortiOS priv-proto → canonical.  ``aes`` on older FOS =
        # AES-128; newer ``aes256`` / ``aes256cisco`` are distinct.
        _FG_PRIV_MAP = {
            "des": "des",
            "aes": "aes128",
            "aes128": "aes128",
            "aes192": "aes192",
            "aes256": "aes256",
            # ``aes256cisco`` is AES-256 "compatible with CISCO": it
            # extends a key the hash is too short for with Cisco's
            # method, and ``aes256`` does not (Fortinet, CLI reference).
            "aes256cisco": "aes256c",
        }
        auth_proto_tokens = edit.settings.get("auth-proto") or [""]
        priv_proto_tokens = edit.settings.get("priv-proto") or [""]
        auth_proto = _FG_AUTH_MAP.get(
            auth_proto_tokens[0].lower(), "",
        )
        priv_proto = _FG_PRIV_MAP.get(
            priv_proto_tokens[0].lower(), "",
        )
        # FortiOS exports ``set auth-pwd ENC <hash>`` as two tokens
        # when unquoted, or a single quoted string when the operator
        # exported with `show full-configuration`.  Join with space
        # so the canonical passphrase carries the ``ENC`` marker
        # + hash verbatim, matching the local-user pattern above.
        auth_pwd_tokens = edit.settings.get("auth-pwd") or []
        priv_pwd_tokens = edit.settings.get("priv-pwd") or []
        auth_passphrase = " ".join(auth_pwd_tokens) if auth_pwd_tokens else ""
        priv_passphrase = " ".join(priv_pwd_tokens) if priv_pwd_tokens else ""
        auth_proto, priv_proto = _protocols_by_default(
            edit.settings, auth_proto, priv_proto,
            bool(auth_passphrase), bool(priv_passphrase),
        )
        intent.snmp.v3_users.append(CanonicalSNMPv3User(
            name=name,
            auth_protocol=auth_proto,
            auth_passphrase=auth_passphrase,
            priv_protocol=priv_proto,
            priv_passphrase=priv_passphrase,
        ))
        hosts, not_read, in_v6 = read_notify_hosts(name, edit.settings)
        intent.snmp.trap_hosts.extend(hosts)
        unread += not_read
        v6 += in_v6
    intent.dropped_tier3_sections.extend(notify_rows(unread, v6))
    intent.dropped_tier3_sections.extend(
        f"config system snmp user: {users} SNMPv3 user(s) {why}"
        + (
            f"; {hosts} host(s) sent notifications as one of them are left "
            "out too, and are sent nothing by the output" if hosts else ""
        )
        + "; not translated"
        for why, (users, hosts) in set_aside.items()
    )


def _user_set_aside(edit: _EditBlock) -> str:
    """Why the ``config system snmp user`` entry *edit* is not read, or
    ``""`` (Fortinet, FortiOS 7.2.5 and 7.6.0 CLI reference, ``config
    system snmp user``: ``status`` and ``queries`` are ``enable`` by
    default, and ``mib-view`` is the "SNMP access control MIB view").

    A user of ``queries disable`` sends notifications and is answered
    nothing; the tree has no such user, and every output answers one."""
    if _first(edit, "status").lower() == "disable":
        return "disabled on the source, so not in force"
    if _first(edit, "mib-view"):
        return (
            "restricted to a MIB view, which the tree has no form for: "
            "written without it a user reads more objects"
        )
    if _first(edit, "queries").lower() == "disable":
        return (
            "that may ask nothing (set queries disable), which the tree has "
            "no form for: every output would answer such a user"
        )
    return ""


def _where_snmp_is_answered(blocks: list[_ConfigBlock], intent: CanonicalIntent) -> list[str]:
    """The row for the interfaces a FortiGate answers SNMP on: the ones
    whose ``allowaccess`` or ``ip6-allowaccess``, "Permitted types of
    management access to this interface", lists ``snmp`` ("SNMP
    access"; Fortinet, CLI reference, ``config system interface``, as
    its text is indexed).  Read after :func:`_where_snmp_is_off`, so
    that a service that is off has no such row."""
    listed = 0
    for block in ticked(blocks):
        if block.config_path != "system interface":
            continue
        for edit in ticked(block.edits):
            words = [
                *edit.settings.get("allowaccess", ()),
                *edit.settings.get("ip6-allowaccess", ()),
            ]
            listed += "snmp" in {word.lower() for word in words}
    return answered_in_part(
        intent.snmp, "config system interface / set allowaccess",
        f"on the interfaces that list snmp ({listed} in this text)",
    )


def _where_snmp_is_off(blocks: list[_ConfigBlock], intent: CanonicalIntent) -> list[str]:
    """Leave out what a FortiGate whose SNMP service is off holds, and
    give the row.

    The service is on by ``set status enable`` in ``config system snmp
    sysinfo``, and off by default (Fortinet, CLI reference of 7.0.5,
    7.2.4, 7.6.5 and 8.0.0); ``show`` leaves out a setting at its
    default, so a text without the line is one of a FortiGate that
    answers no one.  Read after every block: the communities, the users
    and this one come in any order.
    """
    status = ""
    for block in ticked(blocks):
        if block.config_path == "system snmp sysinfo" and block.settings.get("status"):
            status = block.settings["status"][0].lower()
    if status == "enable":
        return []
    if status:
        rows = agent_off(
            intent.snmp,
            "SNMP is switched off on the source (`set status disable` under "
            "`config system snmp sysinfo`)",
        )
    else:
        rows = agent_off(
            intent.snmp,
            "SNMP counts as switched off, because the text has no `set status "
            "enable` under `config system snmp sysinfo` (if it is on, add "
            "that line to the text and translate it again)",
            "FortiOS prints no line for a setting at its default, which is "
            "off, and a part of a config may lack the line",
        )
    if says_nothing(intent.snmp):
        intent.snmp = None
    return rows


#: What FortiOS takes for a route's destination when no ``set dst``
#: line is printed: ``show`` leaves out a setting at its default, and
#: the default ``dst`` is ``0.0.0.0 0.0.0.0`` (``config router
#: static``) and ``::/0`` (``config router static6``) -- Fortinet,
#: FortiOS 7.4 CLI reference,
#: https://docs.fortinet.com/document/fortigate/7.4.0/cli-reference/522620/config-router-static
#: and .../525620/config-router-static6.  A route printed with no
#: ``set dst`` is a default route.
_DEFAULT_DESTINATION: dict[str, str] = {
    "router static": "0.0.0.0/0",
    "router static6": "::/0",
}

#: The ``gateway`` FortiOS prints for a route with none: the default,
#: which ``show full-configuration`` prints (same references).
_NO_GATEWAY = frozenset({"0.0.0.0", "::"})

#: The rows of :class:`_RoutesNotHeld`, a kind each, as each ends.
_ROUTES_NOT_HELD: dict[str, str] = {
    "vrf": (
        "route(s) of a VRF other than 0 (set vrf <id> on the route, or "
        "on the interface its set device names): no VRF of a FortiOS "
        "config is read; not translated"
    ),
    "blackhole": (
        "blackhole route(s) (set blackhole enable) that name a gateway or "
        "a device as well: the tree's route that discards names neither; "
        "not translated"
    ),
    "object": (
        "route(s) to an address object or an Internet service (set "
        "dstaddr, set internet-service): the tree holds a destination as "
        "a prefix; not translated"
    ),
    "dynamic": (
        "route(s) whose gateway is learned from DHCP or PPP (set "
        "dynamic-gateway enable): the tree has no form for one; not "
        "translated"
    ),
    "nowhere": (
        "route(s) with neither a gateway nor a device (an SD-WAN route, "
        "set sdwan-zone): the tree has no form for one; not translated"
    ),
    "unread": "route(s) whose destination is not read; not translated",
}


class _RoutesNotHeld:
    """The routes of one ``config router static`` or ``static6`` block
    the parser reads and does not translate, and the rows that say so.

    * ``set status disable`` -- the FortiGate holds the route and does
      not install it: left out, a row of :func:`left_out_rows` each.
    * ``set vrf <id>`` other than 0 -- a VRF's route.  The parser reads
      no VRF of a FortiOS config, and in the global table of the output
      such a route would carry traffic the source keeps apart.  So is a
      route whose ``set device`` is an interface in such a VRF (see
      :func:`_in_a_vrf`).
    * ``set blackhole enable`` with a gateway or a device as well --
      the tree's route that discards names neither.  One with neither
      is that route (a route out of
      :data:`~netcanon.migration.canonical.intent.DISCARD_HOP`), and is
      translated.
    * ``set dstaddr`` / ``set internet-service`` -- the destination is
      an object, and a canonical route's destination is a prefix.
    * ``set dynamic-gateway enable`` -- the next hop is whatever DHCP or
      PPP gives the interface; without it the route is an interface
      route.
    * neither a gateway nor a device (an SD-WAN route) -- a route to
      nowhere on every target.
    * a ``set dst`` the parser cannot read as a prefix.

    Each kind but the first is one row that counts its routes.
    """

    def __init__(self, head: str) -> None:
        self.head = head
        self.disabled: list[tuple[str, list[str]]] = []
        self.counts: dict[str, int] = dict.fromkeys(_ROUTES_NOT_HELD, 0)

    def rows(self) -> list[str]:
        """The rows, in a bounded number: the disabled routes through
        :func:`left_out_rows`, the others one row a kind.  Those are in
        force on the firewall, so their rows hold the job."""
        rows = left_out_rows(self.disabled, rest="disabled-route")
        rows.extend(
            row_that_holds_the_job(f"{self.head}: {count} {_ROUTES_NOT_HELD[kind]}")
            for kind, count in self.counts.items() if count
        )
        return rows


def _first(edit: _EditBlock, key: str) -> str:
    """The first word of the edit's ``set <key>``, or ``""``."""
    tokens = edit.settings.get(key) or [""]
    return tokens[0]


def _route_destination(tokens: list[str] | None, head: str) -> str | None:
    """The prefix a route's ``set dst`` names; FortiOS's default where
    there is no such line; ``None`` where the words are not a prefix.

    ``config router static`` prints an address and a mask; a prefix
    written ``<address>/<length>`` is read as written, as it is in
    ``config router static6``.
    """
    if not tokens:
        return _DEFAULT_DESTINATION[head]
    if len(tokens) == 1 and "/" in tokens[0]:
        return tokens[0]
    if head == "router static" and len(tokens) == 2 and "/" not in tokens[0]:
        return f"{tokens[0]}/{_mask_to_prefix(tokens[1], vendor='fortigate_cli')}"
    return None


def _read_routes(
    block: _ConfigBlock,
    intent: CanonicalIntent,
    in_a_vrf: Collection[str] = frozenset(),
) -> None:
    """Read the routes of a ``config router static`` or ``static6``
    block, and say each the tree cannot hold (:class:`_RoutesNotHeld`).

    ``set comment "<text>"`` is the route's description; ``set
    distance <n>`` (administrative distance, FortiOS's default 10) is
    its metric, so that a floating static round-trips.

    Args:
        block: The ``config router static`` or ``static6`` block.
        intent: The tree the routes are added to.
        in_a_vrf: The interfaces in a VRF other than 0
            (:func:`_in_a_vrf`): a route out one is that VRF's.
    """
    not_held = _RoutesNotHeld(block.config_path)
    for edit in ticked(block.edits):
        if _first(edit, "status").lower() == "disable":
            not_held.disabled.append((
                "disabled-route",
                ["config", *block.config_path.split(), "edit", edit.edit_id],
            ))
            continue
        vrf = _first(edit, "vrf")
        if (vrf and vrf != "0") or _first(edit, "device") in in_a_vrf:
            not_held.counts["vrf"] += 1
            continue
        if (
            _first(edit, "dstaddr")
            or _first(edit, "internet-service") not in ("", "0")
            or _first(edit, "internet-service-custom")
        ):
            not_held.counts["object"] += 1
            continue
        destination = _route_destination(edit.settings.get("dst"), block.config_path)
        if destination is None:
            not_held.counts["unread"] += 1
            continue
        gateway = _first(edit, "gateway")
        if gateway in _NO_GATEWAY:
            gateway = ""
        device = _first(edit, "device")
        distance = _first(edit, "distance")
        metric = int(distance) if distance.isdigit() else 0
        if _first(edit, "blackhole").lower() == "enable":
            # The route that discards (Fortinet's administration guide
            # gives one as ``set dst``, ``set distance 254`` and ``set
            # blackhole enable``, and nothing else).
            if gateway or device:
                not_held.counts["blackhole"] += 1
                continue
            intent.static_routes.append(CanonicalStaticRoute(
                destination=destination,
                interface=DISCARD_HOP,
                metric=metric,
                description=_first(edit, "comment"),
            ))
            continue
        if _first(edit, "dynamic-gateway").lower() == "enable":
            not_held.counts["dynamic"] += 1
            continue
        if not gateway and not device:
            not_held.counts["nowhere"] += 1
            continue
        intent.static_routes.append(CanonicalStaticRoute(
            destination=destination,
            gateway=gateway,
            interface=device,
            metric=metric,
            description=_first(edit, "comment"),
        ))
    intent.dropped_tier3_sections.extend(not_held.rows())


def _in_a_vrf(blocks: list[_ConfigBlock]) -> set[str]:
    """The interfaces whose ``set vrf`` names a VRF other than 0.

    "VRFs are always enabled and, by default, all routing is done in
    VRF 0"; an interface is put in another with ``set vrf <id>``, and
    "all routes relating to that interface are isolated to that VRF
    specific routing table" (Fortinet, FortiOS 7.0.1 Administration
    Guide, "Implementing VRF").  A static route is put in a VRF by
    the interface its ``set device`` names (Fortinet KB, "Configure
    static routes and black hole routes to different VRFs": the VRF
    is configured on the interface, and the route points at it).
    Read from every block before any route: a block may come before
    the interfaces it names.
    """
    names: set[str] = set()
    for block in blocks:
        if block.config_path != "system interface":
            continue
        for edit in ticked(block.edits):
            vrf = _first(edit, "vrf")
            if edit.edit_id and vrf and vrf != "0":
                names.add(edit.edit_id)
    return names


def _out_of_their_vrf(intent: CanonicalIntent, in_a_vrf: Collection[str]) -> list[str]:
    """Leave out what each interface in a VRF other than 0 routes,
    keep the interface, and say which.

    The parser reads no VRF of a FortiOS config, and the output puts
    nothing in one: an interface of :func:`_in_a_vrf` written with its
    addresses is an interface of the global table, connected to every
    other, where the source keeps it apart ("Interfaces in one VRF
    cannot reach interfaces in a different VRF", the guide above).
    Up to 0.7.7 it was, in jobs that said ``completed``.  So its
    IPv4 and IPv6 addresses, its DHCP client and its VRRP groups are
    left out, and the record is kept with what is not routing (its
    description, state, MTU, type, tag and LAG).  FortiOS supports VRF
    for IPv6 from 7.0.1 (Fortinet KB, "VRF Support for IPv6": before
    it the IPv6 table showed no connected network of an interface in a
    VRF); what a release before 7.0.1 does with such an interface's
    IPv6 addresses is not established, and they are left out with the
    rest on every release, the reading that carries less.  The DHCP pools
    on such an interface are left out by
    :func:`.dhcp_pools.pools_of`, and the routes out it by
    :func:`_read_routes`.

    Returns:
        The row of ``dropped_tier3_sections``: one, naming a few of
        the interfaces and counting the rest, which holds the job
        ``partial``; none where no interface of the tree is in a VRF.
    """
    names: list[str] = []
    for iface in ticked(intent.interfaces):
        if iface.name not in in_a_vrf:
            continue
        names.append(iface.name)
        iface.ipv4_addresses = []
        iface.ipv6_addresses = []
        iface.dhcp_client = False
        iface.dhcp_client_v6 = ""
        iface.vrrp_groups = []
    if not names:
        return []
    return [row_that_holds_the_job(
        f"config system interface edit {a_few_named(names)}: set vrf <id> "
        "-- an interface in a VRF other than 0, and no VRF of a FortiOS "
        "config is read; its addresses, DHCP client and VRRP groups are "
        "not translated"
    )]


def _apply_system_admin(
    block: _ConfigBlock, intent: CanonicalIntent,
) -> None:
    """Parse ``config system admin`` into CanonicalLocalUser records.

    Each ``edit "NAME"`` is an administrator account.  Relevant fields:
        set password ENC <hash>      - current encrypted password
        set old-password ENC <hash>  - previous password (seen in some
                                       exports; we use as fallback if
                                       `password` isn't present)
        set accprofile "<profile>"   - admin profile; super_admin = 15
        set guest-auth enable        - an administrator of guest accounts
                                       and nothing else: left out, with a
                                       row
        set remote-auth enable       - a remote server checks the login,
                                       through ``set remote-group``; the
                                       password is a backup.  Read into
                                       ``remote_login``
        set trusthost<N> <net> <mask>, set ip6-trusthost<N> <prefix>
                                     - the networks it may log in from,
                                       read into ``allowed_from``

    FortiOS encrypts passwords with an internal-key scheme; the ``ENC``
    prefix denotes this.  We preserve the ENC-prefixed hash verbatim
    under canonical ``hashed_password`` so a lossless round-trip back
    to a FortiGate target reconstructs the original command.
    """
    unread_hosts = unlimited = guests_only = 0
    for edit in ticked(block.edits):
        name = edit.edit_id
        if _enabled(edit, "guest-auth"):
            # The GUI's "Restrict admin to guest account provisioning
            # only", whatever the profile: the tree has no form for it,
            # and without it the account has all of its profile's rights.
            guests_only += 1
            continue
        pw_tokens = edit.settings.get("password") or edit.settings.get("old-password")
        hashed = ""
        if pw_tokens:
            # FortiOS form: `set password ENC <base64>` -> tokens
            # split by whitespace inside the shlex-aware settings dict
            # end up as ["ENC", "<base64>"]; join them back with a
            # "fortios:" prefix so target renderers can route.
            joined = " ".join(pw_tokens)
            hashed = f"fortios:{joined}"
        accprofile_tokens = edit.settings.get("accprofile")
        # The profile as it is written: it is written back as
        # ``set accprofile`` to a FortiGate, so its case is kept.
        accprofile = accprofile_tokens[0] if accprofile_tokens else ""
        # super_admin is FortiOS's built-in full-access profile.
        # prof_admin / custom profiles are usually scoped.
        is_admin = accprofile.lower() == "super_admin"
        allowed_from, unread = _trusted_hosts(edit)
        unread_hosts += unread
        if unread and not allowed_from:
            # Every limit it has is one the tree cannot hold: written as
            # an account it could log in from anywhere.
            unlimited += 1
            continue
        intent.local_users.append(CanonicalLocalUser(
            name=name,
            privilege_level=15 if is_admin else 1,
            hashed_password=hashed,
            # The profile the admin names, or none: a name made up
            # here was written back as `set accprofile` of a profile
            # FortiOS does not have (netcanon/migration/_roles.py).
            role=accprofile,
            remote_login=_remote_login(edit),
            allowed_from=allowed_from,
        ))
    if guests_only:
        intent.dropped_tier3_sections.append(
            f"config system admin: {guests_only} administrators of guest "
            f"accounts only (set guest-auth enable) are not translated, since "
            f"without that limit each would have every right of its profile"
        )
    if unread_hosts:
        intent.dropped_tier3_sections.append(
            f"config system admin: {unread_hosts} trusted hosts (set "
            f"trusthost, set ip6-trusthost) that are no network are not read"
            + (f"; {unlimited} administrators with no other are not "
               f"translated, since without a limit each could log in from "
               f"any host" if unlimited else "")
        )


#: The trusted hosts of an administrator: FortiOS has ten of each family.
TRUSTED_HOSTS = tuple(
    f"{family}{number}"
    for family in ("trusthost", "ip6-trusthost") for number in range(1, 11)
)


def _trusted_hosts(edit: _EditBlock) -> tuple[list[str], int]:
    """The networks the admin *edit* may log in from, IPv4 first, and how
    many of its trusted hosts are no network.

    ``0.0.0.0 0.0.0.0`` and ``::/0``, every address, are what FortiOS has
    for a trusted host nobody set, and a full configuration prints each
    of the ten: they are left out, so that an admin with no limit has an
    empty list.  One that is no network is left out as well, which lets
    in fewer hosts and not more while the admin has another.  A wildcard
    mask (``0.0.0.255``), which :mod:`ipaddress` takes for the network's
    own, is no mask FortiOS prints.
    """
    networks: list[str] = []
    unread = 0
    for setting in TRUSTED_HOSTS:
        words = " ".join(edit.settings.get(setting) or []).split()
        if not words:
            continue
        version = 6 if setting.startswith("ip6-") else 4
        try:
            network = ipaddress.ip_network("/".join(words), strict=False)
        except ValueError:
            unread += 1
            continue
        if network.version != version or (
            len(words) == 2 and str(network.netmask) != words[1]
        ):
            unread += 1
        elif network.prefixlen:
            networks.append(str(network))
    return networks, unread


def _enabled(edit: _EditBlock, setting: str) -> bool:
    """Whether *edit* states ``set <setting> enable``."""
    words = edit.settings.get(setting)
    return bool(words) and words[0].lower() == "enable"


def _remote_login(edit: _EditBlock) -> CanonicalRemoteLogin | None:
    """How a remote server checks the login of the admin *edit* states;
    ``None`` for a local one (``set remote-auth disable``, or no line).

    What the servers are is asked when every block has been read
    (:func:`_kinds_of_remote_logins`): the group is defined in another
    block, printed after this one.
    """
    if not _enabled(edit, "remote-auth"):
        return None
    group = edit.settings.get("remote-group")
    return CanonicalRemoteLogin(
        group=group[0] if group else "",
        any_member=_enabled(edit, "wildcard"),
    )


#: The settings of ``config system admin`` that are read
#: (:func:`_apply_system_admin`).
_ADMIN_READ = frozenset({
    "password", "old-password", "accprofile",
    "remote-auth", "remote-group", "wildcard", "guest-auth", *TRUSTED_HOSTS,
})

#: The settings that say how, when or where an administrator may log in:
#: in the row of those not read each is named, and of the rest a few.
_ADMIN_LIMITS = ("two-factor", "schedule", "peer-auth", "peer-group", "vdom")

#: How a setting of FortiOS is named.  One that is not is counted, never
#: shown: a row holds no text the config made up.
_A_SETTING_RE = re.compile(r"[a-z][a-z0-9-]{0,40}\Z")


def _admin_settings_row(blocks: list[_ConfigBlock]) -> list[str]:
    """The row for the settings of an administrator nothing reads: each by
    name, and on how many administrators.  Never a value.

    ``set two-factor``, ``set schedule`` and the like limit a login, and
    an account written without them is let in where the source's was not.
    Left out of the row: a setting that is ``disable`` or empty and
    ``vdom "root"``, which a full configuration states for every
    administrator and which limit nothing; and ``gui-*``, how the
    administrator's own pages look.
    """
    on: dict[str, int] = {}
    for block in blocks:
        if block.config_path != "system admin":
            continue
        for edit in ticked(block.edits):
            for setting, words in ticked(edit.settings.items()):
                name = setting.lower()
                if name in _ADMIN_READ or name.startswith("gui-"):
                    continue
                if not any(words) or words[0].lower() == "disable":
                    continue
                if name == "vdom" and words == ["root"]:
                    continue
                on[name] = on.get(name, 0) + 1
    if not on:
        return []
    others = [name for name in on if name not in _ADMIN_LIMITS]
    said = [
        *(f"set {name} ({on[name]})" for name in _ADMIN_LIMITS if name in on),
    ]
    if others:
        said.append(a_few_named([
            f"set {name} ({on[name]})" if _A_SETTING_RE.match(name)
            else f"a setting of another form ({on[name]})"
            for name in others
        ]))
    return [
        f"config system admin: {', '.join(said)} -- settings of an "
        f"administrator that are not translated, each with how many "
        f"administrators state it"
    ]


#: The blocks that define an authentication server, and what each is.
_SERVER_BLOCKS: dict[str, Literal["radius", "ldap", "tacacs+"]] = {
    "user radius": "radius",
    "user ldap": "ldap",
    "user tacacs+": "tacacs+",
}


def _sections_of_no_server(blocks: list[_ConfigBlock]) -> list[str]:
    """The rows of the blocks of :data:`_SERVER_BLOCKS` in which no entry
    states a server.  FortiOS prints the block of a feature nobody set up
    (``show full-configuration``), and a server not set as ``''``; its row
    then stands for no server."""
    asks: dict[str, bool] = {}
    for block in ticked(blocks):
        if block.config_path in _SERVER_BLOCKS:
            asks[block.config_path] = asks.get(block.config_path, False) or any(
                word for edit in ticked(block.edits)
                for word in edit.settings.get("server", ())
            )
    return [f"config {path}" for path, any_server in asks.items() if not any_server]


def _kinds_of_remote_logins(
    blocks: list[_ConfigBlock], intent: CanonicalIntent,
) -> None:
    """Say of each account a remote server checks what its servers are,
    where the config gives one answer.

    A group's members are servers and local users by name (``config user
    group``, ``set member``), and a name can be defined as more than one
    of them.  So the kind is said only where the group has members and
    each is defined as a server of that one kind and as nothing else.
    """
    if not any(user.remote_login for user in ticked(intent.local_users)):
        return
    kinds_of: dict[str, set[str]] = {}
    members_of: dict[str, list[str]] = {}
    for block in ticked(blocks):
        if block.config_path == "user group":
            for edit in ticked(block.edits):
                members_of[edit.edit_id] = edit.settings.get("member", [])
        elif block.config_path.startswith("user "):
            kind = _SERVER_BLOCKS.get(block.config_path, "")
            for edit in ticked(block.edits):
                kinds_of.setdefault(edit.edit_id, set()).add(kind)
    said: dict[str, str] = {}
    for user in ticked(intent.local_users):
        login = user.remote_login
        if login is None:
            continue
        if login.group not in said:
            kinds: set[str] = set()
            for member in ticked(members_of.get(login.group, [])):
                kinds |= kinds_of.get(member, {""})
            said[login.group] = kinds.pop() if len(kinds) == 1 else ""
        login.server_kind = said[login.group]


#: The admin profile every FortiGate is made with and prints among its
#: profiles (``netcanon.migration._roles``: FortiOS documents
#: ``super_admin`` and ``prof_admin``).  A FortiGate the output is
#: loaded onto has it, so it is not a profile the output leaves
#: undefined.
_FACTORY_PROFILES = frozenset({"super_admin", "prof_admin"})


def _profiles_defined(blocks) -> list[str]:
    """The names of the admin profiles ``config system accprofile``
    defines, each once, but the factory ones: an admin in one is written
    with a comment line for the operator, since no output defines it
    (:mod:`netcanon.migration._roles`).  The block keeps its row: what
    a profile grants is not read."""
    names: dict[str, None] = {}
    for block in ticked(blocks):
        if block.config_path != "system accprofile":
            continue
        for entry in ticked(block.edits):
            if entry.edit_id not in _FACTORY_PROFILES:
                names[entry.edit_id] = None
    return list(names)


def _apply_user_radius(
    block: _ConfigBlock, intent: CanonicalIntent,
) -> None:
    """Parse ``config user radius`` into CanonicalRADIUSServer records.

    FortiOS shape:
        edit "MyRadius"
            set server "10.0.0.4"
            set secret ENC <encoded>
            set auth-type auto
            set radius-port 1812
            set acct-interim-interval 600
        next

    The ``ENC`` prefix is preserved on the canonical key so a lossless
    round-trip back to FortiGate reconstructs the original command, and
    the whole ``ENC <blob>`` is carried behind ``FORTIOS_ENVELOPE``: it
    is encrypted under this FortiGate's own key.  ``set secret <secret>``
    without ``ENC`` is the secret as typed (FortiOS takes it so, and
    prints it encrypted), and carries no envelope.  Until 2026-10 every
    secret was put behind the envelope, and the RADIUS policy refused a
    typed secret on every other target.
    """
    for edit in ticked(block.edits):
        server_tokens = edit.settings.get("server")
        if not server_tokens:
            continue
        host = server_tokens[0]
        secret_tokens = edit.settings.get("secret")
        key = ""
        if secret_tokens and secret_tokens[0] == "ENC":
            key = f"{FORTIOS_ENVELOPE}{' '.join(secret_tokens)}"
        elif secret_tokens:
            key = " ".join(secret_tokens)
        auth_port = 1812
        acct_port = 1813
        port_tokens = edit.settings.get("radius-port")
        if port_tokens:
            try:
                raw_port = int(port_tokens[0])
            except ValueError:
                raw_port = 1812
            # FortiOS uses `set radius-port 0` to mean "use the default
            # port 1812" — real FG100E captures written by FortiGate's
            # own config export contain this idiom.  Canonicalise to the
            # effective value (1812) so round-trip stays stable:
            # renderer omits when auth_port == 1812 (matching FortiOS's
            # own default-omission pattern), re-parse sees no
            # radius-port, defaults to 1812.  Storing 0 would drift.
            if raw_port != 0:
                auth_port = raw_port
        intent.radius_servers.append(CanonicalRADIUSServer(
            host=host,
            key=key,
            auth_port=auth_port,
            acct_port=acct_port,
        ))


# ---------------------------------------------------------------------------
# Public parse entry point
# ---------------------------------------------------------------------------


#: Dispatch table from ``config <path>`` (as captured after the
#: ``config`` keyword) to the per-stanza applier.  A block at the top
#: whose path is neither here nor in :data:`_READ_ELSEWHERE` is read by
#: nothing, and has a row (:func:`_unread_block_rows`) — FortiOS exports
#: carry many Tier-3 sections (firewall policies, SD-WAN rules, UTM
#: profiles) that we deliberately don't model.
_DISPATCH: ClassVar[dict[str, object]] = {
    "system global": _apply_system_global,
    "system dns": _apply_system_dns,
    "system ntp": _apply_system_ntp,
    "system interface": _apply_system_interface,
    "system snmp sysinfo": _apply_snmp_sysinfo,
    "system snmp community": _apply_snmp_community,
    "system snmp user": _apply_snmp_user,
    "system admin": _apply_system_admin,
    "user radius": _apply_user_radius,
}

#: The paths of the blocks at the top that a reader outside
#: :data:`_DISPATCH` takes: the routes (:func:`_read_routes`) and the
#: DHCP pools (``dhcp_pools.pools_of``).
_READ_ELSEWHERE = frozenset({"router static", "router static6", "system dhcp server"})

#: The words the paths of the blocks at the top of a FortiOS
#: configuration are seen to begin with, from the committed FortiOS
#: inputs.  A block whose path begins with another word is counted in a
#: row that shows none of its text (:func:`_unread_block_rows`): any
#: text that is not a config can hold ``config`` and a word, and a row
#: shows a path, never what was pasted.  A word missing here costs a
#: row its name, never the row.
_TOP_WORDS = frozenset({
    "alertemail", "antivirus", "application", "authentication", "automation",
    "casb", "dlp", "dnsfilter", "dpdk", "emailfilter", "endpoint-control",
    "extension-controller", "file-filter", "firewall", "ftp-proxy", "icap",
    "ips", "log", "report", "router", "sctp-filter", "ssh-filter",
    "switch-controller", "system", "telemetry-controller", "user",
    "videofilter", "virtual-patch", "voip", "vpn", "waf", "wanopt",
    "web-proxy", "webfilter", "wireless-controller",
})

#: A word of a block's path (``system``, ``replacemsg-image``,
#: ``hotspot20``): a letter or a digit, then letters, digits, ``_``,
#: ``+`` and hyphens, 64 characters at most.  A word of another shape
#: -- a quoted name, an address -- is no keyword, and the path a row
#: shows ends before it.  Anchored at both ends.
_PATH_WORD_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_+-]{0,63}\Z")

#: The paths, in lower case, of the blocks that only the configuration
#: of a FortiGate with virtual domains has at its top (Fortinet's
#: Administration Guide, "Multi-VDOM configuration examples"): the
#: global settings under ``config global``, each VDOM's tables under
#: ``config vdom`` and an ``edit`` of its name.
_VDOM_BLOCKS = frozenset({"vdom", "global"})

#: Said of the configuration of a FortiGate with VDOMs.  It quotes
#: nothing of the text: ``{block}`` is the parser's own word for the
#: block, in lower case.
VDOMS_MESSAGE = (
    "fortigate_cli: line {line} opens `{block}` at the top of the text, "
    "a block that only the configuration of a FortiGate with virtual "
    "domains (VDOMs) has: its global settings under `config global` and "
    "each VDOM's tables under `config vdom`.  This parser reads the "
    "configuration of a FortiGate without VDOMs, whose tables are each a "
    "block at the top of the text.  Read as it is, a configuration with "
    "VDOMs would be an empty one, each interface, route and account of "
    "it left out, so it is not read."
)


def _refuse_vdoms(blocks: list[_ConfigBlock]) -> None:
    """Raise :class:`ParseError` where a block at the top of *blocks* is
    one that only a configuration with VDOMs has (:data:`_VDOM_BLOCKS`).

    Read as blocks the parser does not know, such a configuration was
    an empty one: its tables are inside those two blocks.
    """
    first: _ConfigBlock | None = None
    for block in ticked(blocks):
        if block.config_path.lower() in _VDOM_BLOCKS and (
            first is None or block.line < first.line
        ):
            first = block
    if first is not None:
        raise ParseError(
            VDOMS_MESSAGE.format(
                line=first.line, block="config " + first.config_path.lower(),
            ),
            path=f"line {first.line}", snippet="",
        )


def _path_words(path: str) -> list[str]:
    """The words of *path* up to the first that is no keyword
    (:data:`_PATH_WORD_RE`)."""
    words: list[str] = []
    for word in path.split():
        if not _PATH_WORD_RE.match(word):
            break
        words.append(word)
    return words


#: The blocks at the top whose entries are rules that filter by being
#: there: between interfaces, and into the FortiGate itself.
_RULE_TABLES = (
    "firewall policy", "firewall policy6",
    "firewall local-in-policy", "firewall local-in-policy6",
)


def _rules_in_force_rows(blocks: list[_ConfigBlock]) -> list[str]:
    """The rows that say how many rules of each of :data:`_RULE_TABLES`
    are in force, beside the row each block has for being read by
    nothing.  An entry of ``set status disable`` is not in force; one
    met again goes on, so its last status decides."""
    rules: dict[str, dict[str, bool]] = {path: {} for path in _RULE_TABLES}
    for block in ticked(blocks):
        table = rules.get(" ".join(_path_words(block.config_path)))
        if table is None:
            continue
        for entry in ticked(block.edits):
            table.setdefault(entry.edit_id, True)
            if "status" in entry.settings:
                table[entry.edit_id] = entry.settings["status"][:1] != ["disable"]
    return filter_rows(
        rules_in_force(f"config {path}", sum(table.values()))
        for path, table in rules.items() if any(table.values())
    )


def _unread_block_rows(read: _Blocks) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for what no reader of the
    parser takes at the top of a text (``unread_block_rows``): each
    block at the top whose path is read by nothing, by its path, and
    one row that counts the statements in no block and in a block
    whose path begins with a word that is not one of
    :data:`_TOP_WORDS`.

    Every block at the top is asked, not a list of kinds: a list says
    nothing of a kind nobody put on it.  Not reached: a block or a
    setting inside a block a reader takes that the reader does not
    take.
    """
    paths: list[list[str]] = []
    count = read.in_no_block
    first = read.first_in_no_block
    for block in ticked(read.blocks):
        if block.config_path in _DISPATCH or block.config_path in _READ_ELSEWHERE:
            continue
        words = _path_words(block.config_path)
        if not words or words[0] not in _TOP_WORDS:
            count += block.statements
            first = min(first or block.line, block.line)
            continue
        paths.append(words)
    return unread_block_rows(
        paths, in_no_block=count, first_in_no_block=first,
        closing_nothing=read.closing_nothing,
        first_closing_nothing=read.first_closing_nothing,
    )


def parse_intent(raw: str) -> CanonicalIntent:
    """Parse a FortiOS CLI export into :class:`CanonicalIntent`.

    A block at the top that no reader takes has a row of
    ``dropped_tier3_sections`` (:func:`_unread_block_rows`), and so do
    the statements in no block; to read a new path, add it to the
    ``_DISPATCH`` table with an ``_apply_<path>`` function.  The
    ``config router static`` and ``static6`` blocks are read by
    :func:`_read_routes`, which is given the interfaces in a VRF.

    Raises:
        ParseError: On empty input, input that looks like a different
            format (XML / JSON), a quoted value no line ends, a text
            that stops inside a block (:data:`UNENDED_BLOCK_MESSAGE`)
            or opens an entry inside an entry
            (:data:`ENTRY_IN_AN_ENTRY_MESSAGE`), or the configuration
            of a FortiGate with VDOMs (:data:`VDOMS_MESSAGE`).
    """
    if not raw.strip():
        raise ParseError(
            "fortigate_cli: empty input", snippet="",
        )
    # Shape sanity — Round-4.2 shared helper tolerates leading
    # shell-echo / banner framing on real captures.
    shape = detect_input_shape(raw)
    if shape is not None:
        raise ParseError(
            f"fortigate_cli: input looks like {shape.upper()}, "
            f"not FortiOS CLI.",
            snippet=raw.lstrip()[:120],
        )

    intent = CanonicalIntent(
        source_vendor="fortigate",
        source_format="cli-fortigate",
    )
    # Refuses a quoted value no line ends, before any statement is read.
    intent.source_version = _extract_version(without_quoted_values(raw))

    read = _read_blocks(raw)
    blocks = read.blocks
    _refuse_vdoms(blocks)
    # How many blocks at the top no reader takes: logged as a count, never
    # as the paths, which are the config's text (their rows are below).
    ignored = 0
    in_a_vrf = _in_a_vrf(blocks)
    for block in ticked(blocks):
        if block.config_path in ("router static", "router static6"):
            _read_routes(block, intent, in_a_vrf)
            continue
        applier = _DISPATCH.get(block.config_path)
        if applier is not None:
            applier(block, intent)
        elif block.config_path not in _READ_ELSEWHERE:
            ignored += 1
    _one_status_a_name(blocks, intent)
    _link_lag_members(intent)
    _hardware_switch_members(blocks, intent)
    intent.roles_defined = _profiles_defined(blocks)
    _kinds_of_remote_logins(blocks, intent)
    intent._of_no_login_server = _sections_of_no_server(blocks)
    _a_vlan_on_a_port_is_a_sub_interface(blocks, intent)
    _a_vlan_on_a_vlan_is_two_tags(blocks, intent)
    # Read after every block: a pool of ``dns-service local`` or
    # ``default`` gives its clients an interface's address or the
    # FortiGate's own DNS servers, which may be stated after it.
    pools, pool_rows, pools_left_out = pools_of(blocks, intent.interfaces, in_a_vrf)
    intent.dhcp_servers.extend(pools)
    intent.dropped_tier3_sections.extend([
        *pool_rows, *left_out_rows(pools_left_out, rest="disabled"),
    ])
    intent.dropped_tier3_sections.extend(_addresses_learned_another_way(blocks, intent))
    intent.dropped_tier3_sections.extend(_tags_with_no_form(blocks, intent))
    intent.dropped_tier3_sections.extend(_alias_beside_a_description(blocks, intent))
    intent.dropped_tier3_sections.extend(_out_of_their_vrf(intent, in_a_vrf))
    intent.dropped_tier3_sections.extend(_where_snmp_is_off(blocks, intent))
    intent.dropped_tier3_sections.extend(_where_snmp_is_answered(blocks, intent))
    intent.dropped_tier3_sections.extend(_admin_settings_row(blocks))
    intent.dropped_tier3_sections.extend(switch_rows(blocks))
    intent.dropped_tier3_sections.extend(_rules_in_force_rows(blocks))
    intent.dropped_tier3_sections.extend(_unread_block_rows(read))

    logger.debug(
        "fortigate_cli parsed: hostname=%r ifaces=%d vlans=%d "
        "routes=%d lags=%d users=%d snmp=%s dhcp=%d radius=%d "
        "blocks=%d ignored=%d (input=%d chars)",
        intent.hostname,
        len(intent.interfaces),
        len(intent.vlans),
        len(intent.static_routes),
        len(intent.lags),
        len(intent.local_users),
        "yes" if intent.snmp else "no",
        len(intent.dhcp_servers),
        len(intent.radius_servers),
        len(blocks),
        ignored,
        len(raw),
    )

    return intent
