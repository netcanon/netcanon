"""The filters a config has in use, and where: a row for each.

A packet filter (an access list, a Junos firewall filter, a VyOS
firewall name) is Tier-3: the canonical tree has no form for it and no
output holds one.  A config states it twice over, once where its rules
are and once where it is in use -- on a port, on a VLAN, on the vty
lines, on the control plane.  The first has a row from every parser that
knows the grammar (:mod:`._tier3_detection`).  Up to 0.8.2 the second had
none on most platforms, or one that did not say where: a config whose
vty lines, or whose ports, were held to an access list came out with no
such hold, and nothing said so.

So a row says each use, in one form for every source:

    ``filter in use: ip access-group BLOCK in, on interface Gi1/0/1, Gi1/0/2``

that is the statement as the source writes it (which holds the vendor's
word for a filter, the filter's name, the direction and the address
family), then the place under the name the source gives it.  One filter
in one direction on many ports is one row with its ports
(:data:`PLACES_SHOWN`).  A use that guards the device itself (a line, the
control plane, a management service or port, a Junos ``lo0``, VyOS's
``local`` direction) comes ahead of the others, so that the bound on the
list (:data:`USES_SHOWN`) cuts a port and not the one row about who may
log in.

What the rows show is the config's own words and no secret: a statement
is taken to its direction and no further.

A list that a server's own line names -- who may ask the device's HTTP,
SSH, NTP or SNMP server -- guards the device in the same way, and is
such a row: ``filter in use: ip http access-class ipv4 ADMINS``.  The
list of one SNMP community or user is not one, since its line holds the
community or the user's name: the row that counts those names the list
(:func:`netcanon.migration.codecs._helpers.held_by`).

A firewall whose rules name their interfaces themselves (FortiOS,
OPNsense, RouterOS) and a base chain of VyOS 1.4, which filters without
being applied, state no use apart from the rules.  Such a table has one
row (:func:`rules_in_force`) with the number of its rules that are in
force, those that allow included: behind an allow rule stands the drop of
what no rule takes, which is lost with it.  It shows no rule.  The
security policies of a Junos SRX are such tables
(:class:`_JunosPolicies`), one for the zone pairs and one that is global.

A security zone with a port in it is a filter in use as well, with no
rule and no zone pair stated: ``filter in use: zone-member security
OUT, on interface Gi1/0/1`` (IOS-XE), ``filter in use: security-zone
untrust, on interface ge-0/0/0.0`` (a Junos SRX).  A packet from one
zone to another that no policy takes is dropped (Cisco's guide to its
zone-based firewall; Juniper's on security policies), and what may
reach an SRX itself through a port is stated on the port's zone.

Every row holds the job ``partial``: no output holds a filter, whatever
the target (:func:`._tier3_detection.filter_rows` marks them, where a
parser takes them).  A filter that is defined and used nowhere has its
own row only, and holds nothing.

Not read, here or by any row: what a Junos logical system or tenant
holds (``logical-systems``, ``tenants``), a filter a QoS policy holds
(``service-policy`` on a control plane), the list of IOS XR's HTTP
server and of IOS-XE's ``snmp-server file-transfer``, VyOS's ``firewall
global-options state-policy``, RouterOS's ``/interface ethernet switch
rule``, FortiOS's other policy tables (``firewall interface-policy``,
``multicast-policy``, ``DoS-policy`` and their like), and every filter of
an IOS-XE NETCONF document.

Public functions:
    * :class:`FiltersInUse` -- the uses met, and their rows.
    * :func:`rules_in_force` -- the row of a table of rules that needs no
      use, and :func:`is_a_filter_row`, whether a row is one of either.
    * :func:`filters_in_use_cli` -- the rows of a config of the IOS
      family's shape (IOS-XE, EOS, AOS-S, AOS-CX, NX-OS, OS10, IOS XR).
    * :func:`filters_in_use_junos` -- the rows of a Junos set form.
    * :func:`names_a_filter_in_use` /
      :func:`is_a_junos_filter_in_use` -- whether one line has such a
      row, which a parser asks of a line no reader of it takes.
    * :func:`vyos_filter_in_use` -- the use a VyOS setting states, by its
      place in the tree.
    * :class:`VyosBaseChains` -- the base chains of VyOS 1.4 and later.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .limits import ticked

#: The most rows given for the filters in use; one last row counts the
#: rest.
USES_SHOWN = 200

#: The most places a row names; it counts the rest.  A switch's 48 ports
#: are all named.
PLACES_SHOWN = 50

#: The first words of a row.
_ROW = "filter in use: "

#: How the row that counts the uses past :data:`USES_SHOWN` ends.
_MORE = " more filters in use; not listed)"

#: The places a line of the IOS family's shape opens, by its first
#: words.  Under any other header (a class map) no statement is a use,
#: or its row names no place.
_HEADERS = (
    "interface", "line", "vlan", "management", "control-plane",
    "system control-plane", "template", "port-profile", "group", "ntp",
    "zone-pair security",
)

#: The kinds of place that carry traffic through the device; every other
#: one guards the device itself.
_THROUGH = frozenset({
    "", "interface", "vlan", "template", "port-profile", "group", "zone",
    "zone-pair security", "forwarding-options", "routing-instance",
})

#: What the name of a port that leads to the device itself begins with.
_PORTS_OF_THE_BOX = ("lo0", "mgmt", "management", "fxp0", "em0", "me0", "vme")

#: What an ``interface`` line says after the name.
_AFTER_A_NAME = frozenset({"l2transport", "point-to-point", "multipoint"})

#: An interface's type and its number, written apart: `Ethernet 1/1` is
#: `Ethernet1/1`, as the parsers read it.  A keyword is no type.
_TYPE_AND_NUMBER = re.compile(r"(?<!\S)(?!(?:range|preconfigure|breakout) )([A-Za-z][A-Za-z-]*) (?=\d)")

#: A use, as each platform of the IOS family's shape writes it, in a line
#: whose words are one space apart.
_CLI_USES: tuple[re.Pattern[str], ...] = (
    # `ip access-group <name> in`; EOS `ip access-group <name> vrf <vrf>
    # in`; NX-OS `ip port access-group`; OS10 `... mgmt in`; AOS-S
    # `... vlan-in`; IOS XR `ipv4 access-group <name> ingress`.
    re.compile(
        r"(?:(?:ip|ipv4|ipv6|mac|ethernet-services) (?:port )?|mac-)access-group "
        r"(?:common \S+ )?(?:\"[^\"]*\"|\S+)(?: vrf \S+| mgmt| data)?"
        r"(?: (?:in|out|ingress|egress|vlan-in|vlan-out|vlan|connection-rate-filter))?(?!\S)"
    ),
    re.compile(r"ipv6 (?:port )?traffic-filter \S+(?: (?:in|out))?(?!\S)"),
    # A line's: `access-class <name> in`; IOS XR `access-class ingress
    # <name>`; OS10 `ip access-class <name>`.
    re.compile(
        r"(?:(?:ip|ipv4|ipv6) )?access-class (?:(?:ingress|egress) )?\S+"
        r"(?: (?:in|out|ingress|egress))?(?: vrfname \S+| vrf-also)?(?!\S)"
    ),
    re.compile(
        r"apply access-list (?:ip|ipv6|mac) (?:\"[^\"]*\"|\S+)"
        r"(?: (?:in|out|routed-in|routed-out))?(?!\S)"
    ),
    # IOS-XE's zone-based firewall: a port in a zone, and the policy of a
    # zone pair.  A pair with no policy filters nothing of its own.
    re.compile(r"zone-member security \S+(?!\S)"),
    re.compile(r"service-policy type inspect \S+(?!\S)"),
    # The firewall before it, on a port.  UNVERIFIED but for an excerpt of
    # Cisco's command reference; `ipv6 inspect` is by analogy.  The rules
    # themselves are `ip inspect name <name> <protocol>`.
    re.compile(r"(?:ip|ipv6) inspect (?!name )\S+ (?:in|out)(?!\S)"),
)

#: A word each line of :data:`_CLI_USES` holds.
_IN_A_CLI_USE = ("access-", "traffic-filter", "inspect ", "zone-member ")

#: A VLAN access map applied (IOS-XE, NX-OS), up to its list of VLANs.
_VLAN_FILTER = re.compile(r"(vlan filter (?:\S+ ){1,2})vlan-list (?=\S)")

#: A list a server's own line names, which holds who may ask the device
#: itself; the words one space apart.  Each form is from the vendor's
#: command reference, as the text of its page is indexed.
_SERVER_USES: tuple[re.Pattern[str], ...] = (
    # IOS-XE: a number, or `ipv4` or `ipv6` and a name.
    re.compile(r"ip http access-class (?:ipv4 |ipv6 )?\S+(?!\S)"),
    # IOS-XE and NX-OS, on one line; IOS XR, in its `ntp` block.
    re.compile(
        r"(?:ntp )?access-group (?:vrf \S+ )?(?:ipv4 |ipv6 )?"
        r"(?:peer|query-only|serve|serve-only) \S+(?: kod)?(?!\S)"
    ),
    # EOS: every SNMP request in a VRF, the default one where none is
    # named.
    re.compile(r"snmp-server (?:ipv4|ipv6) access-list \S+(?: vrf \S+)?(?!\S)"),
    # IOS XR.
    re.compile(
        r"ssh server (?:netconf )?vrf \S+ (?:ipv4|ipv6) access-list \S+"
        r"(?: (?:ipv4|ipv6) access-list \S+)?(?!\S)"
    ),
    # IOS-XE, a group's users; a release may print the context and the
    # views after the list.  Of an SNMPv3 group only: the name of a v1 or
    # v2c group can be a community string.
    re.compile(
        r"snmp-server group \S+ v3 (?:auth|noauth|priv)"
        r"(?: (?:context|match|read|write|notify) \S+)*+ access "
        r"(?:ipv6 \S+(?: (?!(?:context|match|read|write|notify) )\S+)?|\S+)(?!\S)"
    ),
)

#: What follows an AOS-CX list that is applied to the control plane.
_CONTROL_PLANE = re.compile(r" control-plane( vrf \S+)?(?!\S)")

#: A Junos filter in use on a unit, on an interface, in a VLAN or on a
#: forwarding table, in the set form, its words one space apart.
_JUNOS_USE = re.compile(
    r"set (?:groups (?P<group>\"[^\"]*\"|\S+) )?"
    r"(?:interfaces (?P<port>(?:interface-range )?\S+)(?: unit (?P<unit>\S+))?"
    r"|(?:routing-instances (?P<instance>\S+) )?"
    r"(?:(?:vlans|bridge-domains) (?P<vlan>\S+)(?: forwarding-options)?|forwarding-options))"
    r"(?P<family> family \S+)? (?P<word>filter|simple-filter|flood)"
    r" (?P<way>input-list|output-list|input|output) (?P<names>.+)"
)

#: A word each line has that :func:`filters_in_use_junos` looks at.
_IN_A_JUNOS_USE = ("filter ", "flood ", "apply-groups ", "security zones ", "security policies ")

#: A name in what follows a Junos ``input-list`` or ``apply-groups``: a
#: quoted one whole, and no bracket.
_JUNOS_NAME = re.compile(r"\"[^\"]*\"|[^\s\[\]\"]+")

#: A port in a security zone of an SRX.
_JUNOS_ZONE = re.compile(
    r"set (?:groups (?P<group>\"[^\"]*\"|\S+) )?security zones "
    r"(?P<zone>security-zone \S+|functional-zone management) interfaces (?P<port>\S+)"
)

#: A security policy of an SRX, between two zones or global, or the pair
#: of zones alone.
_JUNOS_POLICY = re.compile(
    r"set (?:groups (?P<group>\"[^\"]*\"|\S+) )?security policies "
    r"(?:(?P<all>global)|from-zone (?P<source>\S+) to-zone (?P<to>\S+))"
    r"(?: policy (?P<name>\S+))?"
)

#: What an SRX does with a packet no policy takes, where the config
#: states it.
_JUNOS_DEFAULT_POLICY = re.compile(
    r"set (?:groups (?P<group>\"[^\"]*\"|\S+) )?security policies default-policy (?P<what>\S+)"
)

#: The groups of a chassis cluster's nodes, which ``${node}`` applies.
_NODE_GROUPS = frozenset({"node0", "node1"})

#: The directions of a VyOS interface's firewall.
_VYOS_WAYS = frozenset({"in", "out", "local"})

#: What a VyOS base chain is of, and the hooks it is on.
_VYOS_FAMILIES = frozenset({"ipv4", "ipv6", "bridge"})
_VYOS_HOOKS = frozenset({"forward", "input", "output", "prerouting"})

#: The most nodes a VyOS setting that is a use is in (a zone's, in the
#: set form, where each word is a node).
VYOS_USE_DEPTH = 6


class FiltersInUse:
    """The filters a config has in use, in the order they are met."""

    def __init__(self) -> None:
        # A row's kind of place and statement, to the places it names.
        self._places: dict[tuple[str, str], dict[str, None]] = {}
        # Of these, the ones that guard the device itself.
        self._of_the_box: set[tuple[str, str]] = set()

    def add(self, statement: str, kind: str = "", name: str = "", *, box: bool = False) -> None:
        """Note that *statement* is in use at the place *kind* *name*.

        Args:
            statement: The use, as the source writes it.
            kind: The word for the place (``interface``, ``line``); empty
                where the source states none.
            name: The place's name in the source; empty where the kind
                says it all.
            box: Whether the use guards the device itself where neither
                *kind* nor *name* says so.
        """
        key = (kind, statement)
        self._places.setdefault(key, {})[name] = None
        if box or kind not in _THROUGH or name.lower().startswith(_PORTS_OF_THE_BOX):
            self._of_the_box.add(key)

    def rows(self) -> list[str]:
        """A row for each filter and kind of place: those that guard the
        device itself first, then the others, each in the order met; past
        :data:`USES_SHOWN` one more row counts the rest."""
        keys = sorted(self._places, key=lambda key: key not in self._of_the_box)
        rows = [self._row(key) for key in keys[:USES_SHOWN]]
        if len(keys) > USES_SHOWN:
            rows.append(f"({len(keys) - USES_SHOWN}{_MORE}")
        return rows

    def _row(self, key: tuple[str, str]) -> str:
        kind, statement = key
        if not kind:
            return f"{_ROW}{statement}"
        names = [name for name in self._places[key] if name]
        shown = ", ".join(names[:PLACES_SHOWN])
        more = len(names) - PLACES_SHOWN
        if more > 0:
            shown += f" and {more} more"
        return f"{_ROW}{statement}, on {kind} {shown}".rstrip()


def filters_lost(rows: int) -> str:
    """What a job says that *rows* rows on filters in force hold."""
    return (
        "The source has packet filters in force that the output does not: traffic "
        "they held back may pass, and traffic they allowed may stop.  "
        f"{rows} row(s) of what was not translated say where, and count the "
        "rules in force, allow rules included; set them up by hand."
    )


def is_a_filter_row(row: str) -> bool:
    """Whether *row* says a filter in use: a row of
    :class:`FiltersInUse` or of :func:`rules_in_force`, marked or not."""
    return row.startswith(_ROW) or (row.startswith("(") and _MORE in row)


def rules_in_force(where: str, count: int, *, also: str = "") -> str:
    """The row of a table of rules that filters without being applied
    anywhere: *where* it is, as the source writes it, and how many of its
    rules are in force, the allow rules among them.

    Args:
        where: The table (``config firewall policy``).
        count: Its rules that are not disabled; 0 where *also* is what
            it does.
        also: What the table does with a packet no rule takes, where the
            source states it.
    """
    said = [f"{count} rule(s) in force (allow rules included)"] if count else []
    return ", ".join([f"{_ROW}{where}", *said, *([also] if also else [])])


def _cli_use(line: str) -> tuple[str, str, str, bool] | None:
    """What *line* puts in use: the statement, the kind and name of the
    place where the line itself says it (an AOS-CX list applied to the
    control plane, a VLAN access map with its VLANs), and whether it is a
    server's own list, which guards the device; None for a line that is
    no use."""
    if line.startswith("vlan filter "):
        words = " ".join(line.split())
        match = _VLAN_FILTER.match(words)
        if match is None:
            return None
        return match[1].rstrip(), "vlan", words[match.end():].replace(", ", ","), False
    if not line.startswith("snmp-server group ") and not any(
        word in line for word in _IN_A_CLI_USE
    ):
        return None
    words = " ".join(line.split())
    for pattern in _CLI_USES:
        match = pattern.match(words)
        if match is not None:
            plane = _CONTROL_PLANE.match(words, match.end())
            if plane is None:
                return match.group(), "", "", False
            return match.group(), "control-plane", (plane.group(1) or "").strip(), False
    for pattern in _SERVER_USES:
        match = pattern.match(words)
        if match is not None:
            return match.group(), "", "", True
    return None


def names_a_filter_in_use(line: str) -> bool:
    """Whether the one line *line*, in column 0, has a row of
    :func:`filters_in_use_cli`: what the parsers of the IOS family's
    shape ask of a line no reader of them takes."""
    return _cli_use(line) is not None


def _place(line: str) -> tuple[str, str]:
    """The kind and the name of the place the header *line* opens; two
    empty strings for a header that opens none."""
    words = line.split()
    lowered = [word.lower() for word in words[:2]]
    for kind in _HEADERS:
        length = kind.count(" ") + 1
        if " ".join(lowered[:length]) == kind:
            name = [word for word in words[length:] if word not in _AFTER_A_NAME]
            joined = " ".join(name)
            return kind, _TYPE_AND_NUMBER.sub(r"\1", joined) if kind == "interface" else joined
    return "", ""


def filters_in_use_cli(raw: str, *, flat: bool = False) -> list[str]:
    """The rows for the filters in use in a config of the IOS family's
    shape.

    A line in column 0 opens a place or is a statement of the top level;
    an indented one is in the place that is open.  Under EOS's
    ``management`` services, ``vrf <name>`` opens that service in the
    VRF.  A filter on a port the router holds configuration for and does
    not have (IOS XR ``interface preconfigure``) is not in use.

    Args:
        raw: The text the parser read, its banners' lines emptied.
        flat: Whether the platform takes a stanza's lines in column 0
            (AOS-S): such a line is in the place that is open.
    """
    uses = FiltersInUse()
    kind = name = ""
    for line in ticked(raw.splitlines()):
        at_the_top = line[:1].isalpha()
        use = _cli_use(line)
        if use is not None:
            statement, own_kind, own_name, of_a_server = use
            if own_kind:
                uses.add(statement, own_kind, own_name)
            elif at_the_top and (of_a_server or not flat):
                uses.add(statement, box=of_a_server)
            elif not (kind == "interface" and name.startswith("preconfigure ")):
                # A zone pair with `self` is of the router's own traffic.
                of_the_box = kind == "zone-pair security" and "self" in name.split()
                uses.add(statement, kind, name, box=of_the_box)
        elif at_the_top:
            opened = _place(line)
            if opened[0] or not flat:
                kind, name = opened
        elif kind == "management" and line.split(None, 1)[:1] == ["vrf"]:
            name = f"{name.partition(' vrf ')[0]} {' '.join(line.split())}"
    return uses.rows()


def is_a_junos_filter_in_use(tokens: Sequence[str]) -> bool:
    """Whether the Junos statement *tokens* (the words after ``set``)
    puts a filter in use where :func:`filters_in_use_junos` looks."""
    if not {"filter", "simple-filter", "flood"}.intersection(tokens):
        return False
    return _JUNOS_USE.match("set " + " ".join(tokens)) is not None


class _JunosPolicies:
    """The security policies of an SRX: how many are in force between
    zones and how many are global, and whether it states that it drops
    what no policy takes.

    A policy is its pair of zones and its name, on however many lines it
    is.  A group's statement with a wildcard (``<*>``) goes to what is
    there already: one for the policies of any name makes none, and a
    named policy for any pair of zones is counted once, where the config
    has a pair of zones.
    """

    def __init__(self) -> None:
        self._between: set[tuple[str, str, str]] = set()
        self._of_any_pair: set[tuple[str, str, str]] = set()
        self._global: set[str] = set()
        self._has_a_pair = False
        # Whether a group states it, to the last statement.
        self._default: dict[bool, str] = {}

    def note(self, match: re.Match[str]) -> None:
        """Note the policy or the pair of zones of :data:`_JUNOS_POLICY`."""
        name = match["name"] or ""
        named = bool(name) and "<" not in name
        if match["all"]:
            if named:
                self._global.add(name)
            return
        pair = (match["source"], match["to"])
        any_pair = "<" in "".join(pair)
        self._has_a_pair |= not any_pair
        if named:
            (self._of_any_pair if any_pair else self._between).add((*pair, name))

    def note_the_default(self, match: re.Match[str]) -> None:
        """Note the statement of :data:`_JUNOS_DEFAULT_POLICY`; one of the
        config itself stands before a group's."""
        self._default[match["group"] is not None] = match["what"]

    def rows(self) -> list[str]:
        """A row for the policies between zones and one for the global."""
        between = len(self._between) + (len(self._of_any_pair) if self._has_a_pair else 0)
        default = self._default.get(False) or self._default.get(True, "")
        also = f"default-policy {default}" if default in ("deny-all", "reject-all") else ""
        rows = []
        if between or also:
            rows.append(rules_in_force("security policies", between, also=also))
        if self._global:
            rows.append(rules_in_force("security policies global", len(self._global)))
        return rows


def _junos_groups_applied(lines: Sequence[str]) -> set[str]:
    """The groups an ``apply-groups`` of *lines* applies, at any level."""
    applied: set[str] = set()
    for line in ticked(lines):
        _, _, names = " ".join(line.split()).partition(" apply-groups ")
        applied.update(name.strip('"') for name in _JUNOS_NAME.findall(names))
    if "${node}" in applied:
        applied |= _NODE_GROUPS
    return applied


def _junos_place(match: re.Match[str]) -> tuple[str, str, str]:
    """Where the use *match* of :data:`_JUNOS_USE` is: the kind and the
    name of the place, and what its statement begins with."""
    instance = match["instance"]
    if match["port"] is not None:
        unit = match["unit"]
        return "interface", match["port"] if unit is None else f"{match['port']}.{unit}", ""
    if match["vlan"] is not None:
        return "vlan", match["vlan"] + (f" (routing-instance {instance})" if instance else ""), ""
    if instance:
        return "routing-instance", instance, "forwarding-options"
    return "forwarding-options", "", ""


def filters_in_use_junos(as_read: str) -> list[str]:
    """The rows for the filters in use in a Junos config: on a unit or
    an interface, for a family or for every one, in a VLAN, and on a
    forwarding table; each security zone of an SRX with its ports; and
    its security policies, counted.  A list (``input-list``) has a row
    for each filter, in the order the list has them, which is the order
    Junos asks them in.

    A group's statement is in use where the group is applied, and its
    row names the group; one of a group nothing applies has no row.

    Args:
        as_read: The set form the parser read, without the statements the
            source had deactivated.
    """
    lines = [
        line for line in ticked(as_read.splitlines())
        if any(word in line for word in _IN_A_JUNOS_USE)
    ]
    applied = _junos_groups_applied(lines)
    uses = FiltersInUse()
    policies = _JunosPolicies()
    for line in ticked(lines):
        words = " ".join(line.split())
        for pattern in (_JUNOS_USE, _JUNOS_ZONE, _JUNOS_POLICY, _JUNOS_DEFAULT_POLICY):
            match = pattern.match(words)
            if match is not None:
                break
        else:
            continue
        group = match["group"]
        if group is not None and group.strip('"') not in applied:
            continue
        of_a_group = f" (group {group})" if group is not None else ""
        if pattern is _JUNOS_POLICY:
            policies.note(match)
        elif pattern is _JUNOS_DEFAULT_POLICY:
            policies.note_the_default(match)
        elif pattern is _JUNOS_ZONE:
            # A wildcard puts no port in a zone.
            if "<" not in match["zone"] + match["port"]:
                uses.add(match["zone"], "interface", match["port"] + of_a_group)
        else:
            kind, name, ahead = _junos_place(match)
            way = f"{ahead}{match['family'] or ''} {match['word']} {match['way']}".strip()
            names = _JUNOS_NAME.findall(match["names"])
            # `input <name> precedence <n>` names one; a list, each word.
            for filter_name in names if way.endswith("-list") else names[:1]:
                uses.add(f"{way} {filter_name}", kind, f"{name}{of_a_group}".strip())
    return [*uses.rows(), *policies.rows()]


def vyos_filter_in_use(
    path: Sequence[str], key: str, value: str,
) -> tuple[str, str, str, bool] | None:
    """The use the VyOS setting *key* *value* states, as the arguments
    of :meth:`FiltersInUse.add`; None for a setting that is no use.

    ``interfaces ethernet eth0 vif 10 firewall in name <f>`` (up to
    1.3), ``firewall interface eth0 in name <f>`` (the first 1.4
    releases), a zone's ``from <zone> firewall name <f>``, and a zone's
    own ``default-firewall name <f>`` and ``intra-zone-filtering
    firewall name <f>``.

    Args:
        path: The words of the nodes the setting is in, from the top.
        key: The setting's word.
        value: Its value, without quotes.
    """
    if key not in ("name", "ipv6-name") or not value or len(path) < 4:
        return None
    way = path[-1]
    if way in _VYOS_WAYS:
        on = None
        if path[0] == "interfaces" and path[-2] == "firewall" and len(path) >= 5:
            on = ".".join([path[2], *path[4:-2:2]])
        elif list(path[:2]) == ["firewall", "interface"] and len(path) == 4:
            on = path[2]
        if on is not None:
            return f"firewall {way} {key} {value}", "interface", on, way == "local"
    if (
        path[0] in ("firewall", "zone-policy") and len(path) == 6
        and path[1] == "zone" and path[3] == "from" and way == "firewall"
    ):
        return f"from {path[4]} firewall {key} {value}", "zone", path[2], False
    if path[0] in ("firewall", "zone-policy") and path[1] == "zone" and (
        list(path[3:]) in (["default-firewall"], ["intra-zone-filtering", "firewall"])
    ):
        return f"{' '.join(path[3:])} {key} {value}", "zone", path[2], False
    return None


class VyosBaseChains:
    """The base chains of VyOS 1.4 and later (``firewall ipv4 input
    filter``): each filters what it sees with no use stated.  One is in
    force that has a rule that is not disabled, or that drops what no
    rule takes; one with neither lets everything through."""

    def __init__(self) -> None:
        # A chain's words, to its rules and whether each is in force.
        self._rules: dict[str, dict[str, bool]] = {}
        self._drops: set[str] = set()

    def note(self, words: Sequence[str]) -> None:
        """Note the setting or the node *words*, the words from the top
        of the tree down to its value."""
        if (
            len(words) < 6 or words[0] != "firewall" or words[1] not in _VYOS_FAMILIES
            or words[2] not in _VYOS_HOOKS or words[3] not in ("filter", "raw")
        ):
            return
        chain = " ".join(words[:4])
        rules = self._rules.setdefault(chain, {})
        if words[4] == "rule":
            rules.setdefault(words[5], True)
            if list(words[6:]) == ["disable"]:
                rules[words[5]] = False
        elif list(words[4:]) == ["default-action", "drop"]:
            self._drops.add(chain)

    def rows(self) -> list[str]:
        """A row for each chain in force, in the order met."""
        return [
            rules_in_force(
                chain, sum(rules.values()),
                also="default-action drop" if chain in self._drops else "",
            )
            for chain, rules in self._rules.items()
            if chain in self._drops or any(rules.values())
        ]
