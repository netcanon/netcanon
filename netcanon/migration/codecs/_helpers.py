"""Shared, vendor-neutral helpers for the CLI / text codecs.

These small pure functions were independently duplicated across several
codecs (the "duplicate rather than lift" convention noted in the older
per-codec docstrings).  Because they are vendor-neutral — IEEE MAC
canonicalisation, RFC 4291 link-local detection, and dotted-mask ⇄ CIDR
conversion — a single shared copy removes the drift risk without coupling
the codecs to one another's grammar.

Import as ``from .._helpers import <name>`` from inside a codec package
(e.g. ``codecs/cisco_iosxe_cli/parse.py``).

The functions that can fail take a keyword-only ``vendor`` argument so the
raised :class:`ParseError` / :class:`RenderError` still names the codec
whose input was malformed (preserving the diagnostics that the previous
per-codec copies emitted).
"""

from __future__ import annotations

import ipaddress
import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable, Collection, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import compress, islice
from operator import eq, ne
from typing import TYPE_CHECKING, Any, Generic, NamedTuple, TypeVar

from .._said import review, review_line
from .._tier3_detection import left_out_rows, row_that_holds_the_job
from ..canonical.intent import is_discard_hop
from ..canonical.transforms import is_every_vlan, its_list_is_a_trunks
from ..canonical.transforms import trunk_untagged_vlan as trunk_untagged_vlan
from ..limits import charge, ticked
from .base import ParseError, RenderError

if TYPE_CHECKING:
    from ..canonical.intent import (
        CanonicalIntent,
        CanonicalInterface,
        CanonicalIPv6Address,
        CanonicalSNMP,
        CanonicalSNMPCommunity,
        CanonicalSNMPTrapHost,
        CanonicalSNMPv3User,
        CanonicalVlan,
    )

_K = TypeVar("_K", bound=Hashable)
_T = TypeVar("_T")


class GrowingIndex(Generic[_K, _T]):
    """Find a record, by key, in a list that grows while a config is
    parsed -- without reading the list again for every line.

    A parser's handler runs once per line.  One that looks through
    everything the earlier lines made (``next(r for r in intent.routes
    if r.name == name)``, ``any(...)``) costs the square of the lines,
    and a config is whatever was pasted: sixteen thousand stanzas of
    one kind held a worker for minutes.  This reads each record once,
    whoever appended it: before every answer it takes in the records
    the list has gained since the last.

    ``get`` returns the FIRST record with a key, as the scan it
    replaces did -- or the LAST, with ``last=True``, for the place
    that used to build ``{record.name: record for record in ...}``
    for every line.

    Two things have to hold while it is in use, and both do for the
    lists a parser fills as it reads: a record's key does not change
    once the record is in the list, and records are not taken out of
    the middle.  A list that was REPLACED, or that became shorter, is
    read again from the start.

    Args:
        records: Returns the list.  Called before every answer, so
            that a list the tree was given anew is the one read.
        key: A record's key.
        last: Of several records with one key, answer with the last
            in the list and not the first.
    """

    def __init__(
        self, records: Callable[[], list[_T]], key: Callable[[_T], _K], *, last: bool = False,
    ) -> None:
        self._records = records
        self._key = key
        self._last = last
        self._first: dict[_K, _T] = {}
        self._list: list[_T] | None = None
        self._read = 0

    def _catch_up(self) -> None:
        records = self._records()
        if records is not self._list or len(records) < self._read:
            self._list, self._first, self._read = records, {}, 0
        first, key = self._first, self._key
        while self._read < len(records):
            record = records[self._read]
            if self._last:
                first[key(record)] = record
            else:
                first.setdefault(key(record), record)
            self._read += 1

    def get(self, key: _K) -> _T | None:
        """The first record in the list whose key is *key*, or ``None``."""
        self._catch_up()
        return self._first.get(key)

    def __contains__(self, key: object) -> bool:
        self._catch_up()
        return key in self._first


class Uniques:
    """Append a value to a list unless the list has it -- what ``if x
    not in lst: lst.append(x)`` does -- without reading the list for
    every value.

    The addresses of one interface, the members of one LAG and the
    route targets of one VRF are each a list of ONE record, and a line
    that adds to one first looks for its value there.  Many lines for
    one record cost their square, on a config with nothing odd in any
    line of it: an index of the records (:class:`GrowingIndex`) does
    not help, because there is only the one.

    One is made per parse, or per pass, and asked about any number of
    lists.  For each list it keeps what the list holds, by key, and
    before every answer takes in what the list has gained since the
    last, whoever appended it.  So an answer is the scan's answer for
    a list that only grows; one that became shorter is read again
    from the start, and a list a record was given anew is another
    list.  What must not happen between two questions about one list
    is an entry being replaced in place, or one taken out and another
    put in.

    *key* is for values that cannot be hashed (a pydantic record).  It
    has to be equal for two values that are equal, and the same
    function every time one list is asked about; values under one key
    are still compared with ``==``, so a key that is too coarse costs
    time and never an answer.
    """

    def __init__(self) -> None:
        # id(list) -> [the list, its values by key, how many of its
        # entries have been read].  The list is held, so its id cannot
        # be given to another list.
        self._lists: dict[int, list] = {}

    def _entry(self, items: list, key: Callable | None) -> list:
        """What is kept for *items*, with the entries the list has
        gained since the last question taken in."""
        entry = self._lists.get(id(items))
        if entry is None or len(items) < entry[2]:
            entry = self._lists[id(items)] = [items, {}, 0]
        values = entry[1]
        for at in range(entry[2], len(items)):
            item = items[at]
            values.setdefault(item if key is None else key(item), []).append(item)
        entry[2] = len(items)
        return entry

    def add(self, items: list, value: object, key: Callable | None = None) -> bool:
        """Append *value* to *items* unless it is there.

        Args:
            items: The list.  It is held from the first question on.
            value: What to append.
            key: A key for a value that cannot be hashed.

        Returns:
            True if *value* was appended.
        """
        entry = self._entry(items, key)
        same = entry[1].setdefault(value if key is None else key(value), [])
        if value in same:
            return False
        same.append(value)
        items.append(value)
        entry[2] += 1
        return True


def address_key(address: object) -> tuple:
    """A key for :class:`Uniques` over IPv4 address records: fields
    that two equal addresses share.  (Comparing the records themselves,
    one against every other, is what made 8,000 secondary addresses on
    one SVI take 28 seconds: a record is compared field by field.)"""
    return (
        address.ip, address.prefix_length, address.is_secondary,  # type: ignore[attr-defined]
        address.virtual_gateway_address, address.virtual_gateway_mac,  # type: ignore[attr-defined]
    )


#: What a renderer that writes no anycast form says of an address that
#: is its own anycast gateway (``ip == virtual_gateway_address``: Arista
#: ``ip address virtual``, an NX-OS SVI under ``fabric forwarding mode
#: anycast-gateway``).  Every switch of the source's fabric holds that
#: address; written as an address of the interface, it is this switch's
#: own, and two switches given the output hold the same address.  Up to
#: 0.8.2 six renderers wrote it so and said nothing: the validation
#: result listed the gateway as lost, which is not what the output did
#: with the address.
_ANYCAST_AS_ITS_OWN = (
    "{address} is an anycast gateway, the same address on every switch "
    "of the source's fabric, and no form for one is written here: it is "
    "written as this switch's own address, which two switches given this "
    "output both hold"
)


def anycast_written_as_its_own(address: object) -> str:
    """The words of a review line for *address*, written by a renderer
    that writes no anycast form as an address of the interface; ``""``
    for an address that is not its own anycast gateway.

    A gateway BESIDE an address of the interface's own (Junos
    ``virtual-gateway-address``, Arista ``ip virtual-router address``,
    AOS-CX ``active-gateway``) is not this: the address is the
    switch's own, and only the gateway is lost, which the validation
    result says.

    Args:
        address: An IPv4 or IPv6 address record.

    Returns:
        The words, without a marker, or ``""``.
    """
    ip = getattr(address, "ip", "")
    if not ip or getattr(address, "virtual_gateway_address", "") != ip:
        return ""
    return _ANYCAST_AS_ITS_OWN.format(
        address=f"{ip}/{address.prefix_length}",  # type: ignore[attr-defined]
    )


def anycast_said(addresses: Iterable[object], where: str) -> list[str]:
    """:func:`anycast_written_as_its_own` for each of *addresses* that is
    its own anycast gateway, each said as a warning of the job
    (:func:`netcanon.migration._said.review`), for a renderer to write
    after its ``review:`` marker beside the address.

    Args:
        addresses: The address records a renderer writes for one
            interface.
        where: What the lines are in (``interface <name>``).

    Returns:
        The words of each line, in the order of *addresses*.
    """
    said: list[str] = []
    for why in map(anycast_written_as_its_own, addresses):
        if why:
            said.append(review(why, where))
    return said


#: What a renderer that writes a first-hop redundancy group under a
#: protocol of its own says of a group of another: OS10 writes each
#: group as VRRP, and NX-OS writes as HSRP each group its ``vrrp`` form
#: does not hold.  HSRP, VRRP and CARP do not peer with one
#: another, so a router of the source's group that keeps its protocol
#: and the switch given the output would each take the gateway.  Up to
#: 0.8.2 both renderers wrote such a group so and said nothing: the
#: capability matrix declares the group's mode lossy, which a job whose
#: only loss it was did not show.
_WRITTEN_AS_ANOTHER_PROTOCOL = (
    "{a} {source} group is written as {b} {target} group{why}; {target} "
    "does not peer with {source}, so a router of the group left on "
    "{source} and this switch would both take the gateway -- replace "
    "every router of the group, or change the protocol by hand"
)

#: The reason the line gives where its renderer gives none.
_THE_ONE_PROTOCOL = ", the one first-hop protocol written here"


def _article(acronym: str) -> str:
    """``an`` before an acronym said letter by letter whose first letter
    is said with a vowel (``an HSRP``), ``a`` otherwise (``a VRRP``, ``a
    CARP``)."""
    return "an" if acronym[:1] in "AEFHILMNORSX" else "a"


def written_as_another_protocol(
    group: object, protocol: str, where: str, why: str = "",
) -> str:
    """The words of a review line for *group*, written by a renderer as
    a group of *protocol*, said as a warning of the job
    (:func:`netcanon.migration._said.review`); ``""`` for a group of
    *protocol*.  The words name the group's own protocol, so that the
    operator knows which routers will not peer with it.

    Args:
        group: A first-hop redundancy group record (its ``mode`` names
            its protocol; an empty one is VRRP, the tree's default).
        protocol: The protocol the renderer writes the group as
            (``"hsrp"``, ``"vrrp"``).
        where: What the line is in (``interface <name>, hsrp <id>``);
            the warning names it.
        why: Why the group is written so, where the renderer has a form
            of the group's protocol that does not hold it (NX-OS's
            ``vrrp``); by default, that *protocol* is the one first-hop
            protocol the renderer writes.

    Returns:
        The words, without a marker, or ``""``.
    """
    source = (getattr(group, "mode", "") or "vrrp").upper()
    target = protocol.upper()
    if source == target:
        return ""
    return review(
        _WRITTEN_AS_ANOTHER_PROTOCOL.format(
            a=_article(source), source=source, b=_article(target), target=target,
            why=f": {why}" if why else _THE_ONE_PROTOCOL,
        ),
        where,
    )


#: The kinds of routing instance that are a routing table of their own:
#: a VRF, and a Junos virtual router (a VRF with no VPN).  Another kind
#: -- an EVPN MAC-VRF (EOS ``router bgp`` / ``vlan``, Junos
#: ``instance-type mac-vrf``), a Junos virtual switch -- is a layer-2
#: instance.
L3_INSTANCE_TYPES = frozenset({"vrf", "virtual-router"})


def written_as_a_vrf_said(ri: Any, where: str, *, with_targets: bool) -> str:
    """The comment text, said as a warning of the job, for a routing
    instance of the source that is not a routing table of its own
    (:data:`L3_INSTANCE_TYPES`) and that a renderer writes as a VRF.

    Such a VRF is one the source does not have.  Where the renderer
    gives it the instance's RD and route-targets, they are an EVPN
    instance's, and a VRF that takes them imports routes no VRF of the
    source did.  Up to 0.8.2 IOS-XE CLI, IOS XR, NX-OS, OS10 and VyOS
    wrote an EOS or Junos MAC-VRF as a VRF and said nothing; AOS-CX said
    that its RD and route-targets were left out.

    Args:
        ri: The routing instance.
        where: What the line is said of (``vrf <name>``).
        with_targets: Whether the renderer writes the instance's RD or
            route-targets on the VRF.

    Returns:
        The words of the line, or ``""`` for an instance that is a
        routing table of its own.
    """
    if ri.instance_type in L3_INSTANCE_TYPES:
        return ""
    why = (
        f"the source's routing instance {ri.name} is of type "
        f"{ri.instance_type}, not a VRF: it is written here as a VRF, "
        "which the source does not have"
    )
    if with_targets and (ri.route_distinguisher or ri.rt_imports or ri.rt_exports):
        why += (
            ", with its rd and route-targets, which are an EVPN "
            "instance's and import routes into a VRF that no VRF of the "
            "source did"
        )
    return review(why, where)


#: Every VLAN id, once: the int at index N is N (0 is there only to
#: make that so).  A list of ids that is a slice of this holds these
#: objects and makes none of its own, so an id in a list costs the
#: eight bytes of its place there.  Counted from a range it cost a new
#: int as well, 38 bytes in all, and a config can state ``1-4094`` on
#: every port it has.  Use :func:`vlan_id_run` to expand a range.
#:
#: A place that makes a list from this counts the ids it is about to
#: make first (``charge("vlan_ids", ...)``): eight bytes an id is
#: still four million ids from a kilobyte of ``2-4000`` tokens.
VLAN_IDS: tuple[int, ...] = tuple(range(4095))

#: Every VLAN id, 1-4094, as one tuple of those ints: what a trunk
#: that carries every VLAN has for a list, before anyone has asked
#: for a list of it.  ``add`` and ``remove`` on the first allowed
#: line of such a trunk start from a copy, which is counted.
EVERY_VLAN_ID: tuple[int, ...] = VLAN_IDS[1:]

#: What a refusal says was counted, for the ids no character of the
#: config stands for (a refusal quotes eighty characters, so the
#: words come first and the name after).
_NO_LIST_IS_EVERY_VLAN = "a trunk with no allowed list, which is every VLAN"
_STANZA_MET_AGAIN = "the allowed list of a stanza that is met again"
_A_MEMBER_CARRIES_ITS_LAG = "the allowed list a LAG member takes from its LAG"


def vlan_id_run(low: int, high: int) -> list[int]:
    """The VLAN ids *low* to *high*, both included, as a new list
    whose entries are the shared ints of :data:`VLAN_IDS`.

    Equal to ``list(range(low, high + 1))`` for ``1 <= low`` and
    ``high <= 4094``, which the caller has to have seen to: a slice
    does not refuse a bound, it stops at the end of the tuple.  The
    caller counts them, too, before it asks: it knows what the config
    wrote, which a refusal quotes.
    """
    return list(VLAN_IDS[low:high + 1])


#: What a trunk's allowed list says (:func:`trunk_list_says`).  On a
#: trunk the list means what it says: an empty list is NO VLAN, a list
#: of every id (1-4094) is EVERY VLAN, and any other list is the list.
#: There is no value for "not stated".
TRUNK_NONE = "none"
TRUNK_ALL = "all"
TRUNK_SOME = "some"

#: What a trunk carries when its config states NO allowed list, by
#: codec: the platform's own default.  The ONE place this is written.
#: A parser fills an unstated list from it, for a port that says it
#: is a trunk (:class:`TrunksByName`, which asks
#: :func:`unstated_trunk_list`), and the ``switchport`` renderers
#: write no allowed line for the list that is their platform's
#: default, which is what the device prints
#: (:func:`switchport_trunk_allowed_value`).
#:
#: * IOS-XE, EOS, NX-OS: every VLAN.  A trunk with no ``switchport
#:   trunk allowed vlan`` line carries all of them.  (NX-OS keeps a
#:   block of ids for itself, 3968-4047 unless it is moved; the list
#:   is the 4,094 ids all the same, because only that list makes a
#:   renderer write its form for every VLAN.)
#: * AOS-CX: every VLAN.  Defining a native VLAN makes the switch
#:   run ``vlan trunk allowed all`` itself.
#: * OS10: none.  A trunk carries untagged traffic on its access
#:   VLAN and no tagged VLAN until an allowed line names one.  (The
#:   allowed line of OS10 names tagged VLANs only; its parser then
#:   adds the access VLAN to the list, by
#:   :data:`NATIVE_VLAN_AND_THE_LIST`.)
#: * Junos: none.  A trunk is a member of the VLANs its ``vlan
#:   members`` name.
#:
#: The vendors' own sentences, with their sources, are in
#: ``docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md``.
#:
#: A codec whose parser can make a trunk is here, or it is named with
#: its reason among the codecs that have no allowed list, in
#: ``tests/unit/migration/test_a_trunk_says_none_nothing_or_all.py``; the
#: test fails for a public codec that is in neither.  (AOS-S is one of
#: those: a port is a trunk there only by being tagged in a VLAN.)
TRUNK_THAT_STATES_NO_LIST: dict[str, str] = {
    "arista_eos": TRUNK_ALL,
    "aruba_aoscx": TRUNK_ALL,
    "cisco_iosxe_cli": TRUNK_ALL,
    "cisco_nxos": TRUNK_ALL,
    "dell_os10": TRUNK_NONE,
    "juniper_junos": TRUNK_NONE,
}


#: How a platform's text states the VLAN a trunk carries untagged
#: (:data:`NATIVE_VLAN_AND_THE_LIST`).
LIST_DECIDES = "list decides"
BESIDE_THE_LIST = "beside the list"

#: Where a platform's TEXT states the VLAN a trunk carries untagged,
#: by codec.  The ONE place this is written.
#:
#: In the tree a trunk's allowed list is what the port carries, its
#: native VLAN among them, and the native VLAN says which of them
#: goes untagged.  A native VLAN the list does not hold is stated
#: and not carried (:func:`trunk_untagged_vlan`: read a trunk
#: through it, never from ``trunk_native_vlan`` alone).  A platform's
#: text says that in one of two ways:
#:
#: * :data:`LIST_DECIDES` -- IOS-XE, EOS, NX-OS, AOS-CX, Junos.  The
#:   native VLAN is a line of its own, and the allowed line (``vlan
#:   members`` on Junos) can name it or leave it out: both are text
#:   these platforms print.  The parser puts the list the text
#:   states and the renderer writes the list as it stands, so a
#:   native line beside a list that leaves the VLAN out comes back
#:   as it went.  (Junos here is the ELS grammar, which is what its
#:   codec writes: ``interface-mode trunk`` and ``native-vlan-id`` on
#:   the physical interface.  The older grammar -- ``port-mode
#:   trunk`` and ``native-vlan-id`` under the unit -- states the
#:   native VLAN beside its members, and a native VLAN that is ALSO
#:   on the members is sent tagged there: the Junos parser reads that
#:   statement by itself, putting a native VLAN off the members into
#:   the list, and says one on them in a row.)
#: * :data:`BESIDE_THE_LIST` -- OS10.  The untagged VLAN is the
#:   trunk's ``switchport access vlan`` line, and the allowed line
#:   names tagged VLANs: one VLAN is not on both.  The parser adds
#:   the access VLAN to the list it puts (:func:`trunk_list_read`)
#:   and the renderer takes the native VLAN out of the list it
#:   writes (:func:`trunk_list_written`).  Both ask this table, by
#:   the codec's name.
#:
#: The value says how the text is WRITTEN, which is all a codec
#: needs of it.  What a device then does with a native VLAN its
#: list leaves out is the vendor's to say, and not every vendor
#: says it: the sentences, their sources and what is not
#: established are in
#: ``docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md``.
#: A trunk that carries an untagged VLAN is written with that VLAN
#: in its list for every :data:`LIST_DECIDES` target.  The vendor
#: says the list has to hold it on AOS-CX, on IOS-XE and NX-OS for
#: the default native VLAN 1, and -- as a requirement to receive --
#: in the Junos grammar written here; for another native VLAN on
#: IOS-XE and NX-OS that is an inference from the vendor's rule, and
#: for EOS it is not established.  It is NOT a rule for platforms
#: in general: where the untagged VLAN is stated beside the list,
#: naming it in the list as well can mean something else.
#:
#: Every codec of :data:`TRUNK_THAT_STATES_NO_LIST` is here and no
#: other is;
#: ``tests/unit/migration/test_the_list_holds_the_native_vlan.py``
#: fails for a codec that is in one table and not the other.  (AOS-S
#: is in neither, for the one reason: it is told VLAN by VLAN.  Its
#: port records are made by ``project_vlan_to_switchport``, which
#: puts the VLAN a port is untagged in into the port's list.)
NATIVE_VLAN_AND_THE_LIST: dict[str, str] = {
    "arista_eos": LIST_DECIDES,
    "aruba_aoscx": LIST_DECIDES,
    "cisco_iosxe_cli": LIST_DECIDES,
    "cisco_nxos": LIST_DECIDES,
    "dell_os10": BESIDE_THE_LIST,
    "juniper_junos": LIST_DECIDES,
}


#: What a trunk that states no native VLAN has for one, where that
#: is not an id (:data:`TRUNK_THAT_STATES_NO_NATIVE`).
NATIVE_NONE = "none"
NATIVE_OF_THE_SWITCH = "the switch's default VLAN"

#: The native VLAN of a trunk whose config states NONE, by codec: the
#: platform's own default.  The ONE place this is written.
#:
#: In a tree a parser made, ``trunk_native_vlan is None`` says that
#: the port carries no VLAN untagged, as far as its platform's text
#: AND its platform's default go.  What a platform does with a
#: statement that is not there is a fact about the SOURCE, and only
#: its parser knows it.  So the parser of a platform whose trunk has
#: a default native VLAN puts that VLAN (:class:`TrunksByName`, which
#: asks :func:`unstated_native_vlan`), as it puts the list of a trunk
#: that states none (:data:`TRUNK_THAT_STATES_NO_LIST`) -- and, like
#: the list, only for a port that SAYS it is a trunk.  And the
#: ``switchport`` renderers write no native line for the VLAN that is
#: their platform's default (:func:`switchport_trunk_native_value`):
#: no real capture of the three prints one.  The other way, a trunk
#: that carries NO VLAN untagged and whose list holds the default is
#: owed a form that says so on a target that has a default
#: (:func:`wants_no_untagged_vlan`): written no native line, it would
#: carry the default VLAN untagged there.
#:
#: * IOS-XE, EOS, AOS-CX: VLAN 1, in each vendor's own sentence.
#: * NX-OS: VLAN 1, in two sentences of one Cisco page: such a
#:   trunk "uses the default VLAN", and "The default VLAN is
#:   VLAN1."
#: * Junos: :data:`NATIVE_NONE`.  Untagged packets are dropped on a
#:   trunk that states no ``native-vlan-id``.
#: * OS10: :data:`NATIVE_OF_THE_SWITCH`.  Dell's sentence says the
#:   native VLAN of a port is the default VLAN of the switch.  Which
#:   id that is is a setting of the switch, which a trunk's stanza
#:   does not state, so it is NOT filled in: an OS10 trunk that
#:   states no access VLAN is left with no native VLAN -- the reading
#:   that carries fewer.  (No committed capture has such a trunk.)
#:   As a TARGET the default has no id either, so no "does the list
#:   hold it" can be asked: a trunk with no native VLAN is written
#:   ``no switchport access vlan`` under a review line, by its
#:   renderer, and not through :func:`wants_no_untagged_vlan` --
#:   unless another record of the interface states its untagged VLAN
#:   (a native VLAN, or an access VLAN), which the line would take
#:   back.
#:
#: The vendors' sentences, with their sources, are in
#: ``docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md``
#: (the table "And when the config states no untagged VLAN at all").
#:
#: Every codec of :data:`TRUNK_THAT_STATES_NO_LIST` is here and no
#: other is;
#: ``tests/unit/migration/test_the_list_holds_the_native_vlan.py``
#: fails for a codec that is in one of the three trunk tables and not
#: in all of them.  (AOS-S is in none, for the one reason: it is told
#: VLAN by VLAN.  HPE's sentences say a port is in the default VLAN
#: until it is removed from it, and not whether tagged or untagged,
#: so nothing is filled in for it either.  As a target it is asked
#: VLAN by VLAN too: its renderer takes a name the output tags
#: somewhere, lists untagged nowhere and names on no line of VLAN 1
#: out of VLAN 1 with ``no untagged``, and writes a trunk that
#: carries VLAN 1 tagged in a ``vlan 1`` stanza where the tree has no
#: VLAN 1 record.)
TRUNK_THAT_STATES_NO_NATIVE: dict[str, int | str] = {
    "arista_eos": 1,
    "aruba_aoscx": 1,
    "cisco_iosxe_cli": 1,
    "cisco_nxos": 1,
    "dell_os10": NATIVE_OF_THE_SWITCH,
    "juniper_junos": NATIVE_NONE,
}


def trunk_list_read(
    codec: str, stated: list[int], untagged: int | None,
) -> list[int]:
    """The allowed list a parser of *codec* puts for a trunk whose
    allowed line names *stated* and whose text states *untagged* as
    the VLAN it carries untagged.

    Where the list decides (:data:`LIST_DECIDES`) the text says what
    the tree says: *stated*, whether or not it names the native VLAN.
    Where the untagged VLAN is stated beside the list
    (:data:`BESIDE_THE_LIST`) the trunk carries it whatever the
    allowed line names, so it is added to the list -- unless there
    is none, or the line names it already.  It goes before the first
    id greater than it, so that a list in rising order stays in
    rising order, and ``2-4094`` beside VLAN 1 is the list of every
    VLAN in the order :func:`...canonical.transforms.is_every_vlan`
    knows at sight.

    *stated* itself where nothing is added; a new list otherwise.

    Args:
        codec: A codec of :data:`NATIVE_VLAN_AND_THE_LIST`.
        stated: The ids the allowed line names (the platform's list
            for a trunk with no line, where it has none).
        untagged: The VLAN the text states untagged, or ``None``.

    Raises:
        KeyError: *codec* is not in the table.
    """
    if (
        NATIVE_VLAN_AND_THE_LIST[codec] == LIST_DECIDES
        or untagged is None or untagged in stated
    ):
        return stated
    at = next(
        (n for n, vid in enumerate(stated) if vid > untagged), len(stated),
    )
    return [*stated[:at], untagged, *stated[at:]]


#: The VRRP version a group runs where its config states none
#: (``CanonicalVRRPGroup.vrrp_version``), by the codec whose parser
#: reads such a group: the "not stated" of the contributor rules, for a
#: VRRP group as :data:`TRUNK_THAT_STATES_NO_NATIVE` is for a trunk.  A
#: parser puts the value for a group whose text states no version, and
#: a renderer leaves a version out only where its own parser reads the
#: same value back.  ``None`` is "not established": no vendor page that
#: could be read says it, and the group is left with no version --
#: never another platform's default.
#:
#: * IOS-XE CLI: 2, for a group of the classic form (``vrrp <id> ip``)
#:   with no IPv6 virtual address, in a config with no ``fhrp version
#:   vrrp v3``.  Cisco's First Hop Redundancy Protocols configuration
#:   guide for IOS XE 16.12.1 (NCS 4200), "VRRPv3 Protocol Support",
#:   Prerequisites: "By default, the VRRP version is set to version 2."
#:   And its command reference, ``fhrp version vrrp v3``, Command
#:   Default: "VRRPv3 and VRRS configuration on a device is not
#:   enabled."  A group of the ``address-family`` form is version 3,
#:   the form of version 3 alone, whatever this table says.
#: * RouterOS: 3, in an export whose header states RouterOS 7.
#:   MikroTik's RouterOS manual, CLI reference ``/interface vrrp``
#:   (7.26), ``version``: "Which VRRP version to use. Default: `3`."
#:   No page of RouterOS 6 could be read, so an export of another
#:   release, or of none stated, is left with no version.
#: * NX-OS: 2, for a group of ``feature vrrp``.  Cisco's Nexus 9000
#:   NX-OS unicast routing configuration guide, release 10.1(x),
#:   "Configure VRRP": "use the no feature vrrp command ... to remove
#:   the VRRPv2 configuration".  The parser reads a ``vrrp <N>``
#:   group with it; a ``vrrpv3`` group is not read, and said.
#: * FortiOS: None.  Fortinet's CLI reference row for ``set version``
#:   could not be read, and a Technical Tip of 2017 that prints ``set
#:   version 2`` in a default config is not the reference for the
#:   releases read now.  A ``set version`` that is stated is read.  A
#:   group of ``config vrrp6`` is left with none as well: the CLI
#:   reference for 7.0.1 lists no ``version`` in it, and no page read
#:   says which version it runs.
#: * Junos: None.  Juniper's pages say how version 3 is turned on
#:   (``protocols vrrp version-3``, for every group of the device),
#:   which is read, and not what a group runs without it -- a group of
#:   IPv6 included.
#: * EOS: 2.  Arista's EOS User Manual, 4.37.1F, "VRRP and VARP": a
#:   group of IPv4 runs VRRPv2 unless ``vrrp <id> ipv4 version 3`` is
#:   stated (``no vrrp <id> ipv4 version`` goes back to 2), and IPv6
#:   "only supports version 3".  The parser gives a group of IPv6
#:   addresses alone 3, whatever this table says; a group of both
#:   families holds the version of its IPv4 addresses.
#: * AOS-CX, AOS-S, OS10: None.  No vendor page was read for it, for a
#:   group of IPv4 or of IPv6.
#: * IOS-XE NETCONF: None, for a document with no VRRP group of IPv6.
#:   OpenConfig's VRRP group has no version, and the codec reads no
#:   ``fhrp version vrrp v3``, so a group of the classic form cannot be
#:   told from one under it.  A document that holds a group of IPv6 and
#:   says it is IOS-XE's (an element of one of Cisco's ``Cisco-IOS-XE-``
#:   models: the probe takes any OpenConfig document) is version 3 for
#:   EVERY group, IPv4 alone included, whatever this table says.  Cisco's
#:   Network Services configuration guide, IOS XE 17.x, "VRRPv3 Protocol
#:   Support": "VRRPv3 supports IPv4 and IPv6 address families while
#:   VRRPv2 only supports IPv4 addresses", and "When VRRPv3 is in use,
#:   VRRPv2 is unavailable."
#: * OPNsense: None.  Its ``vrrp`` virtual IP is a mode no OPNsense page
#:   describes (a CARP group has no VRRP version).
#:
#: Every public codec is here or is named with its reason in
#: ``tests/unit/migration/test_vrrp_version_not_stated.py``, which holds
#: each row to a value typed by hand and each parser to its row.
VRRP_VERSION_NOT_STATED: dict[str, int | None] = {
    "arista_eos": 2,
    "aruba_aoscx": None,
    "aruba_aoss": None,
    "cisco_iosxe": None,
    "cisco_iosxe_cli": 2,
    "cisco_nxos": 2,
    "dell_os10": None,
    "fortigate_cli": None,
    "juniper_junos": None,
    "mikrotik_routeros": 3,
    "opnsense": None,
}


def trunk_list_written(
    codec: str, allowed: Sequence[int], native: int | None,
) -> Sequence[int]:
    """The VLANs a renderer of *codec* names on a trunk's allowed
    line, for a trunk whose list is *allowed* and whose native VLAN
    is *native*.

    Where the list decides (:data:`LIST_DECIDES`): the list as it
    stands.  Where the untagged VLAN is stated beside the list
    (:data:`BESIDE_THE_LIST`): the list WITHOUT the native VLAN, so
    that no VLAN is on that line and on the line of the untagged
    VLAN.  A native VLAN the list does not hold is not carried, and
    there is nothing to take out.

    *allowed* itself where nothing is taken out; a new list
    otherwise.

    Args:
        codec: A codec of :data:`NATIVE_VLAN_AND_THE_LIST`.
        allowed: The trunk's ``trunk_allowed_vlans``.
        native: Its ``trunk_native_vlan``.

    Raises:
        KeyError: *codec* is not in the table.
    """
    if (
        NATIVE_VLAN_AND_THE_LIST[codec] == LIST_DECIDES
        or native is None or native not in allowed
    ):
        return allowed
    return [vid for vid in allowed if vid != native]


def is_a_numbered_tunnel(name: str) -> bool:
    """Whether *name* is ``Tunnel`` and its number, the name IOS and
    NX-OS give a tunnel interface -- the one a stanza with no mode line
    makes a GRE tunnel of.  A name that only begins with the letters
    (``tunnel-ip6``, ``tunnel-te1``) is no such interface."""
    return re.fullmatch(r"tunnel\d+", name, re.IGNORECASE) is not None


def tunnel_written_as_gre(kind: str, platform: str) -> str:
    """Why a review line stands beside a tunnel that is written as
    GRE and is not GRE in the tree.

    Args:
        kind: The tree's ``tunnel_type``, lower case; ``""`` where the
            tree holds no kind (a mode its source parser does not
            read, or a source whose form states none).
        platform: The platform that takes a tunnel with no mode line
            for GRE (``"IOS"``, ``"NX-OS"``); ``""`` where the
            renderer itself writes the tunnel as GRE.

    Returns:
        The words of the line, naming the kind and never another
        value.
    """
    held = (
        f"the tunnel's kind is {kind}, which this codec does not write"
        if kind
        else "the tunnel's kind is not in the tree"
    )
    if platform:
        return (
            f"{held}: it is written with no mode line, which {platform} "
            "takes for GRE"
        )
    return f"{held}: it is written as a GRE tunnel"


def tunnel_of_no_kind(platform: str) -> str:
    """Why a review line stands beside a tunnel that the tree holds no
    kind for, written onto a platform whose kind for a tunnel with no
    mode line is not established (Arista EOS, IOS XR).

    Args:
        platform: The target platform, as its vendor page names it.

    Returns:
        The words of the line, naming no value of the tunnel.
    """
    return (
        "the tunnel's kind is not in the tree: it is written with no mode "
        f"line, and what {platform} makes of a tunnel with none is not "
        "established"
    )


def unstated_trunk_list(codec: str, where: str = "") -> list[int]:
    """The allowed list of a trunk of *codec* that states none.

    Every id where the platform's trunk carries every VLAN by default,
    no id where it carries none (:data:`TRUNK_THAT_STATES_NO_LIST`).
    A new list each call; its entries are the shared ints of
    :data:`VLAN_IDS`.

    Every id is 4,094 entries that no character of the config stands
    for: a stanza of two lines makes them, and a config can hold as
    many such stanzas as it likes.  They are counted like the word
    ``all``, BEFORE the list is made, so that a config of many
    default trunks is refused at the limit on VLAN ids and not when
    its lists are already held.

    Args:
        codec: A codec of the table.
        where: The trunk, as the config names it, for a refusal
            to say which was the last one counted.

    Raises:
        KeyError: *codec* is not in the table.
        LimitExceeded: With this list the config names more VLAN
            ids than the limits allow.
    """
    if TRUNK_THAT_STATES_NO_LIST[codec] == TRUNK_ALL:
        charge(
            "vlan_ids", 4094,
            f"{_NO_LIST_IS_EVERY_VLAN}: {where}" if where else _NO_LIST_IS_EVERY_VLAN,
        )
        return vlan_id_run(1, 4094)
    return []


def unstated_native_vlan(codec: str, allowed: Sequence[int]) -> int | None:
    """The native VLAN a parser of *codec* puts for a TRUNK that
    states none and whose allowed list is *allowed*: the platform's
    default native VLAN (:data:`TRUNK_THAT_STATES_NO_NATIVE`) where
    it has one AND the list holds it, and ``None`` otherwise.

    Asked when the list has been resolved -- a trunk with no allowed
    line has the platform's list (:func:`unstated_trunk_list`) -- and
    before the port is put on the VLANs' member lists, so that the
    default VLAN has a record and the port is its untagged member.

    ``None`` where the list leaves the default out: nothing is
    filled in.  In the tree a native VLAN outside its list is
    *stated and not carried* (:func:`trunk_untagged_vlan`), and that
    is for a line the config HAS: the targets that state the
    untagged VLAN apart write a review line for it, and a trunk that
    stated nothing is owed none.  (What a switch does with a native
    VLAN its list leaves out is each vendor's to say, and for EOS it
    is not established: the vendor-reference page has the
    sentences.)

    ``None`` as well where the platform has no default (Junos), or
    has one that its text does not give the id of (OS10).

    The caller asks for a port that says it is a trunk, and for no
    other (:meth:`TrunksByName.settle`); and not for one whose text
    says its native VLAN is sent TAGGED
    (:meth:`TrunksByName.native_is_tagged`).

    Args:
        codec: A codec of the table.
        allowed: The port's ``trunk_allowed_vlans``, resolved.

    Raises:
        KeyError: *codec* is not in the table.
    """
    default = TRUNK_THAT_STATES_NO_NATIVE[codec]
    if isinstance(default, int) and default in allowed:
        return default
    return None


def switchport_trunk_native_value(
    codec: str, allowed: Sequence[int], native: int | None,
) -> int | None:
    """What follows ``switchport trunk native vlan`` on *codec*
    (IOS-XE, EOS, NX-OS), or ``None`` for no line.

    No line for a port with no native VLAN.  And no line for the VLAN
    that is the platform's own for a trunk with no line
    (:data:`TRUNK_THAT_STATES_NO_NATIVE`) where the port's list holds
    it: it is the default, no real capture of the three prints a
    line for it, and a trunk that stated none comes back as it went.
    By the vendors' sentences the port is the same with the line and
    without.

    A native VLAN the list does NOT hold is written whatever its id.
    It is stated and not carried (:func:`trunk_untagged_vlan`), and
    that is a statement of the config, which a default is not.

    Asked for a port that is written as a TRUNK.  The default is a
    trunk's, and a parser puts it back only for a port that says it
    is one (:meth:`TrunksByName.settle`): the IOS-XE renderer, which
    also writes the trunk lines of a port in another mode, writes
    the native line of such a port as it stands.

    (AOS-CX does not ask: its captures print ``vlan trunk native 1``
    on every trunk, and its renderer writes the line.)

    Args:
        codec: A codec of the table.
        allowed: The port's ``trunk_allowed_vlans``.
        native: Its ``trunk_native_vlan``.

    Raises:
        KeyError: *codec* is not in the table.
    """
    if (
        native == TRUNK_THAT_STATES_NO_NATIVE[codec]
        and trunk_untagged_vlan(allowed, native) is not None
    ):
        return None
    return native


def wants_no_untagged_vlan(
    codec: str, allowed: Sequence[int], native: int | None,
) -> bool:
    """Whether a TRUNK whose list is *allowed* and whose native VLAN
    is *native* is to be written *codec*'s form for "this trunk
    carries no VLAN untagged".

    So it is where the tree gives the port no native VLAN -- in a
    tree a parser made that is a port that carries no VLAN untagged
    -- and its list holds the platform's default native VLAN
    (:data:`TRUNK_THAT_STATES_NO_NATIVE`, where that is an id).
    Written no native line, such a trunk has the default as its
    native VLAN on the target, and carries it untagged: a VLAN the
    source carried tagged.

    Nothing is wanted where the list leaves the default out: the
    default native VLAN is then off the list, which is how a native
    VLAN that is not carried is written.  Nor where the tree states
    a native VLAN: a line for it is written, and the default is not
    in force.  Nor on a platform whose default is no id (Junos has
    none; OS10's is a setting of the switch, so its renderer writes
    ``no switchport access vlan`` for a trunk with no native VLAN
    whatever its list holds, unless another record of the interface
    states its untagged VLAN -- a native VLAN, or an access VLAN).
    AOS-S is in no table: its renderer asks VLAN by VLAN which names
    no line takes out of VLAN 1.

    Asked for a port written as a trunk, of an interface that has no
    native VLAN in any record (:func:`native_vlan_stated`).

    Args:
        codec: A codec of :data:`TRUNK_THAT_STATES_NO_NATIVE`.
        allowed: The port's ``trunk_allowed_vlans``.
        native: Its ``trunk_native_vlan``.

    Raises:
        KeyError: *codec* is not in the table.
    """
    default = TRUNK_THAT_STATES_NO_NATIVE[codec]
    return native is None and isinstance(default, int) and default in allowed


def native_vlan_stated(interfaces: Iterable[CanonicalInterface]) -> frozenset[str]:
    """The names of *interfaces* that have a native VLAN in some record.

    A tree can hold several records of one interface (a parser that
    makes a record a stanza, a port map that gives several ports one
    name), and the native VLAN is on the record that states it and on
    no other.  The others have none, which says nothing of what the
    interface carries untagged: none of them is written the form for
    "no VLAN untagged" (:func:`wants_no_untagged_vlan`).
    """
    return frozenset(iface.name for iface in interfaces if iface.trunk_native_vlan is not None)


#: The modes :func:`every_native_vlan_tagged` reads a port by: access,
#: which is no trunk, and trunk, whose list and native VLAN it reads.
#: A port in another mode stands in the way: one that negotiates
#: (``dynamic auto``) can become a trunk, a Q-in-Q port
#: (``dot1q-tunnel``) is one no vendor page found says the line leaves
#: alone, and a mode the tree does not hold (``private-vlan``) is
#: written none and left in its target's own default mode.
_MODES_WRITTEN = frozenset({"access", "trunk"})


def every_native_vlan_tagged(
    codec: str, interfaces: Iterable[CanonicalInterface],
) -> bool:
    """Whether an output of *codec* whose ports are *interfaces* is
    to state that the native VLAN of EVERY trunk is sent tagged
    (``vlan dot1q tag native``, a line for the whole switch): the form
    for "this trunk carries no VLAN untagged" that Cisco documents for
    the Catalyst 9300 and the Nexus 9000 alike.  (Cisco's sentences,
    for it and for a Catalyst port's default mode, are on the vendor
    reference's VLAN page.)

    It is a statement about every trunk of the switch.  It is decided
    over the ports in trunk mode, the ports that hold trunk lines in
    no mode, and the ports in any other mode (one that negotiates,
    ``dynamic``, a Q-in-Q port, or one the renderer writes no line
    for); it is written where:

    * at least one trunk wants it (:func:`wants_no_untagged_vlan`);
    * no port in trunk mode carries a VLAN untagged
      (:func:`trunk_untagged_vlan`).  A trunk whose native VLAN its
      list leaves out carries none, and is no obstacle.  A LAG is a
      port like the others, and so is a member that repeats its
      LAG's lines; a member that states only its membership has no
      mode of its own, and is the LAG's;
    * no port is in another mode (:data:`_MODES_WRITTEN`), or holds
      trunk lines in no mode at all.  Such a port can become a trunk
      -- one in no mode is left in its target's default mode, on a
      Catalyst a port that can -- and its tree says nothing of what
      it would carry untagged then: a native VLAN is filled in only
      for a port that says it is a trunk.

    A port in access mode is not looked at.  Nor is a port in no mode
    with no trunk line (a member that states only its LAG among
    them): it is not counted.  On a Catalyst such a port is in
    dynamic auto by default, and should it become a trunk the line
    tags its native VLAN as well.

    Where this is ``False`` and a trunk wants the form, the renderer
    writes a review line on that port instead.

    Args:
        codec: The renderer's codec (:data:`TRUNK_THAT_STATES_NO_NATIVE`).
        interfaces: Every port the output writes.

    Raises:
        KeyError: *codec* is not in the table.
    """
    interfaces = list(interfaces)
    stated = native_vlan_stated(interfaces)
    wanted = False
    for iface in interfaces:
        mode = iface.switchport_mode
        if mode == "trunk":
            allowed, native = iface.trunk_allowed_vlans, iface.trunk_native_vlan
            if trunk_untagged_vlan(allowed, native) is not None:
                return False
            wanted = wanted or (iface.name not in stated and wants_no_untagged_vlan(codec, allowed, native))
        elif mode is None:
            if iface.trunk_allowed_vlans or iface.trunk_native_vlan is not None:
                return False
        elif mode not in _MODES_WRITTEN:
            return False
    return wanted


#: ``vlan dot1q tag native``, a line of its own at the left margin,
#: with ``exclude control`` after it or without: the native VLAN of
#: every trunk of the config is sent tagged.  (``exclude control``
#: is on a Cisco page for the Nexus 7000: "Excludes untagged control
#: traffic on the native VLAN in a trunk."  The line with it is read
#: as the line for every trunk, the native VLAN's data traffic
#: tagged: that is netcanon's reading, not a Cisco sentence.  What it
#: does to control traffic is not modelled.)
_TAGS_EVERY_NATIVE_RE = re.compile(
    r"^vlan[ \t]+dot1q[ \t]+tag[ \t]+native(?:[ \t]+exclude[ \t]+control)?[ \t]*\r?$",
    re.IGNORECASE | re.MULTILINE,
)
#: ``switchport trunk native vlan tag``, under an interface: the
#: native VLAN of that trunk is sent tagged.
_TAGS_ITS_NATIVE_RE = re.compile(
    r"^\s*switchport\s+trunk\s+native\s+vlan\s+tag\s*$", re.IGNORECASE,
)
#: ``no switchport trunk native vlan tag``, under an interface: that
#: trunk's native VLAN is NOT sent tagged, the line for every trunk
#: notwithstanding.
_UNTAGS_ITS_NATIVE_RE = re.compile(
    r"^\s*no\s+switchport\s+trunk\s+native\s+vlan\s+tag\s*$", re.IGNORECASE,
)


def tags_every_native_vlan(raw: str) -> bool:
    """Whether the text of a config in the ``switchport`` grammar
    holds ``vlan dot1q tag native`` as a line of its own (or
    ``vlan dot1q tag native exclude control``).

    The words are looked for, and which platform has the line is not
    decided here.  A parser that finds them gives no trunk of the
    config a native VLAN (:meth:`TrunksByName.native_is_tagged`): a
    VLAN put as the port's native VLAN is one the tree reads as
    untagged, and the text says it is sent tagged -- except on a
    port whose own text says it is not (:func:`untags_its_native_vlan`).
    """
    return _TAGS_EVERY_NATIVE_RE.search(raw) is not None


def tags_its_native_vlan(line: str) -> bool:
    """Whether *line*, a line under an interface, is ``switchport
    trunk native vlan tag`` (:func:`tags_every_native_vlan` says
    what is made of it)."""
    return _TAGS_ITS_NATIVE_RE.match(line) is not None


def untags_its_native_vlan(line: str) -> bool:
    """Whether *line*, a line under an interface, is ``no switchport
    trunk native vlan tag``: the port's native VLAN is not sent
    tagged, whatever the line for every trunk says.  (Cisco documents
    it for the Catalyst 9500 High Performance models, as the way one
    trunk leaves ``vlan dot1q tag native``.)"""
    return _UNTAGS_ITS_NATIVE_RE.match(line) is not None


def trunk_list_says(allowed: Sequence[int]) -> str:
    """What a trunk's allowed list says: :data:`TRUNK_NONE` for an
    empty list, :data:`TRUNK_ALL` for a list of every id, 1-4094
    (:func:`...canonical.transforms.is_every_vlan`), and
    :data:`TRUNK_SOME` for any other."""
    if not allowed:
        return TRUNK_NONE
    if is_every_vlan(allowed):
        return TRUNK_ALL
    return TRUNK_SOME


def switchport_trunk_allowed_value(
    codec: str, allowed: Sequence[int], *, coalesce: bool,
) -> str | None:
    """What follows ``switchport trunk allowed vlan`` for a TRUNK on
    *codec* (IOS-XE, EOS, NX-OS, OS10), or ``None`` for no line.

    No line for the list that is the platform's own for a trunk with
    no line (:data:`TRUNK_THAT_STATES_NO_LIST`): the device prints
    none, and a default trunk comes back as it went.  So every VLAN is
    no line on IOS-XE, EOS and NX-OS -- never the 4,094 ids, which is
    one line of some 19,000 characters, and never ``1-4094``, which
    names ids NX-OS keeps for itself -- and no VLAN is no line on
    OS10.

    ``none`` for no VLAN where the platform's trunk carries every
    VLAN by default.  The list otherwise: as ranges with *coalesce*,
    as the ids in their order without.  (OS10 has no word for every
    VLAN; that list is written there as the range, and its renderer
    says so beside it.  Its renderer hands over the list WITHOUT the
    native VLAN, :func:`trunk_list_written`: an OS10 allowed line
    names tagged VLANs.)

    Raises:
        KeyError: *codec* is not in the table.
    """
    says = trunk_list_says(allowed)
    if says == TRUNK_THAT_STATES_NO_LIST[codec]:
        return None
    if says == TRUNK_NONE:
        return "none"
    if coalesce:
        return _coalesce_vlan_ids(sorted(set(allowed)))
    return ",".join(str(vid) for vid in allowed)


def kept_trunk_lines(
    allowed: Sequence[int], native: int | None, *, indent: str, coalesce: bool,
    as_a_trunk: bool = False,
) -> list[str]:
    """The ``switchport trunk`` lines of a port that is NOT a trunk, as
    they stand, for EOS and NX-OS.

    IOS-XE, NX-OS and EOS keep such a line on an access port without
    acting on it, and it takes effect when the mode is changed to trunk
    (the IOS-XE renderer writes it back the same way).  Up to 0.8.2 the
    NX-OS and EOS parsers took a port with such a line for a trunk; now
    that it stays what its mode line says, its lines are written back
    so that the config comes back as it went.

    A native VLAN is written as it is.  A list of every id is ``all``;
    any other list is written as ranges with *coalesce*, as the ids in
    their order without.  An empty list is no line: on a port that is
    not a trunk the tree does not tell ``none`` from no list at all (a
    known limitation).  On a port that NEGOTIATES a trunk it does
    (:func:`its_list_is_a_trunks`), and with *as_a_trunk* the list is
    written as a trunk's is on EOS and NX-OS: every VLAN is no line,
    no VLAN is ``none``.

    Args:
        allowed: The port's ``trunk_allowed_vlans``.
        native: The port's ``trunk_native_vlan``.
        indent: What each line begins with.
        coalesce: Write a list as ranges.
        as_a_trunk: The list means what a trunk's means.

    Returns:
        The lines, native first; none for a port that keeps no trunk line.
    """
    lines = []
    if native is not None:
        lines.append(f"{indent}switchport trunk native vlan {native}")
    says = trunk_list_says(allowed)
    if as_a_trunk and says == TRUNK_NONE:
        lines.append(f"{indent}switchport trunk allowed vlan none")
    elif says == TRUNK_ALL and not as_a_trunk:
        lines.append(f"{indent}switchport trunk allowed vlan all")
    elif says == TRUNK_SOME:
        value = (
            _coalesce_vlan_ids(sorted(set(allowed))) if coalesce
            else ",".join(str(vid) for vid in allowed)
        )
        lines.append(f"{indent}switchport trunk allowed vlan {value}")
    return lines


def kept_access_line(access_vlan: int | None, *, indent: str) -> list[str]:
    """The ``switchport access vlan`` line of a TRUNK, as it stands, for
    EOS and NX-OS.

    The mirror of :func:`kept_trunk_lines`: IOS-XE, NX-OS and EOS keep
    an access line on a trunk without acting on it, and it takes
    effect when the mode is changed to access (the IOS-XE renderer
    writes it back the same way).  Up to 0.8.2 the EOS parser dropped
    such a line where it came before ``switchport mode trunk`` -- the
    order EOS prints -- and the NX-OS and EOS renderers wrote none.

    Args:
        access_vlan: The trunk's ``access_vlan``.
        indent: What the line begins with.

    Returns:
        The line; none for a trunk that keeps no access VLAN.
    """
    if access_vlan is None:
        return []
    return [f"{indent}switchport access vlan {access_vlan}"]


def vlan_carriers(intent: CanonicalIntent) -> dict[int, str]:
    """For every VLAN of *intent* that something carries, the LAG or the
    plain interface that carries it: the parent of the VLAN's interface
    on a target that hangs each VLAN on ONE port (an OPNsense ``<vlan>``'s
    ``<if>``, a FortiOS VLAN interface's ``set interface``).

    A VLAN rides on a port that carries it.  Before FortiOS asked, it
    chose one parent for every VLAN interface of an output (the first
    LAG for a VLAN, a scored port for an interface of a VLAN), and
    wrote the VLANs of a switch on a port that carries none of them --
    a routed port, or another trunk than the one the source lists the
    VLAN on.

    Read once for a tree: walking every interface for every LAG, and
    again for every member of it, for every VLAN is three kinds that
    grow together, and 400 VLANs, port-channels and member ports took
    twelve seconds to render.

    A trunk that NAMES the VLAN is looked for before a trunk of EVERY
    VLAN (:func:`...canonical.transforms.is_every_vlan`).  A trunk
    that states no allowed list is a trunk of every VLAN on four
    platforms, and such a trunk is in the list of every VLAN there
    is: found first, a vPC peer link is the parent of each VLAN its
    switch has, ahead of the port-channel that lists them.

    Returns:
        For the id of a VLAN of the tree, the name of the first of
        these that there is:

        1. the first LAG, in the order of ``intent.lags``, whose own
           interface or one of whose members names it on its trunk;
        2. the first interface, in the order of ``intent.interfaces``,
           that names it and is neither VLAN-named nor a member of a
           LAG;
        3. the first LAG a trunk of every VLAN belongs to;
        4. the first such interface that is a trunk of every VLAN.

        A VLAN nothing carries is not in it.
    """
    # Only the ids that will be asked about: a trunk that allows every
    # VLAN lists 4,094, and the tree declares a handful.
    wanted = {vlan.id for vlan in intent.vlans}
    carriers = trunks_in_order(intent)
    parent: dict[int, str] = {}
    # Two rounds over that one order: the trunks that name their
    # VLANs, then the trunks of every VLAN.  Within a round a LAG is
    # still found before a plain interface.
    for every in (False, True):
        for name, iface, is_every in carriers:
            if is_every is not every:
                continue
            for vid in wanted.intersection(iface.trunk_allowed_vlans):
                parent.setdefault(vid, name)
    return parent


def trunks_in_order(intent: CanonicalIntent) -> list[tuple[str, Any, bool]]:
    """Each interface of *intent* that allows a VLAN, once, with the name
    of what it is a VLAN's parent as (its LAG, for a LAG's own interface
    and its members) and whether its list is every VLAN: the LAGs first,
    in their order, then the plain interfaces in theirs."""
    named: dict[str, list[Any]] = {}
    for iface in intent.interfaces:
        named.setdefault(iface.name, []).append(iface)
    lag_members: set[str] = set()
    for lag in intent.lags:
        lag_members.update(lag.members)
    carriers: list[tuple[str, Any, bool]] = []
    for lag in intent.lags:
        for name in (lag.name, *lag.members):
            for iface in named.get(name, ()):
                if iface.trunk_allowed_vlans:
                    carriers.append(
                        (lag.name, iface, is_every_vlan(iface.trunk_allowed_vlans))
                    )
    for iface in intent.interfaces:
        if iface.name.lower().startswith("vlan") or iface.name in lag_members:
            continue
        if iface.trunk_allowed_vlans:
            carriers.append(
                (iface.name, iface, is_every_vlan(iface.trunk_allowed_vlans))
            )
    return carriers


def vlan_ids_by_name(vlans: Iterable[CanonicalVlan]) -> dict[str, int]:
    """Each VLAN's id by its name: the first record of a name, as a
    walk of the list finds it.

    A renderer asks, for each VLAN interface it writes, which VLAN
    bears the interface's name.  Asked of the list each time, that
    cost the VLAN interfaces times the VLANs: a Catalyst's four
    thousand named VLANs and their VLAN interfaces took seconds to
    render onto FortiOS and onto RouterOS.  Made once a render, and
    asked by key.
    """
    ids: dict[str, int] = {}
    for vlan in vlans:
        ids.setdefault(vlan.name, vlan.id)
    return ids


class MtuCounts(NamedTuple):
    """What an interface's ``mtu`` counts on a platform beyond the
    payload: *header* bytes on an untagged Ethernet interface, and
    *per_tag* bytes more for each 802.1Q tag the interface carries."""

    header: int
    per_tag: int = 0


#: What a platform's interface ``mtu`` counts beyond the PAYLOAD, by
#: codec.  The ONE place this is written.  ``CanonicalInterface.mtu``
#: counts the payload: the largest IP packet the interface carries,
#: with no Ethernet header, tag or FCS -- the number IOS-XE, NX-OS,
#: EOS and AOS-CX print for the same link.  A parser takes a stated
#: ``mtu`` to the payload (:func:`mtu_read`) and a renderer writes the
#: payload as its platform counts it (:func:`mtu_written`), for an
#: Ethernet interface: a loopback or a tunnel has no Ethernet header,
#: and what its number counts is the codec's to say.
#:
#: * Junos: the media MTU counts the Ethernet header, 14 bytes, and
#:   not the FCS; Juniper's "Encapsulation Overhead by Interface
#:   Encapsulation Type" table gives "Ethernet version 2 | 14" and
#:   "802.1Q/Ethernet version 2 | 18", and the media MTU has to hold
#:   the protocol MTU and that overhead.  A device whose units carry
#:   a VLAN tag is an 802.1Q device (a unit's ``vlan-id`` needs
#:   ``vlan-tagging`` on it).
#: * IOS XR: "the mtu command that configures the L2 MTU includes 14
#:   bytes for an Ethernet interface", and on a sub-interface "add 4
#:   bytes for each VLAN tag configured on the sub-interface" (Cisco,
#:   the IOS XR MTU article).
#: * OS10: the link MTU is a frame size, header and FCS included:
#:   Dell's example puts "tagged members with Link MTU of 1522 and IP
#:   MTU of 1500".  An untagged member is given 1518 in the same
#:   example, and the tagged figure is the one used for both, so that
#:   no tagged packet the payload allows is cut.  (The same page says
#:   the IP MTU must be at least 32 bytes below the link MTU, which
#:   its example does not keep.)
#: * IOS-XE: "the interface mtu command configures the L2 payload
#:   size, but does not include the L2 header".  NX-OS: the MTU
#:   matches the IP MTU, "excluding the 14-18 Ethernet header size"
#:   (Cisco's APIC guide, which names NX-OS).  EOS: ``mtu``
#:   "configures the IPv4 and IPv6 Maximum Transmission Unit".
#:   AOS-CX: "the maximum Ethernet payload, which represents the same
#:   bytes as the Layer 3 MTU" (HPE's VSG).  IOS-XE over NETCONF:
#:   OpenConfig's ``config/mtu``, as IOS-XE's own ``mtu`` -- inferred:
#:   Cisco's OpenConfig reference shows NX-OS writing the leaf's 9216
#:   as ``mtu 9216`` and a default Ethernet port as 1500, and no
#:   Cisco page says the same of IOS-XE.  RouterOS: "Layer3
#:   Maximum transmission unit" (``l2mtu`` is another setting, not
#:   read).
#: * FortiOS, VyOS and OPNsense: the payload, inferred -- each vendor
#:   computes a TCP MSS as the MTU less 40, which fits no other count;
#:   no sentence says it, and VyOS's own pages disagree.
#:
#: The vendors' sentences, with their sources, are in
#: ``docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md``.  A public codec is here, or it is
#: named with its reason among the codecs that read no interface MTU in
#: ``tests/unit/migration/test_an_mtu_counts_the_payload.py`` (AOS-S,
#: whose frame size and IP MTU are global settings); the test fails
#: for one that is in neither.
MTU_BEYOND_THE_PAYLOAD: dict[str, MtuCounts] = {
    "arista_eos": MtuCounts(0),
    "aruba_aoscx": MtuCounts(0),
    "cisco_iosxe": MtuCounts(0),
    "cisco_iosxe_cli": MtuCounts(0),
    "cisco_iosxr": MtuCounts(14, per_tag=4),
    "cisco_nxos": MtuCounts(0),
    "dell_os10": MtuCounts(22),
    "fortigate_cli": MtuCounts(0),
    "juniper_junos": MtuCounts(14, per_tag=4),
    "mikrotik_routeros": MtuCounts(0),
    "opnsense": MtuCounts(0),
    "vyos": MtuCounts(0),
}


def mtu_read(codec: str, stated: int, *, tags: int = 0) -> int:
    """The payload of an Ethernet interface whose config states
    ``mtu`` *stated* on *codec*, carrying *tags* 802.1Q tags.

    Args:
        codec: The registry name of the codec whose config it is.
        stated: The number the config states.
        tags: How many 802.1Q tags the interface carries.

    Returns:
        The largest IP packet the interface carries
        (:data:`MTU_BEYOND_THE_PAYLOAD`).
    """
    counts = MTU_BEYOND_THE_PAYLOAD[codec]
    return stated - counts.header - counts.per_tag * tags


def mtu_written(codec: str, payload: int, *, tags: int = 0) -> int:
    """The ``mtu`` an Ethernet interface carrying *tags* 802.1Q tags
    is written with on *codec*, for a payload of *payload* bytes: the
    inverse of :func:`mtu_read`.

    Args:
        codec: The registry name of the codec whose config is written.
        payload: ``CanonicalInterface.mtu``, the largest IP packet.
        tags: How many 802.1Q tags the interface carries.

    Returns:
        The number the target's ``mtu`` line states.
    """
    counts = MTU_BEYOND_THE_PAYLOAD[codec]
    return payload + counts.header + counts.per_tag * tags


#: The largest MTU a target's statements take, by codec, with the
#: platform's name, where the vendor gives one number for every switch
#: that runs the system and it is below what other platforms' configs
#: state (9216 is the usual one of NX-OS and OS10):
#:
#: * AOS-CX: 9198, for ``mtu`` and for ``ip mtu`` (HPE's command
#:   reference: 46 to 9198 and 68 to 9198).
#: * EOS: 9214 ("Values range from 68 to 9214", Arista's user manual).
#:
#: IOS-XE, IOS XR and Junos have a largest that differs from one
#: platform or card to the next, so their codecs write the number as it
#: is.  The vendors' sentences are in
#: ``docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md``.
LARGEST_MTU: dict[str, tuple[int, str]] = {
    "arista_eos": (9214, "EOS"),
    "aruba_aoscx": (9198, "AOS-CX"),
}


def mtu_that_fits(codec: str, mtu: int) -> int:
    """*mtu*, or the largest *codec*'s platform takes where it is
    larger (:data:`LARGEST_MTU`).  A renderer that writes less than the
    tree has says so in a line (:func:`smaller_mtu_review`)."""
    return min(mtu, LARGEST_MTU[codec][0])


def smaller_mtu_review(codec: str, mtu: int, *, kind: str) -> str:
    """The words of the review line of an interface whose MTU, *mtu*, is
    more than *codec*'s platform takes; ``""`` where it takes it.

    The largest the target takes is written, and not no line: with none
    the interface has its default of 1500, and drops every jumbo packet
    rather than those of the last few bytes.

    Args:
        codec: The registry name of the codec whose config is written.
        mtu: The MTU the tree has for the interface.
        kind: What the target's names read the interface as.  A
            ``loopback`` gets no line: it is on no link, so its size
            drops no packet.

    Returns:
        The words after ``review:``, or ``""``.
    """
    largest, platform = LARGEST_MTU[codec]
    if mtu <= largest or kind == "loopback":
        return ""
    return (
        f"the source's MTU is {mtu} bytes and {platform} takes {largest} at "
        f"most by its manual, which is written: a larger packet does not get "
        f"through whole -- set one size on every device of the link"
    )


#: The IP MTU of an interface whose config states none, on a platform
#: where the IP MTU is a setting of its own with a fixed default --
#: where raising ``mtu`` does not raise it.  ``CanonicalInterface.ip_mtu``
#: is ``None`` where the IP MTU is the payload, so a parser of such a
#: platform fills the default where the payload is larger
#: (:func:`ip_mtu_read`), and its renderer writes the payload as the
#: IP MTU where the tree says the IP MTU is the payload
#: (:func:`ip_mtu_written`).
#:
#: * AOS-CX: ``ip mtu`` "Sets the IP MTU (maximum transmission unit) for
#:   an interface. This defines the largest IP packet that can be sent
#:   or received by the interface" ... "Default: 1500" (HPE, the AOS-CX
#:   command reference); the page for ``mtu`` gives its own default of
#:   1500 and says nothing of the IP MTU following it.
#:
#: Elsewhere an unstated IP MTU is taken to be the payload: IOS XR says
#: so ("When Ethernet MTU and no IP MTU is configured, IP MTU value in
#: the hardware is Ethernet MTU-14B"), and for IOS-XE and Junos it is
#: not established.  The sentences are in
#: ``docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md``.
IP_MTU_THAT_IS_NOT_STATED: dict[str, int] = {
    "aruba_aoscx": 1500,
}


def client_beside_an_address(form: str) -> str:
    """The words of the review line of an interface that has a static
    IPv4 address and is a DHCP client as well.

    RouterOS keeps the two apart, and an interface can have both.  A
    target that is written one of them is written the static address:
    the client is left out, and this line in its place holds the job.

    Args:
        form: The target's own line for a DHCP client.
    """
    return (
        "the source takes an address for this interface from a DHCP server "
        f"as well as the static one written here; `{form}` is not written "
        "beside it -- choose one"
    )


def ipv6_client_beside_an_address(client: str, form: str) -> str:
    """The same for IPv6, where a DHCP server is one way among several.

    Args:
        client: The interface's ``dhcp_client_v6``.
        form: The target's own line for such a client.
    """
    if client == "dhcp6":
        return client_beside_an_address(form)
    how = {
        "slaac": "from a router's advertisements",
        "track6": "from the prefix another interface is given",
    }.get(client, f"from the network ({client})")
    return (
        f"the source takes an IPv6 address for this interface {how} as well "
        f"as the static one written here; `{form}` is not written beside it "
        f"-- choose one"
    )


def static_ipv6_by_name(
    interfaces: Iterable[CanonicalInterface],
) -> dict[str, list[CanonicalIPv6Address]]:
    """The IPv6 addresses each interface that has one states, by its name
    in lower case, each once.  A config can hold one interface's stanza
    more than once, and a parser then makes a record of each: an address
    in one of them is beside the client in another."""
    found: dict[str, dict[tuple[str, int, str], CanonicalIPv6Address]] = {}
    for iface in ticked(interfaces):
        for addr in iface.ipv6_addresses:
            found.setdefault(iface.name.lower(), {}).setdefault(
                (addr.ip, addr.prefix_length, addr.scope), addr,
            )
    return {name: list(addrs.values()) for name, addrs in found.items()}


def ipv6_client_by_name(interfaces: Iterable[CanonicalInterface]) -> dict[str, str]:
    """The IPv6 client of each interface that is one, by its name in lower
    case: the client can stand in one stanza of an interface and its
    address in another (:func:`static_ipv6_by_name`)."""
    found: dict[str, str] = {}
    for iface in ticked(interfaces):
        if iface.dhcp_client_v6:
            found.setdefault(iface.name.lower(), iface.dhcp_client_v6)
    return found


class UpOrDown:
    """Whether each interface of ONE config is up or shut, by its name.

    A device applies the lines of an interface to one interface, in the
    order it meets them, whichever stanza they are in: the ``shutdown`` or
    ``no shutdown`` stated last is the interface's, and a stanza that says
    neither changes nothing.  Up to 0.9.0 the parsers made a record a
    stanza, and the second had the platform's default: a port shut in
    one stanza and described in another was up in the output of any
    renderer that writes the state of each record, its ``no shutdown``
    after the ``shutdown``, in a job that said ``completed``.

    The parser says each line it reads (:meth:`line`) and hands over the
    records when the config has been read (:meth:`settle`).
    """

    def __init__(self) -> None:
        self._last: dict[str, bool] = {}

    def line(self, name: str, up: bool) -> None:
        """Interface *name* states that it is up, or that it is shut."""
        self._last[name.lower()] = up

    def settle(self, interfaces: Iterable[CanonicalInterface]) -> None:
        """Give each record the state its interface states last.  One
        that states none keeps what its parser gave it."""
        for iface in interfaces:
            iface.enabled = self._last.get(iface.name.lower(), iface.enabled)


def _first_routed_records(
    records: Iterable[CanonicalInterface], *, switches: bool = True,
) -> dict[str, int]:
    """The place of the first record of each name, in lower case, that is
    in no switchport mode: a switched port takes no address and no VRF.
    Where another is in one, it is the first after the last of those,
    since a port that is made a switched one keeps nothing of either; a
    name that has none after them has its first, and one whose every
    record is in a mode is not there.  Where the target does not switch
    (*switches* is false), it is the first record of the name."""
    found: dict[str, int] = {}
    switched_since: set[str] = set()
    for place, iface in enumerate(records):
        name = iface.name.lower()
        if switches and iface.switchport_mode is not None:
            switched_since.add(name)
        elif name not in found or name in switched_since:
            found[name] = place
            switched_since.discard(name)
    return found


def client_on_its_first_record(
    interfaces: Iterable[CanonicalInterface],
) -> list[CanonicalInterface]:
    """*interfaces* with the IPv6 client of each name on the first of its
    records that is not a switched port's, and on no other.  A config can
    hold one interface's stanza more than once
    (:func:`static_ipv6_by_name`), and a target that wants the client's
    lines ahead of every address writes them in the first stanza that can
    hold one.  An interface that is switched in every stanza has them in
    the first."""
    records = list(interfaces)
    clients, places = ipv6_client_by_name(records), _first_routed_records(records)
    for place, iface in enumerate(records):
        name = iface.name.lower()
        client = clients.get(name, "") if places.setdefault(name, place) == place else ""
        if iface.dhcp_client_v6 != client:
            records[place] = iface.model_copy(update={"dhcp_client_v6": client})
    return records


def vrfs_by_name(interfaces: Iterable[CanonicalInterface]) -> dict[str, list[str]]:
    """The VRFs the records of each interface state, by its name in lower
    case, each once; an interface in none is not there."""
    found: dict[str, dict[str, None]] = {}
    for iface in ticked(interfaces):
        if iface.vrf:
            found.setdefault(iface.name.lower(), {})[iface.vrf] = None
    return {name: list(vrfs) for name, vrfs in found.items()}


def vrf_on_its_first_record(
    interfaces: Iterable[CanonicalInterface], *, switches: bool = True,
) -> list[CanonicalInterface]:
    """*interfaces* with the VRF of each name on the first of its records
    that is not a switched port's, and on no other, for a target that
    clears the addresses of an interface whose VRF is set after them.  An
    interface that is switched in every record is as it was, and one whose
    records state two VRFs (:func:`vrfs_by_name`) has none here: the
    target says so.  A target that has no switched ports passes *switches*
    as false: the source's mode is in no line of its output, so each of
    its stanzas can hold the VRF.

    Where a name has more than one record, the one with the VRF is noted
    as routed, as ``no switchport`` is by a parser: a port takes no VRF
    before that.
    """
    records = list(interfaces)
    vrfs, places = vrfs_by_name(records), _first_routed_records(records, switches=switches)
    count = Counter(iface.name.lower() for iface in records)
    for place, iface in enumerate(records):
        name = iface.name.lower()
        stated = vrfs.get(name, ())
        if not stated or count[name] == 1 or (name not in places and len(stated) == 1):
            continue
        vrf = stated[0] if len(stated) == 1 and places[name] == place else ""
        records[place] = iface.model_copy(update={"vrf": vrf})
        if vrf:
            records[place]._no_switchport = True
    return records


def two_vrfs_by_name(interfaces: Iterable[CanonicalInterface]) -> dict[str, list[str]]:
    """The interfaces of :func:`vrfs_by_name` whose records state more
    than one VRF."""
    return {name: vrfs for name, vrfs in vrfs_by_name(interfaces).items() if len(vrfs) > 1}


def two_vrfs_lines(
    name: str, vrfs: Sequence[str], line: str, before: str, *, clears: bool = False,
) -> list[str]:
    """The review line of an interface whose stanzas state more than one
    VRF: which of them holds is not asked, and none is written.

    Args:
        name: The interface.
        vrfs: Its VRFs, or nothing: then there is no line.
        line: The target's line for a VRF, without its name.
        before: What the line begins with: its indentation.
        clears: Whether the vendor says that the line clears the
            addresses the interface has.
    """
    if not vrfs:
        return []
    return [f"{before}! review: " + review(
        f"the source states more than one VRF for this interface ({a_few_named(vrfs)}); "
        f"no `{line}` is written, so it is in the default VRF here -- choose one, and "
        f"enter it ahead of the addresses{', which it clears' if clears else ''}",
        f"interface {name}",
    )]


def has_a_global_ipv6(addresses: Iterable[CanonicalIPv6Address]) -> bool:
    """Whether one of *addresses* is more than link-local."""
    return any(addr.scope != "link-local" for addr in addresses)


def carries_ipv4(iface: CanonicalInterface) -> bool:
    """Whether *iface* has an IPv4 address, stated or from DHCP: an
    interface whose IP MTU is about something."""
    return bool(iface.ipv4_addresses) or iface.dhcp_client


def ip_mtu_read(
    codec: str, stated: int | None, payload: int | None, *, ipv4: bool,
) -> int | None:
    """``CanonicalInterface.ip_mtu`` of an interface whose config on
    *codec* states IP MTU *stated* (``None`` where no line states one)
    and whose payload the parser read as *payload*.

    Args:
        codec: The registry name of the codec whose config it is.
        stated: The IP MTU the config states, or ``None``.
        payload: ``CanonicalInterface.mtu`` as the parser read it.
        ipv4: Whether the interface carries IPv4
            (:func:`carries_ipv4`).

    Returns:
        ``None`` where the IP MTU is the payload; else the IP MTU,
        the platform's default included where the config states
        none and the payload is larger
        (:data:`IP_MTU_THAT_IS_NOT_STATED`).
    """
    if stated is not None:
        return None if stated == payload else stated
    default = IP_MTU_THAT_IS_NOT_STATED.get(codec)
    if default is None or not ipv4 or payload is None or payload <= default:
        return None
    return default


def ip_mtu_written(
    codec: str, iface: CanonicalInterface, *, stands_for_the_payload: bool = False,
) -> int | None:
    """The IP MTU *codec*'s renderer writes for *iface*, or ``None``
    for no line: the inverse of :func:`ip_mtu_read`.  On a platform
    whose unstated IP MTU is a fixed default, an interface that
    carries IPv4 is given the payload where the tree says the IP MTU
    is the payload, and no line where it is the default.

    Args:
        codec: The registry name of the codec whose config is written.
        iface: The interface.
        stands_for_the_payload: Whether the IP MTU is the one MTU the
            target takes on such an interface (an AOS-CX VLAN
            interface).  The payload is then written as the IP MTU of
            an interface with no IPv4 address too, as it is in no other
            line.

    Returns:
        The number the target's IP-MTU line states, or ``None``.
    """
    default = IP_MTU_THAT_IS_NOT_STATED.get(codec)
    if default is None:
        return iface.ip_mtu
    wanted = iface.ip_mtu
    if wanted is None and (stands_for_the_payload or carries_ipv4(iface)):
        wanted = iface.mtu
    return None if wanted is None or wanted == default else wanted


def ipv6_mtu_read(stated: int | None, payload: int | None) -> int | None:
    """``CanonicalInterface.ipv6_mtu`` of an interface whose config
    states IPv6 MTU *stated* (``None`` where no line states one) and
    whose payload the parser read as *payload*.

    An IPv6 MTU the config does not state is taken to be the payload
    on every platform that states one: IOS XR says so ("the interface
    derives the MTU from the Layer 2 MTU"), and for IOS-XE and Junos
    it is not established.  The sentences are in
    ``docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md``.

    Args:
        stated: The IPv6 MTU the config states, or ``None``.
        payload: ``CanonicalInterface.mtu`` as the parser read it.

    Returns:
        ``None`` where the IPv6 MTU is the payload; else the IPv6 MTU.
    """
    return None if stated is None or stated == payload else stated


def one_mtu_written(iface: CanonicalInterface) -> int | None:
    """The ``mtu`` of *iface* on a platform with one MTU for the
    payload and the IP packet of either family (NX-OS, EOS, RouterOS,
    FortiOS, VyOS, OPNsense): the payload, or the IP MTU where the
    tree states no payload, or the IPv6 MTU where it states neither.
    Where the IP MTU or the IPv6 MTU is another number than the one
    written, it has no line; the capability matrix says so
    (``/interfaces/interface/config/ip-mtu-beside-mtu``,
    ``/interfaces/interface/config/ipv6-mtu-beside-mtu``)."""
    if iface.mtu is not None:
        return iface.mtu
    return iface.ipv6_mtu if iface.ip_mtu is None else iface.ip_mtu


def same_vendor_version(
    tree: CanonicalIntent, *, vendor_id: str, default: str
) -> str:
    """The version token to stamp on render: the device's OWN ``source_version``
    when the tree was parsed by THIS codec (``source_vendor == vendor_id``) and
    carries a version, else the synthetic *default*.

    Compare against the codec's ``capabilities.vendor_id`` — NOT its registry
    key.  Some codecs stamp a different vendor_id than their registry name
    (``cisco_iosxe_cli`` → ``cisco_iosxe``, ``fortigate_cli`` → ``fortigate``),
    so a registry-key literal would silently never fire for those.  Keeps a
    same-vendor re-render (sanitize / X→X) echoing the device's real release
    instead of relabelling it with a constant.  ``source_version`` is
    metadata-excluded from every comparator, so this is round-trip-invisible.
    """
    if tree.source_vendor == vendor_id and tree.source_version:
        return tree.source_version
    return default


def _normalise_mac_to_colon_hex(mac: str) -> str:
    """Normalise a vendor MAC representation to canonical colon-hex.

    Accepts the common operator-paste forms — dotted-triplet
    (``0001.c73a.0000``, Cisco / NX-OS native), colon-hex
    (``00:01:c7:3a:00:00``, canonical / Unix), or dash-hex
    (``00-01-C7-3A-00-00``, Windows / IEEE) — and returns the lower-case
    ``aa:bb:cc:dd:ee:ff`` form.  Returns the empty string for input it
    cannot classify (12 hex digits expected) so the caller skips the
    field rather than poisoning it with malformed data.
    """
    if not mac:
        return ""
    hex_only = re.sub(r"[^0-9a-f]", "", mac.strip().lower())
    if len(hex_only) != 12:
        return ""
    return ":".join(hex_only[i:i + 2] for i in range(0, 12, 2))


def _is_link_local_v6(addr: str) -> bool:
    """Return True iff *addr* is in the IPv6 link-local prefix fe80::/10.

    The prefix (RFC 4291 §2.4) is vendor-neutral: the first byte is 0xfe
    and the second nibble is 8/9/a/b (binary ``1111111010`` — ten leading
    ones).  This lets a codec recover link-local scope on a raw
    ``fe80::`` line even when the operator omits the vendor
    ``link-local`` keyword.  Only the leading characters are inspected,
    so malformed / over-``::`` inputs return False rather than raising —
    downstream canonical-build validation rejects a truly bad address.
    """
    if not addr:
        return False
    lo = addr.lower()
    return len(lo) >= 3 and lo[:2] == "fe" and lo[2] in ("8", "9", "a", "b")


def _mask_to_prefix(mask_str: str, *, vendor: str) -> int:
    """Convert a dotted-decimal IPv4 subnet mask to a CIDR prefix length.

    Raises :class:`ParseError` (prefixed with *vendor*) for an address
    that is not a valid dotted quad or whose set bits are not
    left-contiguous (e.g. ``255.0.255.0``).  The mask is zero-padded to
    the full 32 bits before the contiguity check so a mask whose leading
    octet is zero (e.g. the non-contiguous ``0.255.0.0``) is correctly
    rejected rather than silently mis-counted.
    """
    try:
        addr = ipaddress.IPv4Address(mask_str)
    except ipaddress.AddressValueError as e:
        raise ParseError(
            f"{vendor}: invalid subnet mask {mask_str!r}",
            snippet=mask_str,
        ) from e
    bits = bin(int(addr))[2:].zfill(32)
    if "01" in bits:
        raise ParseError(
            f"{vendor}: non-contiguous subnet mask {mask_str!r}",
            snippet=mask_str,
        )
    return bits.count("1")


def _prefix_to_mask(prefix: int, *, vendor: str) -> str:
    """Convert a CIDR prefix length to a dotted-decimal IPv4 subnet mask.

    Inverse of :func:`_mask_to_prefix`.  Used by render() for the Cisco
    ``ip address X Y`` / ``ipv4 address X Y`` forms that require a dotted
    mask (every other shipped codec uses CIDR natively, so the canonical
    tree holds prefix lengths and we expand on render).  Raises
    :class:`RenderError` (prefixed with *vendor*) when *prefix* is
    outside 0..32.
    """
    if not (0 <= prefix <= 32):
        raise RenderError(
            f"{vendor}: prefix length {prefix} out of range",
            yang_path="/interfaces/interface/ipv4/address/prefix-length",
        )
    mask_int = (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF if prefix else 0
    return str(ipaddress.IPv4Address(mask_int))


def _parse_vlan_list(text: str) -> list[int]:
    """Parse a VLAN id-list like ``1,10,2000`` or ``10-20`` into a flat
    list of ints.  Ranges are expanded inclusively.

    Shared by the codecs whose id-lists use the Cisco-style comma/hyphen
    grammar (``cisco_nxos``, ``cisco_iosxe_cli``, ``aruba_aoscx`` each
    previously carried a byte-identical private copy).  The valid VLAN
    space is clamped BEFORE the range is materialised so an out-of-bounds
    span (e.g. ``1-9999999999``) cannot OOM the process; the valid
    sub-range is preserved (lossless vs the downstream 1..4094 filter).
    Non-numeric tokens are skipped, and so is a token ``int`` cannot
    read (a superscript digit, more digits than it converts): a pasted
    config is not to end a job with an unexpected error.  The inverse
    is :func:`_coalesce_vlan_ids`.
    """
    result: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-", 1)
            try:
                lo_i, hi_i = int(lo.strip()), int(hi.strip())
            except ValueError:
                continue
            lo_i, hi_i = max(1, lo_i), min(4094, hi_i)
            if lo_i <= hi_i:
                # Counted before it is made: a range is a few bytes.
                charge("vlan_ids", hi_i - lo_i + 1, part)
                result.extend(VLAN_IDS[lo_i:hi_i + 1])
        elif part.isdecimal():
            # ``isdecimal``, not ``isdigit``: a superscript two is a
            # digit that ``int`` refuses.  So is a run of more digits
            # than ``int`` converts, which ``isdecimal`` lets through.
            try:
                result.append(int(part))
            except ValueError:
                continue
    return result


def sole_vlan_id(text: str) -> int | None:
    """The id an id-list names when it names exactly ONE (``10``,
    ``10-10``), and ``None`` when it names none or several.

    What ``_parse_vlan_list(text)`` gives as a list of one, found
    without making the list and without counting it.  For a pass
    that only has to know whether a ``vlan <list>`` line opens a
    stanza of one VLAN, on a line that another pass expands: a line
    expanded twice is counted twice, and the number a refusal prints
    is then twice what the config names.
    """
    found: int | None = None
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-", 1)
            try:
                lo_i, hi_i = int(lo.strip()), int(hi.strip())
            except ValueError:
                continue
            lo_i, hi_i = max(1, lo_i), min(4094, hi_i)
            if lo_i > hi_i:
                continue
            if lo_i != hi_i or found is not None:
                return None
            found = lo_i
        elif part.isdecimal():
            try:
                vid = int(part)
            except ValueError:
                continue
            if found is not None:
                return None
            found = vid
    return found


#: Leading keywords in the Cisco / Arista / NX-OS ``switchport trunk
#: allowed vlan`` grammar that make the line RELATIVE to the running list
#: rather than a fresh assignment.  ``show running-config`` emits a long
#: allowed-list as an initial set line followed by ``... add`` continuation
#: lines, so a parser that overwrites per line (instead of applying the
#: keyword) silently keeps only the last line.
_TRUNK_ALLOWED_KEYWORDS = frozenset(
    {"add", "remove", "except", "none", "all"}
)


def merge_trunk_allowed(
    existing: list[int] | None,
    remainder: str,
    *,
    parse_ids: Callable[[str], list[int]] = _parse_vlan_list,
    unstated: Sequence[int] = (),
) -> list[int]:
    """Apply one ``switchport trunk allowed vlan`` *remainder* to *existing*.

    The Cisco / Arista / NX-OS grammar renders a long allowed-list across
    multiple lines using relative keywords::

        switchport trunk allowed vlan 10,20      # set      -> [10, 20]
        switchport trunk allowed vlan add 30,40  # union    -> [10, 20, 30, 40]
        switchport trunk allowed vlan remove 20  # subtract -> [10, 30, 40]

    A bare list (no keyword) SETS the membership; ``none`` clears it;
    ``all`` is the full 1-4094 space; ``except L`` is everything but *L*.
    The keyword must be stripped before the id list is parsed — otherwise
    it glues onto the first token (``"add 30"``), which is non-numeric and
    is silently dropped, so ``allowed vlan add 30,40`` collapsed to
    ``[40]`` and (because each line overwrote the previous) any earlier set
    line vanished entirely (blind-audit ``65f9c01`` T0-1).

    *parse_ids* parses a comma/hyphen id-list into ``list[int]``; it
    defaults to the shared :func:`_parse_vlan_list` but a codec injects its
    own near-twin (``arista_eos._expand_vlan_list``) so this keyword logic
    can be shared without converging the codec's deliberately-divergent
    id-list parser.  Because the bare-list path delegates straight to
    *parse_ids*, the common single-line form round-trips exactly as before;
    only the keyword forms — which no prior code handled — change
    behaviour.  ``add``/``remove`` preserve *existing* order and append /
    drop in place.

    *existing* is ``None`` while the interface has stated no allowed
    line yet (:class:`TrunksByName` keeps what it has stated, across
    its stanzas).  ``add`` and ``remove`` then start from *unstated*, the
    platform's list for a trunk that states none
    (:func:`unstated_trunk_list`), because that is the list the device
    edits: on a platform whose trunk carries every VLAN, ``remove 10``
    on a port with no earlier line is every VLAN but 10 (it was read
    as no VLAN), and ``add 30`` is still every VLAN (it was read as
    VLAN 30 alone).

    Args:
        existing: The list the interface has stated so far, or
            ``None`` if it has stated none.
        remainder: What follows ``switchport trunk allowed vlan``.
        parse_ids: Reads a comma/hyphen id list.
        unstated: The list ``add`` and ``remove`` start from when
            *existing* is ``None``.  Empty by default, which is the
            list of a platform whose trunk carries no VLAN until one
            is named.

    Returns:
        The interface's list after this line.  Always a list: a line
        was stated.

    Raises:
        LimitExceeded: The ids this line makes -- a range, ``all``,
            ``except``, or the copy of *unstated* that a first
            ``add`` or ``remove`` starts from -- pass the limit on
            VLAN ids.  Counted before they are made.
    """
    tokens = remainder.split(None, 1)
    keyword = tokens[0].lower() if tokens else ""
    if keyword not in _TRUNK_ALLOWED_KEYWORDS:
        # Bare ``<id-list>`` — preserve the exact prior parse behaviour.
        return parse_ids(remainder)
    if keyword == "none":
        return []
    if keyword == "all":
        charge("vlan_ids", 4094, "all")
        return vlan_id_run(1, 4094)
    rest = tokens[1] if len(tokens) > 1 else ""
    ids = parse_ids(rest)
    if keyword == "except":
        blocked = set(ids)
        charge(
            "vlan_ids", 4094 - len(blocked.intersection(VLAN_IDS[1:])), remainder,
        )
        return [vid for vid in VLAN_IDS[1:] if vid not in blocked]
    if existing is None:
        if unstated:
            # The platform's own list, which no character of this
            # line stands for: counted before it is copied.
            charge(
                "vlan_ids", len(unstated),
                f"{keyword} on a trunk with no earlier list, which starts "
                "from every VLAN",
            )
        base = list(unstated)
    else:
        base = list(existing)
    if keyword == "add":
        # (#11) ``vid not in base`` is an O(len(base)) list scan per id;
        # a config with K× ``allowed vlan add 1-4094`` lines drove the
        # accumulating 4094-element list to ~8.4M comparisons per line
        # (K=200 → ~7 s parse; near-cap bodies → hours, on the default
        # local bind).  A set membership check is O(1) and behaviour-
        # identical (order preserved; the comprehension doesn't observe
        # its own additions either way, so duplicate ids resolve the same).
        seen = set(base)
        return base + [vid for vid in ids if vid not in seen]
    # keyword == "remove"
    drop = set(ids)
    return [vid for vid in base if vid not in drop]


class TrunksByName:
    """What the interfaces of ONE config state about their trunks, kept
    by the interface's NAME as the config writes it.

    A config can hold the stanza of one interface more than once -- a
    pasted change, a template that sets the mode in one place and the
    list in another -- and the device applies every line under the
    name, in the order it meets them, to ONE interface.  Whether an
    interface states an allowed list, and whether it says it is a
    trunk, are facts about the interface and not about a stanza.  The
    parsers that use this keep one record a name; up to 0.9.0 four of
    them made a record a stanza, and it holds for such a one too.
    Resolved a stanza, a trunk of VLAN 10 whose stanza was met again
    with only its mode line came out with a second record of the
    platform's list -- every VLAN, or from OS10 none -- and ``allowed
    vlan add 30`` in a second stanza was added to that list and not
    to the interface's own.

    The parser says what it meets (:meth:`allowed_line` or
    :meth:`allowed_is`, :meth:`mode_line` or :meth:`says_trunk`), says
    when it has made a record (:meth:`made`), and asks for the lists
    when the config has been read (:meth:`settle`).  Each of those
    takes a KEY that says which interface is meant.  For a parser
    that reads stanzas the key is :meth:`key` of the stanza's header
    line, and not the name it gives the record: the IOS-XE and NX-OS
    parsers read ``interface port-channel 1`` and ``interface
    port-channel 2`` as one name, ``port-channel``, before
    :func:`spaced_port_name`, and those are two interfaces.  (A
    parser that keeps one record a name has nothing better than that
    name.)  Each record is then given its interface's list:

    * An interface that states an allowed line has what its lines
      come to, each applied in the order it is met, whichever stanza
      it is in, and every record of it that is a TRUNK has that list
      as the interface is left with it: the list the device carries.
      Up to 0.8.2 a record had the list as it stood when the record
      was made, so a trunk whose two stanzas each stated a list
      outright was two records of two lists, and a target whose lines
      add up (Junos ``vlan members``, AOS-S ``tagged``) carried both
      where the switch carries the second.  A record that is no trunk
      keeps the list its own stanza states (below).
    * A trunk whose interface states none, in any stanza, has the
      platform's list (:data:`TRUNK_THAT_STATES_NO_LIST`) -- where
      the interface SAYS it is a trunk -- unless it is a member of a
      LAG (:meth:`member_line`) that states its mode, and the
      platform's list is every VLAN: then it has the list its LAG
      carries, which is every VLAN only where the LAG states no list,
      and none where the LAG states another mode.  A member carries
      what its bundle carries.  A LAG that states no mode is left to
      the old reading: what a port-channel with no mode line carries
      is not read.  Up to 0.8.2 a member that says ``switchport
      mode trunk`` and leaves its list to its port-channel was a
      trunk of every VLAN, and every target that writes a member's
      VLANs carried on it the VLANs its LAG leaves out.  No parser
      of the table takes a port for a trunk from a trunk line alone
      (``switchport trunk
      native vlan N`` and no ``switchport mode trunk``): the NX-OS
      and EOS parsers did up to 0.8.2, on platforms whose port is an
      access port until it is told otherwise and keeps such a line
      without acting on it.  A trunk a parser inferred would be given
      nothing from the platform's list: the empty list where it
      states none, and an ``add`` or a ``remove`` on its first allowed
      line starting from nothing.  That is fewer VLANs than a trunk
      would carry, and never more.
    * A port that NEGOTIATES whether it is a trunk (IOS-XE ``dynamic
      auto`` and ``dynamic desirable``) is given its list as a trunk
      is, the platform's where it states none: the list is what it
      carries once it is a trunk, and ``none`` there is no VLAN.  Up
      to 0.8.2 such a port's ``none`` was no list at all, and a port
      that negotiated a trunk carried every VLAN.
    * A port that is not a trunk has the list its own stanza states
      (IOS-XE, NX-OS and EOS keep one on such a port), and none
      otherwise.

    A stanza that states trunk lines and NO mode, of an interface
    whose mode line in another stanza says it is a trunk (the mode
    stated last, :meth:`mode_line`), is a record of that trunk, and is
    made one: the device applies every line of the name to one
    interface.  A parser that took a trunk line for a trunk had made
    such a record a trunk by its inference; without it, an ``allowed
    vlan add 100`` in a second stanza was a record of no mode, and
    VLAN 100 was carried on no target that writes a list for a trunk
    alone.  A stanza that states nothing of a trunk (a description
    added later) is left as it is.

    And the record of a TRUNK is given its interface's NATIVE VLAN
    where the interface states none (:meth:`native_line`), in any
    stanza: the platform's default, where the record's list holds it
    (:func:`unstated_native_vlan`) -- where the interface SAYS it is
    a trunk, as for the platform's list.  The default is a trunk's.
    A port in another mode, or in none, that keeps trunk lines
    (IOS-XE, NX-OS, EOS) is given nothing from it: a native VLAN put
    there would be written as the untagged VLAN of a port whose text
    does not say it is a trunk.  It is given AFTER the list, since a trunk
    with no allowed line holds the default by the platform's list
    and not by a line.  And where the text says the native VLAN is
    sent tagged (:meth:`native_is_tagged`), a trunk is given NO native
    VLAN: not the default, and not one its interface states.  Such a
    trunk carries no VLAN untagged, which is what ``None`` says, and
    the tree has no field for the id of a native VLAN sent tagged.

    And a port that says it is ROUTED (``no switchport``,
    :meth:`layer_line`) is given none of this.  Its access VLAN, its
    trunk lines, its voice VLAN and its mode are taken off every
    record of it: the port is in no VLAN, whatever switchport lines
    are left on it, and wherever the line stands among them.  Only a
    ``switchport`` alone, met after it, makes the port switched again,
    with the lines it has.  Up to 0.9.0 the lines won, and a routed
    port was in a VLAN on the target.

    What this makes from few bytes is counted before it is made, as
    VLAN ids (:func:`...limits.charge`).  The platform's list is
    4,094 ids for a trunk whose stanza is two lines
    (:func:`unstated_trunk_list`), and for the first ``add`` or
    ``remove`` of an interface (:func:`merge_trunk_allowed`).  And
    where a parser makes a record a stanza, a stanza that is met
    again is a record with a list of its own: the interface's list
    copied for it (:meth:`settle`).  An ``add`` or a ``remove`` in
    such a stanza makes a list as well, while the list it started
    from stays with the record of the earlier stanza
    (:meth:`allowed_line`): a record that turns out to be no trunk
    keeps the list its own stanza left.  Both are made, and both are
    counted.  A parser that keeps one record a name makes neither.
    A list a line states outright is
    counted where its ranges are read, and once: the ids of a line
    are read one time, whatever is made of them.

    Args:
        codec: A codec of :data:`TRUNK_THAT_STATES_NO_LIST`.
        parse_ids: Reads a comma/hyphen id list, for
            :func:`merge_trunk_allowed`.

    Raises:
        KeyError: *codec* is not in the table.
    """

    def __init__(
        self,
        codec: str,
        *,
        parse_ids: Callable[[str], list[int]] = _parse_vlan_list,
    ) -> None:
        self._codec = codec
        self._parse_ids = parse_ids
        # What ``add`` and ``remove`` start from on an interface's
        # first allowed line: the platform's list.
        self._platform: tuple[int, ...] = (
            EVERY_VLAN_ID if TRUNK_THAT_STATES_NO_LIST[codec] == TRUNK_ALL
            else ()
        )
        self._allowed: dict[str, list[int]] = {}
        # The same lines applied to an empty list, kept only for an
        # interface whose every allowed line so far is an ``add`` or
        # a ``remove``: the one case in which the platform's list is
        # part of what the lines come to.
        self._from_nothing: dict[str, list[int]] = {}
        self._said_trunk: set[str] = set()
        # The mode each interface states LAST, in any stanza: the mode
        # the device has once every line of the name is applied.
        self._last_mode: dict[str, str] = {}
        # The interfaces that state a native VLAN; and whether the
        # text says the native VLAN is sent tagged, by interface
        # (``None``: the line for every trunk of the config).
        self._native_stated: set[str] = set()
        self._native_tagged: dict[str | None, bool] = {}
        # The LAG each interface's stanza names (``channel-group N``),
        # by the LAG's key: the one stated last.
        self._member_of: dict[str, str] = {}
        # Whether each interface says that it is routed (``no
        # switchport``) or switched (``switchport``): the line met
        # last.
        self._routed: dict[str, bool] = {}
        # The interfaces that have stated an allowed line since a
        # record of them was last made: in the stanza being read.
        self._in_this_stanza: set[str] = set()
        # Each record made: its interface's key, whether its own
        # stanza stated an allowed line, and the interface's two
        # lists as they stood then (``None`` twice: none stated yet).
        self._made: list[tuple[
            CanonicalInterface, str, bool, list[int] | None, list[int] | None,
        ]] = []

    @staticmethod
    def key(header: str) -> str:
        """The key of the interface a stanza's *header* line names:
        the line with its white space taken out, in lower case.

        ``interface Vlan 10``, ``interface vlan10`` and the same line
        met again are one interface; ``interface port-channel 1`` and
        ``interface port-channel 2`` are two.
        """
        return "".join(header.split()).lower()

    def says_trunk(self, key: str) -> None:
        """Interface *key* states that it is a trunk (``switchport
        mode trunk``; on AOS-CX a ``vlan trunk`` line, which is how a
        trunk is stated there)."""
        self._said_trunk.add(key)
        self._last_mode[key] = "trunk"

    def mode_line(self, key: str, mode: str) -> None:
        """Interface *key* states ``switchport mode <mode>``, in lower
        case: :meth:`says_trunk` where the mode is ``trunk``, and the
        same for the list where it is a mode that negotiates a trunk
        (:func:`its_list_is_a_trunks`).  The mode stated last is the
        interface's (:meth:`settle`)."""
        if its_list_is_a_trunks(mode):
            self._said_trunk.add(key)
        self._last_mode[key] = mode

    def native_line(self, key: str) -> None:
        """Interface *key* states its native VLAN, in this stanza or
        another (``switchport trunk native vlan N``; on AOS-CX
        ``vlan trunk native N``, with ``tag`` after it or without).

        For a parser that makes a record a stanza, the record of
        another stanza of the interface does not hold the native
        VLAN, and is owed no default.  A parser that keeps one
        record a name has it on the record."""
        self._native_stated.add(key)

    def layer_line(self, key: str, line: str) -> bool:
        """Read *line* of interface *key* where it is ``no
        switchport`` or ``switchport`` alone: whether the port is
        routed or switched, the line met last.  Returns whether it was
        one of the two (:meth:`settle` says what becomes of it)."""
        words = line.lower().split(None, 2)
        if words not in (["no", "switchport"], ["switchport"]):
            return False
        self._routed[key] = words[0] == "no"
        return True

    def _settle_routed(self) -> tuple[set[str], list[str]]:
        """Note on each record of a port that says it is routed that it
        does, and take from it what its switchport lines state: a
        routed port is in no VLAN, whatever such lines are left on it
        (the class docstring).  Not on a member of a LAG: OS10 prints
        ``no switchport`` on each of them, whatever the LAG is, so
        there the line does not say "in no VLAN".

        Returns:
            The keys of the routed ports, and the names of those that
            had such lines, each once, in the order of the config.
        """
        members = {
            key for iface, key, _own, _allowed, _from in self._made
            if iface.lag_member_of
        } | self._member_of.keys()
        routed = {key for key, says in self._routed.items() if says} - members
        kept_lines: dict[str, None] = {}
        for iface, key, in_its_stanza, _allowed, _from in self._made:
            if key not in routed:
                continue
            iface._no_switchport = True
            if (
                in_its_stanza
                or iface.switchport_mode is not None
                or iface.access_vlan is not None
                or iface.trunk_native_vlan is not None
                or iface.voice_vlan is not None
            ):
                kept_lines[iface.name] = None
            iface.switchport_mode = None
            iface.access_vlan = None
            iface.trunk_native_vlan = None
            iface.trunk_allowed_vlans = []
            iface.voice_vlan = None
        return routed, list(kept_lines)

    def member_line(self, key: str, lag_key: str) -> None:
        """Interface *key* is a member of the LAG whose key is
        *lag_key* (``channel-group N``): the key the parser gives the
        LAG's own record -- :meth:`key` of its header line, for a
        parser that makes a record a stanza, and its name for one that
        keeps a record a name.  A member that is a trunk and states no
        list is given its LAG's (:meth:`settle`)."""
        self._member_of[key] = lag_key

    def _lag_lists(self) -> dict[str, tuple[int, ...] | list[int]]:
        """What each LAG a member names carries, by the LAG's key: the
        list its lines come to where it says it is a trunk, the
        platform's where it states none, and nothing where it states
        another mode.  A LAG no record was made of, or that states no
        mode, is not here, and its member keeps the platform's list:
        nothing the parser reads states what the bundle carries."""
        made = {key for _iface, key, _own, _allowed, _from in self._made}
        lists: dict[str, tuple[int, ...] | list[int]] = {}
        for lag_key in set(self._member_of.values()):
            mode = self._last_mode.get(lag_key)
            if lag_key not in made or mode is None:
                continue
            if mode != "trunk":
                lists[lag_key] = ()
                continue
            stated = self._allowed.get(lag_key)
            lists[lag_key] = self._platform if stated is None else stated
        return lists

    def native_is_tagged(self, key: str | None = None, tagged: bool = True) -> None:
        """The text says the native VLAN is sent TAGGED: on interface
        *key* (``switchport trunk native vlan tag``; on AOS-CX ``vlan
        trunk native N tag``), or, with no key, on every trunk of the
        config (``vlan dot1q tag native``).  With *tagged* false the
        interface's own text says it is NOT (``no switchport trunk
        native vlan tag``), and the line for every trunk does not
        overrule it.  What an interface says last stands.

        A trunk whose native VLAN is sent tagged is given no native
        VLAN (:meth:`settle`)."""
        self._native_tagged[key] = tagged

    def _sent_tagged(self, key: str) -> bool:
        """Whether the native VLAN of interface *key* is sent tagged:
        its own word, or else the line for every trunk."""
        return self._native_tagged.get(key, self._native_tagged.get(None, False))

    def allowed_is(self, key: str, allowed: list[int]) -> list[int]:
        """Interface *key* states its list outright, as *allowed*
        (which is kept, not copied).  Returns it."""
        self._allowed[key] = allowed
        self._from_nothing.pop(key, None)
        self._in_this_stanza.add(key)
        return allowed

    def allowed_line(self, key: str, remainder: str) -> list[int]:
        """Apply one ``switchport trunk allowed vlan <remainder>`` line
        of interface *key* (:func:`merge_trunk_allowed`) to the list
        the interface has stated so far, in this stanza or an earlier
        one.

        Returns:
            The interface's list after the line.  It is not changed
            afterwards: the next line makes a new one.

        Raises:
            LimitExceeded: What the line makes passes the limit on
                VLAN ids.
        """
        before = self._allowed.get(key)
        word = remainder.split(None, 1)[0].lower() if remainder.strip() else ""
        relative = word in ("add", "remove")
        # ``add`` and ``remove`` copy the list they start from.
        # Within a stanza the list a line started from is let go
        # when the line has been applied.  A list stated in an
        # EARLIER stanza is not: it stays with the record made of
        # that stanza, and this line makes another beside it -- so
        # a stanza of two lines, met again and again, is its
        # interface's whole list each time.  Counted first.
        again = relative and key not in self._in_this_stanza
        said = f"{_STANZA_MET_AGAIN}: {remainder.strip()}"
        if again and before:
            charge("vlan_ids", len(before), said)
        # The ids of the line are read ONCE, for both lists below.
        # Read twice a range is counted twice, and the number a
        # refusal prints is then more than the config names.
        read: dict[str, list[int]] = {}

        def ids_of(text: str) -> list[int]:
            if text not in read:
                read[text] = self._parse_ids(text)
            return read[text]

        after = self._allowed[key] = merge_trunk_allowed(
            before, remainder, parse_ids=ids_of, unstated=self._platform,
        )
        self._in_this_stanza.add(key)
        if self._platform:
            if relative and (before is None or key in self._from_nothing):
                started = self._from_nothing.get(key)
                if again and started:
                    charge("vlan_ids", len(started), said)
                self._from_nothing[key] = merge_trunk_allowed(
                    started, remainder, parse_ids=ids_of,
                )
            else:
                self._from_nothing.pop(key, None)
        return after

    def made(self, key: str, iface: CanonicalInterface) -> CanonicalInterface:
        """A record of interface *key* has been made: every line of
        its stanza has been handed over.  Returns *iface*.

        A parser that keeps one record a name calls this for each
        when the config has been read.
        """
        allowed = self._allowed.get(key)
        self._made.append((
            iface, key, key in self._in_this_stanza,
            allowed, self._from_nothing.get(key, allowed),
        ))
        self._in_this_stanza.discard(key)
        return iface

    def settle(self) -> list[str]:
        """Give each record handed to :meth:`made` the allowed list of
        its interface, and then -- a trunk whose interface says it is
        one -- its native VLAN where the interface states none (the
        class docstring says which).  Called once,
        when every stanza has been read: a later stanza can state the
        list of an interface, or its native VLAN, or say that it is a
        trunk, after a record of it was made.

        No two records are given the same list object.  A list made
        here -- the platform's, for a trunk that states none, or a
        copy for the record of a stanza that is met again -- is
        counted before it is made.

        Returns:
            The names of the routed ports whose switchport lines were
            set aside, for the rows the parser makes of them
            (:func:`rows_of_kept_switchport_lines`).

        Raises:
            LimitExceeded: The lists pass the limit on VLAN ids.
        """
        handed: set[int] = set()
        lag_lists = self._lag_lists()
        # Ahead of the lists: a routed port is owed none.
        routed, kept_lines = self._settle_routed()
        for iface, key, in_its_stanza, allowed, from_nothing in self._made:
            if key in routed:
                continue
            if (
                iface.switchport_mode is None
                and (in_its_stanza or iface.trunk_native_vlan is not None)
                and its_list_is_a_trunks(self._last_mode.get(key))
            ):
                # Trunk lines in a stanza that states no mode, of an
                # interface whose mode line -- in another stanza --
                # says it is a trunk.  The device applies every line
                # of the name to ONE interface, which is a trunk, and
                # this record is that trunk too.  (An access VLAN its
                # stanza keeps stays, as a trunk keeps one: not acted
                # on, and written back -- :func:`kept_access_line`.)
                # So for a port that negotiates one.
                iface.switchport_mode = self._last_mode[key]
            if not its_list_is_a_trunks(iface.switchport_mode):
                # No trunk, and no port that negotiates one: the list
                # its own stanza states, if any.
                if not in_its_stanza or allowed is None:
                    continue
            else:
                # What the interface states by the end, if anything:
                # every line of the name is applied to one interface,
                # whichever stanza it is in.
                allowed = self._allowed.get(key)
                from_nothing = self._from_nothing.get(key, allowed)
                if key not in self._said_trunk:
                    # A trunk no line of its interface says is one:
                    # nothing of the platform's list.  (No parser of
                    # the table makes such a record after 0.8.2; one
                    # that did would carry fewer VLANs, never more.)
                    allowed = [] if from_nothing is None else from_nothing
                elif allowed is None:
                    carried = lag_lists.get(self._member_of.get(key, ""))
                    if carried is None or not self._platform:
                        allowed = unstated_trunk_list(self._codec, iface.name)
                    else:
                        # A member of a LAG: what its bundle carries,
                        # in place of every VLAN.
                        if carried:
                            charge(
                                "vlan_ids", len(carried),
                                f"{_A_MEMBER_CARRIES_ITS_LAG}: {iface.name}",
                            )
                        allowed = list(carried)
            if id(allowed) in handed:
                if allowed:
                    charge(
                        "vlan_ids", len(allowed),
                        f"{_STANZA_MET_AGAIN}: {iface.name}",
                    )
                allowed = list(allowed)
            handed.add(id(allowed))
            iface.trunk_allowed_vlans = allowed
            if iface.switchport_mode == "trunk" and self._sent_tagged(key):
                # Its native VLAN is sent tagged: it carries no VLAN
                # untagged, whatever id its text states.
                iface.trunk_native_vlan = None
            # The default native VLAN is a trunk's: for a record
            # that is a trunk, of an interface that says it is one
            # (the test made above for the platform's list).
            elif (
                iface.switchport_mode == "trunk"
                and key in self._said_trunk
                and iface.trunk_native_vlan is None
                and key not in self._native_stated
            ):
                iface.trunk_native_vlan = unstated_native_vlan(
                    self._codec, allowed,
                )
        return kept_lines


def _digits_of(ordered: list[int]) -> int:
    """How many digits the ids of *ordered* (sorted) are written with:
    exact from 0 to 9999, and four for an id with more."""
    return 4 * len(ordered) - (
        bisect_left(ordered, 10) + bisect_left(ordered, 100)
        + bisect_left(ordered, 1000)
    )


def coalesced_ids_length(ids: Sequence[int]) -> int:
    """How long ``_coalesce_vlan_ids(sorted(set(ids)))`` is, without
    writing it: each run of consecutive ids is its first id, or its
    first and last id and one character between them (``10-12``,
    ``10,11``), and the runs are joined by commas.

    Exact for ids from 0 to 9999, which is every VLAN id; an id with
    more digits is counted as four, so the answer is never more than
    the text.  The work is a sort and a few passes in C: no Python
    code runs for an id, and no text is made.
    """
    ordered = sorted(ids)
    if any(map(eq, ordered, islice(ordered, 1, None))):
        ordered = sorted(set(ordered))
    if not ordered:
        return 0

    def ends_a_run():
        # True at i where the id after ordered[i] is not ordered[i] + 1.
        return map(ne, islice(ordered, 1, None), map((1).__add__, ordered))

    starts = [ordered[0], *compress(islice(ordered, 1, None), ends_a_run())]
    ends = [*compress(ordered, ends_a_run()), ordered[-1]]
    # The last id of each run of more than one.
    longer = list(compress(ends, map(ne, ends, starts)))
    return (
        _digits_of(starts) + _digits_of(longer) + len(longer)
        + len(starts) - 1
    )


def charge_id_lines(
    interfaces: Iterable[Any], lead: str, *, codec: str,
    kept: Callable[[Any], bool],
) -> None:
    """Count the lines that carry a port's allowed-VLAN list, BEFORE a
    renderer writes any of them.

    IOS-XE and EOS take the list as ``lead`` and its ids as ranges
    (:func:`_coalesce_vlan_ids`).  A run of ids is short, but a list
    whose ids do not run -- every other id -- is written id by id, and
    a tree of such lists is megabytes of those lines.  The lists say
    so before the first character (:func:`coalesced_ids_length`): a
    renderer calls this once, ahead of its output.  What is charged is
    the length of those lines and nothing else, so it is never more
    than the output is.  (Up to 0.8.2 both wrote every list id by id:
    a trunk of ``1-99,101-4094`` was one line of some 19,000
    characters.)

    A list means what it says, and the count follows what is then
    written (:func:`switchport_trunk_allowed_value`).  On a TRUNK the
    list that is the platform's own for a trunk with no line -- every
    VLAN, for both of these -- is no line, and nothing is counted
    for that port; no VLAN is the line that says ``none``; any other
    list is its ids.  On a port that is not a trunk a list is kept as
    it stands (:func:`kept_trunk_lines`): every id is the word ``all``
    there, and no VLAN is no line.

    Args:
        interfaces: The interfaces the renderer is about to write.
        lead: The line up to the first id, as the renderer writes it.
        codec: The renderer's codec, a key of
            :data:`TRUNK_THAT_STATES_NO_LIST`.
        kept: Whether the renderer writes the list of a port that is
            NOT a trunk: IOS-XE for every such port, EOS for one that
            it does not write as a routed port.

    Raises:
        LimitExceeded: Those lines alone are longer than the output
            may be (:mod:`netcanon.migration.limits`).
        KeyError: *codec* is not in the table.
    """
    unwritten = TRUNK_THAT_STATES_NO_LIST[codec]
    total = ports = 0
    for iface in interfaces:
        ids = iface.trunk_allowed_vlans
        if its_list_is_a_trunks(iface.switchport_mode) and (
            iface.switchport_mode == "trunk" or kept(iface)
        ):
            says = trunk_list_says(ids)
            if says == unwritten:
                continue
            value = len("none") if says == TRUNK_NONE else coalesced_ids_length(ids)
        elif not ids or not kept(iface):
            continue
        else:
            value = len("all") if is_every_vlan(ids) else coalesced_ids_length(ids)
        total += len(lead) + value + 1
        ports += 1
    if ports:
        charge(
            "text", total,
            f"the allowed-VLAN lists of {ports:,} ports, as written",
        )


def _run_token(lo: int, hi: int) -> str:
    """Format a single consecutive run for :func:`_coalesce_vlan_ids`.

    A two-wide run (``10,11``) stays comma-separated rather than
    ``10-11`` — both re-parse identically, but the comma form matches the
    show-output convention for adjacent pairs.
    """
    if hi == lo:
        return str(lo)
    if hi == lo + 1:
        return f"{lo},{hi}"
    return f"{lo}-{hi}"


def _coalesce_vlan_ids(ids: list[int]) -> str:
    """Coalesce a sorted, de-duplicated VLAN-id list into comma/hyphen form.

    ``[1, 10, 11, 12, 20]`` → ``"1,10-12,20"``.  Consecutive runs of three
    or more collapse to ``lo-hi``; the inverse of :func:`_parse_vlan_list`
    so a ``vlan trunk allowed`` / id-list round-trips.  Shared by the
    codecs that previously carried a byte-identical private copy
    (``cisco_nxos``, ``aruba_aoscx``).  The caller is responsible for
    sorting and de-duplicating *ids* first.
    """
    if not ids:
        return ""
    parts: list[str] = []
    run_start = prev = ids[0]
    for vid in ids[1:]:
        if vid == prev + 1:
            prev = vid
            continue
        parts.append(_run_token(run_start, prev))
        run_start = prev = vid
    parts.append(_run_token(run_start, prev))
    return ",".join(parts)


# ---------------------------------------------------------------------------
# Cisco header lines: a type and its number as two words, and keywords
# ---------------------------------------------------------------------------

#: A word that follows ``interface`` on a Cisco-shaped header line
#: and is no interface type.
#:
#: * ``interface preconfigure TenGigE0/0/0/12`` (IOS XR) holds
#:   configuration for an interface the system does not have until
#:   its line card is put in.
#: * ``interface range ...`` configures several interfaces at once.
#:   IOS does not print it in ``show running-config``; a text written
#:   by hand, or one from another system, can hold it.  Its body is
#:   in no output, and its row says so and holds the job.
#: * ``interface breakout 1/1/49 map 100g-1x`` splits a port into
#:   lanes.  It is OS10's grammar, in a text these parsers can be
#:   handed, and it states nothing on any interface.
#:
#: None of the three is a name, and none is joined to what follows
#: it (:func:`spaced_port_name`).
NOT_AN_INTERFACE_TYPE = frozenset({"breakout", "preconfigure", "range"})

#: The one of them whose stanza the device holds and does not run.
_HELD_KEYWORD = "preconfigure"

#: The first word after ``interface`` on a header line.
_HEADER_WORD_RE = re.compile(r"^interface\s+(\S+)", re.IGNORECASE)


def spaced_port_name(first: str, second: str | None) -> str:
    """The interface name that two words of a Cisco line spell.

    IOS and IOS XR read ``interface ethernet 1/11`` and ``ip route
    0.0.0.0 0.0.0.0 loopback 66`` as ``Ethernet1/11`` and
    ``Loopback66``: a type and its number may be written apart.
    ``show running-config`` prints them together, so the spaced form
    is in pasted and documentation-shaped text.  Read a word at a
    time, the name was the TYPE: two stanzas made one interface
    called ``ethernet``, and in a route the interface's number was
    taken for the distance.

    The two words are one name when *first* is a type on its own (it
    ends in a letter, as a type does and a whole name does not) and
    *second* begins with a digit.  What follows a whole name is a
    keyword (``point-to-point``, ``l2transport``), which is left
    where it is.  The letters stay as the config has them.

    Args:
        first: The word in the place of a name.
        second: The word after it, or ``None`` at the end of a line.

    Returns:
        ``first + second`` when the two are one name, else *first*.
        A word of :data:`NOT_AN_INTERFACE_TYPE` is returned alone.
    """
    if (
        second
        and first[-1:].isalpha()
        and second[0].isdigit()
        and first.lower() not in NOT_AN_INTERFACE_TYPE
    ):
        return first + second
    return first


#: The characters a host name is written in (RFC 1123).
_HOST_NAME_CHARACTERS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-."
)


def is_a_host_name(word: str) -> bool:
    """Whether *word* is a DNS host name: labels of letters, digits and
    hyphens (RFC 1123), none longer than 63 characters or beginning or
    ending with a hyphen, joined by dots, with a letter somewhere -- so
    that no address is one, and no word with a colon or a slash.

    Args:
        word: One word of a config line.

    Returns:
        Whether it is a host name.
    """
    if not word or len(word) > 253 or not set(word) <= _HOST_NAME_CHARACTERS:
        return False
    return any(c.isalpha() for c in word) and all(
        label and len(label) <= 63 and label[0] != "-" and label[-1] != "-"
        for label in word.split(".")
    )


#: Where the name part of an ``interface`` header names more than one
#: interface: a list (a comma) or a range (a hyphen between two
#: numbers).  NX-OS and EOS take either where a name goes (``interface
#: Ethernet1/1-4``, ``interface Ethernet1,3``); ``show running-config``
#: prints neither.  A hyphen in a type (``Port-Channel10``) follows a
#: letter, and one that a letter follows is in a name: another vendor's
#: name (``ether1-gateway``) is written as it is where the target has
#: none for it, and is read back as that name.
_NAMES_SEVERAL_RE = re.compile(r",|\d[ \t]*-[ \t]*\d")


def one_interface_named(header: str) -> str:
    """The one interface an NX-OS, EOS or OS10 ``interface`` *header*
    line names, or ``""`` where it names none or several.

    The name is one word, or a type and its number written apart
    (:func:`spaced_port_name`; NX-OS and EOS take ``interface
    ethernet 1/2`` and print ``interface Ethernet1/2``, and OS10 takes
    ``interface ethernet 1/1/14`` and prints ``interface
    ethernet1/1/14``).  A header that
    names a range or a list names no ONE interface, and nor does a
    keyword of :data:`NOT_AN_INTERFACE_TYPE`, two words that are not
    one name, or more words than a name has.  Read a word at a time,
    ``interface ethernet 1/2`` was an interface called ``ethernet`` on
    NX-OS, and ``interface Ethernet1/1-4`` one of that name on both; on
    EOS a header of two words opened no stanza, and the interface was
    in no record and no row.

    Args:
        header: The header line.

    Returns:
        The name, its letters as the line has them, or ``""``.
    """
    words = header.split()[1:]
    if not words or len(words) > 2 or _NAMES_SEVERAL_RE.search(" ".join(words)):
        return ""
    if words[0].lower() in NOT_AN_INTERFACE_TYPE:
        return ""
    if len(words) == 1:
        return words[0]
    name = spaced_port_name(words[0], words[1])
    return name if name != words[0] else ""


def next_hop_elsewhere_rows(head: str, count: int, form: str) -> list[str]:
    """The row that says how many static routes are not translated
    because their next hop is in another VRF.

    A route of one VRF whose next hop is looked up in another (IOS
    ``global`` and ``nexthop-vrf``, NX-OS ``vrf <name>`` after the next
    hop, EOS ``egress-vrf``, IOS XR ``<prefix> vrf <name>``, VyOS
    ``next-hop <address> vrf <name>``) is a
    route the tree has no form for: a canonical route has one VRF.
    Read as a route of its own VRF, it was written into that VRF on
    every target, its next hop looked up where it is not, in a job
    that said nothing.  The parser leaves it out, and one row says how
    many and in what form, for the operator to find each line.  The
    route is in force on the source, so the row is a section, not a
    statement left out, and it holds the job.

    Args:
        head: Where the routes are, as the row begins (``ip route``,
            ``router static``).
        count: How many routes were left out.
        form: The form of such a line, as the platform writes it.

    Returns:
        One row, or none where *count* is 0.
    """
    if not count:
        return []
    return [row_that_holds_the_job(
        f"{head}: {count} route(s) whose next hop is in another VRF "
        f"({form}): the tree has no form for a next hop outside the "
        "route's own VRF; not translated"
    )]


def vrf_named(words: Sequence[str], keywords: frozenset[str]) -> str | None:
    """The VRF a line names after one of *keywords*, among its *words*.

    Args:
        words: The words of the line.
        keywords: The words, in lower case, that the platform
            writes before a VRF's name on such a line (``vrf``,
            ``use-vrf``).

    Returns:
        The word after the first such keyword; ``""`` where the
        keyword is the last word, which names a VRF and not which;
        ``None`` where the line has none.
    """
    for i, word in enumerate(words):
        if word.lower() in keywords:
            return words[i + 1] if i + 1 < len(words) else ""
    return None


def server_elsewhere_rows(head: str, count: int, form: str) -> list[str]:
    """The row that says how many DNS, NTP, syslog or RADIUS servers are
    not translated because the line reaches them in a VRF other than the
    global table.  A RADIUS server decides who can log in: its callers
    make the row one that holds the job (``row_that_holds_the_job``).

    A canonical server (``dns_servers``, ``ntp_servers``,
    ``syslog_servers``; ``radius_servers`` with its ports and key) is an
    address and no table: the tree has
    no VRF for it, and every renderer writes it in the target's
    global table.  A server the source reaches in another VRF --
    IOS-XE ``vrf <name>``, NX-OS ``use-vrf <name>``, EOS and IOS XR
    ``vrf <name>`` other than ``default``, Junos ``routing-instance
    <name>`` -- was read past its VRF and written in the global table
    on every target, where the device may not reach it, in a job
    that said nothing.  The parser leaves it out, and one row a kind
    says how many and in what form, for the operator to find each
    line.  The server is in force on the source, so the row is a
    section, not a statement left out.

    Args:
        head: The kind of server, as the row begins (``ip
            name-server``, ``ntp server``, ``logging host``).
        count: How many servers were left out.
        form: The form of such a line, as the platform writes it.

    Returns:
        One row, or none where *count* is 0.
    """
    if not count:
        return []
    return [
        f"{head}: {count} server(s) reached in a VRF other than the "
        f"global table ({form}): the tree has no form for a server's "
        "VRF; not translated"
    ]


def names_the_null_interface(header: str) -> bool:
    """Whether the ``interface`` *header* line opens the stanza of the
    null interface (``interface Null0``; OS10 ``interface null 0``).

    That interface is where a route that discards goes
    (:data:`~netcanon.migration.canonical.intent.DISCARD_HOP`): the
    device has it whatever its config says, and it is no port.  Read
    as an interface, its stanza was a record named ``Null0`` -- written
    onto every target as an interface of that name (``ethernet Null0``
    on VyOS, ``edit "Null0"`` on FortiOS, a port to look up on
    RouterOS), held as a name nobody had translated, and, with devices
    declared, listed as a port the source model does not have.
    """
    return is_discard_hop(" ".join(header.split()[1:]))


def _without_stanzas(
    raw: str, takes_out: Callable[[str], bool],
) -> tuple[str, dict[str, int]]:
    """*raw* without each ``interface`` stanza whose header line
    *takes_out* names, or that opens the null interface
    (:func:`names_the_null_interface`), and the header of each, white
    space apart, in the order met and once each, with the number of
    lines under it that state something (:func:`_states_something`),
    whether a parser knows them or not.  The header of a null
    interface's stanza is given only where that number is not 0: an
    empty one says nothing that the output lacks.  A stanza ends where
    the interface readers end one, at the next line that is not
    indented: a line that begins with a space or a tab is of the body,
    and so is an empty line."""
    lines = raw.splitlines(keepends=True)
    kept: list[str] | None = None
    headers: dict[str, int] = {}
    inside: str | None = None
    for at, line in enumerate(ticked(lines)):
        if inside is not None and line[:1].isspace():
            if _states_something(line):
                headers[inside] = headers.get(inside, 0) + 1
            continue
        inside = None
        if _HEADER_WORD_RE.match(line) and (takes_out(line) or names_the_null_interface(line)):
            if kept is None:
                kept = lines[:at]
            inside = " ".join(line.split())
            if not names_the_null_interface(line):
                headers.setdefault(inside, 0)
            continue
        if kept is not None:
            kept.append(line)
    if kept is None:
        return raw, {}
    return "".join(kept), headers


def _states_something(line: str) -> bool:
    """Whether a *line* of a stanza's body is more than an empty line,
    a comment (``!``) or the ``exit`` that closes the stanza."""
    words = line.strip()
    return bool(words) and not words.startswith("!") and words.lower() != "exit"


def _names_several(header: str) -> bool:
    """Whether the ``interface`` *header* line names more than one
    interface: ``interface range ...``, or a range or a list where a
    name goes (:data:`_NAMES_SEVERAL_RE`).  The ports of an ``interface
    breakout`` line and the interface of an ``interface preconfigure``
    line are not asked after, and nor is a comment after the name."""
    word = _HEADER_WORD_RE.match(header)
    if word is None:
        return False
    keyword = word.group(1).lower()
    if keyword in NOT_AN_INTERFACE_TYPE:
        return keyword == "range"
    name = header[word.start(1):].partition("!")[0]
    return _NAMES_SEVERAL_RE.search(name) is not None


def _opens_with_a_keyword(header: str) -> bool:
    """Whether the first word after ``interface`` on *header* is one
    of :data:`NOT_AN_INTERFACE_TYPE`."""
    word = _HEADER_WORD_RE.match(header)
    return bool(word) and word.group(1).lower() in NOT_AN_INTERFACE_TYPE


def without_stanzas_of_no_one_interface(raw: str) -> tuple[str, dict[str, int]]:
    """*raw* without each ``interface`` stanza whose header names no
    ONE interface (:func:`one_interface_named`), and the header line of
    each -- NX-OS and EOS, where a range or a list goes where a name
    does, and OS10, whose ``interface range`` and ``interface
    breakout`` lines name none.

    Such a stanza configures every interface it names, where it was
    typed, and is not translated: it is taken out before any reader
    sees it, its body with it, and its header line is a section row of
    ``dropped_tier3_sections`` (:func:`keyword_stanza_rows`), as an
    IOS-XE ``interface range`` stanza is.  Read as one interface, a
    range was an interface named for the range on every target.  The
    null interface's stanza is taken out too
    (:func:`names_the_null_interface`).

    Returns:
        ``(text, headers)`` as :func:`without_keyword_or_range_stanzas`
        returns them.
    """
    return _without_stanzas(raw, lambda line: not one_interface_named(line))


def without_keyword_or_range_stanzas(raw: str) -> tuple[str, dict[str, int]]:
    """*raw* without the ``interface`` stanzas a keyword opens or whose
    header names more than one interface, and the header line of each
    -- IOS-XE CLI, IOS XR and AOS-CX.

    A header whose first word is one of :data:`NOT_AN_INTERFACE_TYPE`
    names no interface a record can be made for.  Read as a name, the
    keyword became an interface of the tree and was written into every
    target's output.  The whole stanza is taken out before any reader
    sees it -- its body with it, so that a ``bundle id`` or an
    ``encapsulation dot1q`` inside binds nothing -- and its header is
    returned for ``dropped_tier3_sections``
    (:func:`keyword_stanza_rows`): the stanza is not translated, and
    the list says which.  A stanza ends where the interface readers
    end one, at the next line that is not indented: a line that
    begins with a space or a tab is of the body, and so is an empty
    line.  The keyword is read in any letter case, as ``interface``
    is.  The stanza of the null interface, which is no port, is taken
    out the same way (:func:`names_the_null_interface`); its header is
    returned only where its body states something.

    So is a stanza whose header has a range or a list where a name goes
    (:func:`_names_several`).  Read for one name, ``interface
    GigabitEthernet1/0/1 - 2`` was port 1 alone with every line of the
    two, AOS-CX ``interface lag 1-2`` LAG 1, and ``interface vlan
    10-12`` VLAN 10 or an interface of that name.  Whether each platform
    takes such a header is not established; the text names several.
    :func:`one_interface_named` is not asked here: a header of these
    platforms has words after the name (``point-to-point``,
    ``l2transport``, ``multi-chassis``).

    Returns:
        ``(text, headers)``: *raw* itself when it has no such stanza;
        the header lines as written, white space apart, in the order
        met and once each, and for each the number of lines under it
        that state something.
    """
    return _without_stanzas(
        raw, lambda line: _opens_with_a_keyword(line) or _names_several(line),
    )


def keyword_stanza_rows(headers: Mapping[str, int]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the stanzas
    :func:`without_keyword_or_range_stanzas` or
    :func:`without_stanzas_of_no_one_interface` took out.

    The keywords are two different things to say.  ``interface
    preconfigure <name>`` is a statement the device HOLDS AND DOES
    NOT RUN, configuration for an interface it does not have: its row
    is a left-out row (``_tier3_detection.left_out_rows``), which
    shows the stanza's path and nothing of its body, is one of a
    bounded number, and is not taken for a sign that the text was a
    config -- a text that is nothing but such stanzas translated
    nothing, and its job is not ``completed``.  ``interface range
    ...`` and ``interface breakout ...`` are in force where they
    were typed and are not translated: the row of each is its header
    line, a section like any other the output does not have.  So is
    an NX-OS or EOS header that names a range or a list, and the
    header of a null interface's stanza that states something
    (``interface Null0`` with ``no ip unreachables`` under it).

    A header that names more than one interface (:func:`_names_several`)
    with lines under it that state something holds the job
    (``row_that_holds_the_job``): the ports it names may have stanzas of
    their own, and are then in the output without those lines -- a port
    shut through a range came up on the target, in a job that said
    ``completed``.  The row says how many lines there are, and none of
    their text, which can be a key.  A range with nothing under it
    leaves the output short of nothing, and its row is the header line.

    Args:
        headers: The header lines and the number of lines under each,
            as :func:`without_keyword_or_range_stanzas` returns them.

    Returns:
        The left-out rows, then the header lines that are sections.
    """
    held: list[tuple[str, list[str]]] = []
    sections: list[str] = []
    for header, stated in headers.items():
        words = header.split()
        if words[1].lower() == _HELD_KEYWORD:
            held.append((_HELD_KEYWORD, [words[0].lower(), *words[2:]]))
        elif stated and _names_several(header):
            sections.append(row_that_holds_the_job(
                f"{header}: names more than one interface; {stated} line(s) under "
                "it are not in the output"
            ))
        else:
            sections.append(header)
    return [*left_out_rows(held, rest=_HELD_KEYWORD), *sections]


#: What a refusal calls the lines a profile is written out as
#: (:func:`with_profiles_written_out`).
_PROFILE_LINES = (
    "lines of a port profile or an interface template written out for "
    "each interface that takes it"
)


def with_profiles_written_out(
    raw: str,
    *,
    keyword: str,
    opens: Callable[[str], str | None],
    takes: Callable[[str], str | None],
    absent: str,
    in_force: Callable[[list[str]], bool] | None = None,
    own: Callable[[str], bool] | None = None,
    depth: int = 0,
) -> tuple[str, list[str]]:
    """*raw* with each profile an interface takes written out into the
    interface's stanza, and the rows of what was not.

    An NX-OS ``port-profile`` and an IOS-XE ``template`` are stanzas in
    column 0 whose lines an interface takes by one line of its own
    (``inherit port-profile <name>``, ``source template <name>``), and
    the running config prints that line under the interface, not the
    lines it gives.  Unread, a port that took its mode and its VLANs
    from one had neither in the output, in jobs that said
    ``completed``.  So an ``interface`` stanza that takes one is given
    the profile's lines AHEAD of its own, and every reader reads them
    in turn: a line the interface states itself comes later and is the
    one that holds, as it holds on the device (NX-OS: commands entered
    under the interface take precedence; IOS-XE: a template bound by
    ``source template`` is below the interface's own lines).  A profile
    that takes another (NX-OS, up to *depth* levels) is that one's
    lines and then its own, its own holding.  The profiles' stanzas are
    taken out of the text.

    What is not written out is said: a profile the text does not define
    is a section row (*absent* says why); a profile not in force
    (*in_force*: NX-OS applies one only under ``state enabled``) is a
    left-out row; and a line that takes a profile from a profile, past
    *depth* levels or round a loop, is a section row.

    The lines written out are counted before they are made
    (``copies``): a profile of many lines taken by many interfaces is
    their product, and a profile that takes another many times over
    multiplies again.

    Args:
        raw: The text, a stanza ending at the next line in column 0
            (an empty line is of the stanza, as the interface readers
            read one).
        keyword: What the platform calls a profile, for the rows.
        opens: The name of the profile a line in column 0 opens, or
            ``None``.
        takes: The name of the profile an indented line takes, or
            ``None``.
        absent: Why a profile an interface takes is not in the text.
        in_force: Whether a profile's lines put it in force; ``None``
            where every profile is.
        own: Whether a line of a profile is the profile's own (NX-OS
            ``state enabled``), not a line it gives an interface.
        depth: How many profiles a chain of them may hold, the one an
            interface takes counted; 0 where a profile takes none.

    Returns:
        ``(text, rows)``: *raw* itself and no rows where no profile is
        opened or taken.

    Raises:
        LimitExceeded: The lines written out pass the limit in force.
    """
    end = "\r\n" if "\r\n" in raw else "\n"
    blocks: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in ticked(raw.splitlines(keepends=True)):
        if not line.endswith(("\n", "\r")):
            line += end
        if line[:1].isspace():
            blocks[-1][1].append(line)
        else:
            blocks.append((line, []))
    profiles: dict[str, list[str]] = {}
    taking = False
    for header, body in ticked(blocks):
        name = None if header is None else opens(header)
        if name is not None:
            # A profile opened twice is one, its lines in turn.
            profiles.setdefault(name, []).extend(body)
        elif header is not None and _HEADER_WORD_RE.match(header):
            taking = taking or any(takes(line) is not None for line in body)
    if not profiles and not taking:
        return raw, []

    sections: dict[str, None] = {}
    held: dict[str, None] = {}
    # Whether each profile is in force, asked of its lines once and not
    # once for every interface that takes it.
    in_force_by_name = {
        name: in_force is None or in_force(body) for name, body in ticked(profiles.items())
    }
    # A profile's lines, by its name and how deep in a chain it was
    # met: each is made once, however many interfaces take it.
    made: dict[tuple[str, int], list[str]] = {}

    def lines_of(name: str, chain: tuple[str, ...]) -> list[str]:
        key = (name, len(chain))
        if key in made:
            return made[key]
        parts: list[list[str]] = []
        mine: list[str] = []
        for line in ticked(profiles[name]):
            inner = takes(line)
            if inner is None:
                if own is None or not own(line):
                    mine.append(line)
            elif inner in profiles and inner not in chain and len(chain) < depth:
                parts.append(lines_of(inner, (*chain, inner)))
            else:
                sections[f"{keyword} {name} {' '.join(line.split())} (not read)"] = None
        charge(
            "copies", sum(len(part) for part in parts) + len(mine),
            f"{keyword} {name}", _PROFILE_LINES,
        )
        made[key] = [line for part in parts for line in part] + mine
        return made[key]

    out: list[str] = []
    for header, body in ticked(blocks):
        if header is not None and opens(header) is not None:
            continue
        if header is not None:
            out.append(header)
        if header is None or not _HEADER_WORD_RE.match(header):
            out.extend(body)
            continue
        given: list[list[str]] = []
        kept: list[str] = []
        for line in ticked(body):
            name = takes(line)
            if name is None:
                kept.append(line)
            elif name not in profiles:
                sections[f"{keyword} {name} ({absent})"] = None
            elif not in_force_by_name[name]:
                held[name] = None
            else:
                given.append(lines_of(name, (name,)))
        if given:
            charge(
                "copies", sum(len(part) for part in given),
                " ".join(header.split()), _PROFILE_LINES,
            )
            for part in given:
                out.extend(part)
        out.extend(kept)
    rows = left_out_rows(
        (("profile-off", [keyword, name]) for name in held), rest="profile-off",
    )
    return "".join(out), [*rows, *sections]


#: The tags of a routed sub-interface, as its tag statement states them
#: when the statement is read whole: the outer 802.1Q tag, and the inner
#: one or ``None``.
Tags = tuple[int, int | None]


def a_tag(word: str) -> int | None:
    """*word* as one 802.1Q VLAN id (1 to 4094, in ASCII digits), else
    ``None``.

    A word that is not one id -- ``any``, a range, a list, a keyword --
    is not read as the id it begins with.
    """
    if not (word.isascii() and word.isdigit()) or len(word) > 4:
        return None
    vid = int(word)
    return vid if 1 <= vid <= 4094 else None


def second_dot1q_tags(statement: str) -> Tags | None:
    """The tags of a Cisco ``encapsulation dot1q`` statement, read whole.

    ``encapsulation dot1Q <outer>`` and ``encapsulation dot1Q <outer>
    second-dot1q <inner>`` (IOS-XE 17, "IEEE 802.1Q-in-Q VLAN Tag
    Termination"; IOS XR, "Configuring 802.1Q VLAN Interfaces").  Every
    other form is ``None``: ``second-dot1q any``, a range or a list of
    inner tags (an "ambiguous" sub-interface, in Cisco's word) -- a
    statement the tree has no form for -- and ``native``, which is
    one tag and more: the IOS-XE CLI parser reads it itself
    (``dot1q_native``).  Read for its first value, an ambiguous
    sub-interface was a sub-interface of the outer tag alone on every
    target, in jobs that said ``completed``.

    Args:
        statement: The line, white space at its ends apart.
    """
    words = statement.split()
    if [w.lower() for w in words[:2]] != ["encapsulation", "dot1q"]:
        return None
    if len(words) == 3:
        outer = a_tag(words[2])
        return None if outer is None else (outer, None)
    if len(words) == 5 and words[3].lower() == "second-dot1q":
        outer, inner = a_tag(words[2]), a_tag(words[4])
        if outer is not None and inner is not None:
            return (outer, inner)
    return None


def two_tags_left_out(iface: CanonicalInterface, as_what: str) -> str:
    """The comment line for a sub-interface that matches two 802.1Q
    tags, on a target that writes no form for two, or ``""`` for any
    other interface.

    A unit of two tags (``dot1q_inner_vlan``: Cisco ``second-dot1q``,
    EOS ``inner``, Junos ``vlan-tags``) takes only the frames that
    carry both.  Written as *as_what*, a sub-interface of its outer tag
    alone, it would take that VLAN's single-tagged frames instead, with
    the unit's address: frames the source never carried, which a
    sub-interface of that VLAN on the port would claim too.  So the
    unit is not written, and this line says why; it is said in the
    job's warnings (:func:`.._said.review_line`), which holds the job.
    The AOS-S and VyOS renderers write their own line for the same.

    Args:
        iface: An interface of the tree.
        as_what: What the target would have written the unit as.

    Returns:
        ``interface <name> (inner tag <inner>) -- review: <why>``, for
        the renderer to write behind its comment marker, or ``""``.
    """
    inner = iface.dot1q_inner_vlan
    if inner is None:
        return ""
    outer = iface.dot1q_vlan
    return review_line(
        f"interface {iface.name} (inner tag {inner})",
        f"the source config matches two 802.1Q tags here ({outer}, then "
        f"{inner}) and this codec writes no form for two; as {as_what} it "
        f"would take the frames of VLAN {outer} alone, so it is not written",
    )


def unread_tags_row(where: str, statement: str) -> str:
    """The row of ``dropped_tier3_sections`` for a sub-interface left
    out because its tag statement is not read whole.

    The sub-interface is in force on the source and is not in the
    output, so the row is a section's: where it is, and the statement.
    A tag statement holds VLAN ids and keywords, nothing secret.
    """
    return (
        f"{' '.join(where.split())}: {' '.join(statement.split())} -- not "
        f"one 802.1Q tag and at most one inner tag, so the sub-interface "
        f"is not translated"
    )


#: How many names a row of ``dropped_tier3_sections`` that stands for
#: many shows (:func:`a_few_named`); it counts the rest.
NAMES_SHOWN = 3


def a_few_named(names: Sequence[str]) -> str:
    """The first :data:`NAMES_SHOWN` of *names* and a count of the
    rest, so that a row for thousands of them is one line."""
    shown = ", ".join(names[:NAMES_SHOWN])
    rest = len(names) - NAMES_SHOWN
    return f"{shown} and {rest} more" if rest > 0 else shown


#: How many characters of a name a row shows.
_NAME_SHOWN = 40


def shown_name(name: str) -> str:
    """*name* as a row shows it: its first characters, on one line."""
    name = " ".join(name.split()) or "with no name"
    return name if len(name) <= _NAME_SHOWN else name[: _NAME_SHOWN - 1] + "…"


#: The modes of a port the tree holds
#: (``CanonicalInterface.switchport_mode``): access and trunk, a Q-in-Q
#: port (``dot1q-tunnel``, whose access VLAN is its outer VLAN) and a
#: port that negotiates whether it is a trunk (``dynamic auto``,
#: ``dynamic desirable``).  A port in another mode (``private-vlan
#: host``, ``fex-fabric``, ``tap``) needs lines the tree has no place
#: for, and is said in a row (:class:`ModesNotHeld`).
_MODES_THE_TREE_HOLDS = (
    "access", "trunk", "dot1q-tunnel", "dynamic auto", "dynamic desirable",
)

#: A mode every codec that writes a switchport has.
_ACCESS_OR_TRUNK = frozenset({"access", "trunk"})

#: The modes of the tree a codec's parser reads and its renderer
#: writes, where they are more than access and trunk: the platform
#: has the mode, with the same words (Cisco's ``switchport mode``
#: page for the Catalyst 9300 lists ``dot1q-tunnel`` and ``dynamic``;
#: the Nexus 9000 and EOS pages list ``dot1q-tunnel`` and no
#: ``dynamic``).  Every other codec writes a port in such a mode with
#: a review line (:func:`mode_not_written_review`), or declares the
#: mode ``unsupported`` in its matrix.
SWITCHPORT_MODES: dict[str, frozenset[str]] = {
    "cisco_iosxe_cli": frozenset(_MODES_THE_TREE_HOLDS),
    "cisco_nxos": _ACCESS_OR_TRUNK | {"dot1q-tunnel"},
    "arista_eos": _ACCESS_OR_TRUNK | {"dot1q-tunnel"},
}


def switchport_modes(codec: str) -> frozenset[str]:
    """The modes of the tree *codec* reads and writes
    (:data:`SWITCHPORT_MODES`; access and trunk for a codec not in it)."""
    return SWITCHPORT_MODES.get(codec, _ACCESS_OR_TRUNK)


def a_mode_read(codec: str, mode: str) -> str | None:
    """The mode the tree holds for a port of *codec* whose ``switchport
    mode`` line says *mode* (the text after ``switchport mode``), or
    ``None`` where the tree does not hold it for *codec*.

    ``access`` and ``trunk`` are read by their first word, as every
    parser read them before; any other mode by all its words, in lower
    case, one space apart.
    """
    words = mode.lower().split()
    if not words:
        return None
    if words[0] in _ACCESS_OR_TRUNK:
        return words[0]
    whole = " ".join(words)
    return whole if whole in switchport_modes(codec) else None


def a_vlan_interface_elsewhere(vlan_id: int, name: str, own: str, platform: str) -> str:
    """The words of the review line of a VLAN whose interface the output
    has under *name*, which *platform* reads as no VLAN interface; *own*
    is the platform's name for it.  The VLAN's addresses are written on
    *name*, once."""
    return (
        f"the interface of VLAN {vlan_id} is named {name} here, which {platform} "
        f"reads as no VLAN interface; it is {own} there, and the addresses "
        f"of the VLAN are under {name}"
    )


def a_mode_not_written(codec: str, mode: str | None) -> bool:
    """Whether a port in *mode* is in a mode the tree holds and
    *codec*'s renderer has no line for (:func:`mode_not_written_review`)."""
    return mode in _MODES_THE_TREE_HOLDS and mode not in switchport_modes(codec)


#: What a mode beyond access and trunk is, for a review line.
_A_MODE_IS = {
    "dot1q-tunnel": "a Q-in-Q port",
    "dynamic auto": "a port that negotiates whether it is a trunk",
    "dynamic desirable": "a port that negotiates whether it is a trunk",
}


def mode_not_written_review(
    platform: str, iface: Any, name: str = "", where: str = "",
) -> str:
    """The words of the review line of a port in a mode the tree holds
    and the target has no line for (:func:`a_mode_not_written`), said
    as a warning of the job (:func:`.._said.review`): the job is held.

    The port is written in no mode, and its access VLAN -- a Q-in-Q
    port's outer VLAN -- is not written: every renderer writes it
    under an access port alone.

    Args:
        platform: The target, as the line names it (``AOS-CX``).
        iface: The port.
        name: Its name in the output, where that is not ``iface.name``.
        where: What the line is in, for the warning; ``interface
            <name>`` if not given.
    """
    name = name or iface.name
    mode = iface.switchport_mode
    vlan = iface.access_vlan
    outer = f", outer VLAN {vlan}" if mode == "dot1q-tunnel" and vlan is not None else ""
    access = "" if vlan is None else f", and VLAN {vlan} is not written for it"
    return review(
        f"{name} is in switchport mode {mode} in the source "
        f"({_A_MODE_IS[mode]}{outer}), which this {platform} output has "
        f"no line for: the port is written in no mode{access}; check what "
        "it is to carry",
        where or f"interface {name}",
    )


def link_local_length_reviews(platform: str, iface: Any) -> list[str]:
    """The words of a review line for each link-local IPv6 address of
    *iface* whose prefix length the output does not have, said as a
    warning of the job (:func:`.._said.review`): the job is held.

    NX-OS, IOS XR and AOS-S take a link-local address with no prefix
    length.  Of 64 nothing is said: it is the length such an address
    has (HPE gives it as always 64 bits), and what the parsers of the
    three put for it.

    Args:
        platform: The target, as the line names it (``NX-OS``).
        iface: The interface.
    """
    return [
        review(
            f"the source gives the link-local address {addr.ip} a prefix "
            f"length of {addr.prefix_length}, and {platform} takes none on "
            f"one: it is written without",
            f"interface {iface.name}",
        )
        for addr in iface.ipv6_addresses
        if addr.scope == "link-local" and addr.prefix_length != 64
    ]


#: A mode a row names: a word or two of letters, digits and hyphens.
#: Any other text after ``switchport mode`` is named "(a mode)", and
#: nothing of it is quoted.
_A_MODE_RE = re.compile(r"[a-z][a-z0-9-]{0,31}(?: [a-z][a-z0-9-]{0,31})?")


class ModesNotHeld:
    """The ports whose ``switchport mode`` line states a mode the tree
    does not hold, for one row of ``dropped_tier3_sections``.

    The tree holds a port's mode as ``access`` or ``trunk``, and as
    ``dot1q-tunnel`` or ``dynamic auto|desirable`` where the parser's
    platform has them (:func:`a_mode_read`).  A port in another mode
    (``private-vlan host``, ``fex-fabric``, ``tap`` and the like) was
    translated, up to 0.8.2, in no mode and on most targets in no VLAN
    (IOS-XE, NX-OS), or as an access port (EOS), in a job that said
    nothing of it.  The
    parser tells this record each mode line, and the row names the
    ports and their modes (a few named, the rest counted): one row
    however many ports.  The mode line met last on a port stands, as
    it does on the device.

    Args:
        written_as: What the parser makes of such a port, for the row
            (it is the end of the row's sentence).
        codec: The parser's codec, for the modes the tree holds of its
            platform (:func:`a_mode_read`); access and trunk alone if
            not given.
    """

    def __init__(self, written_as: str, codec: str = "") -> None:
        self._written_as = written_as
        self._codec = codec
        self._mode: dict[str, str] = {}
        self._routed: list[str] = []

    def routed(self, ports: Sequence[str]) -> None:
        """*ports* are routed, and their switchport lines were set
        aside (:meth:`TrunksByName.settle`): the mode of one is not
        said to be lost, since the port does not act on it, and
        :meth:`rows` names the ports instead."""
        for port in ports:
            self._mode.pop(port, None)
        self._routed.extend(ports)

    def held(self, port: str) -> None:
        """A mode line of *port* states a mode the tree holds."""
        self._mode.pop(port, None)

    def not_held(self, port: str, mode: str) -> None:
        """A mode line of *port* states *mode* (the text after
        ``switchport mode``), which the tree does not hold."""
        words = " ".join(mode.lower().split()[:2])
        self._mode[port] = words if _A_MODE_RE.fullmatch(words) else "(a mode)"

    def mode_line(self, port: str, mode: str) -> None:
        """A mode line of *port* that states *mode*, read as the
        IOS-XE CLI and NX-OS parsers read it (:func:`a_mode_read`)."""
        if a_mode_read(self._codec, mode) is not None:
            self.held(port)
        else:
            self.not_held(port, mode)

    def rows(self) -> list[str]:
        """The row, if a port is in a mode the tree does not hold,
        and those of the routed ports that keep switchport lines."""
        kept_lines = rows_of_kept_switchport_lines(self._routed)
        if not self._mode:
            return kept_lines
        named = [f"{port} {mode}" for port, mode in self._mode.items()]
        modes = switchport_modes(self._codec)
        held = [mode for mode in _MODES_THE_TREE_HOLDS if mode in modes]
        return [
            f"switchport mode: {len(named)} port(s) ({a_few_named(named)}) "
            "in a mode the tree does not hold (it holds "
            f"{', '.join(held[:-1])} and {held[-1]}): the mode is not "
            f"translated; {self._written_as}",
            *kept_lines,
        ]


def rows_of_kept_switchport_lines(ports: Iterable[str]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for *ports*, each a
    routed port that keeps switchport lines (:meth:`TrunksByName.settle`):
    one row a port, however many lines, naming no VLAN of theirs.  The
    source does not act on the lines, so no row holds the job."""
    return left_out_rows(
        (("routed-port", ("interface", port, "switchport")) for port in ports),
        rest="routed-port",
    )


#: The kind of left-out row (``_tier3_detection.left_out_rows``) for
#: a sub-interface that states no tag where such a one passes no
#: traffic.
_UNTAGGED = "untagged"


def _states_an_encapsulation(statement: str) -> bool:
    """Whether *statement* is an ``encapsulation`` line of any form."""
    return statement.split(None, 1)[0].lower() == "encapsulation"


@dataclass
class _TagStanza:
    """One ``interface`` stanza as :func:`without_unread_tags` sees it.

    Attributes:
        lines: Its lines, the header first; or lines of no stanza.
        name: The interface the header opens; ``""`` for no stanza.
        needs_a_tag: Whether that interface passes no traffic without one.
        depth: The indent of its first body line.
        unread: Its first tag statement that is not read whole.
        stated: Whether it has an ``encapsulation`` line of its own.
    """

    lines: list[str]
    name: str = ""
    needs_a_tag: bool = False
    depth: int | None = None
    unread: str = ""
    stated: bool = False


def _tag_stanza(header: str, needs_a_tag: Callable[[str], bool] | None) -> _TagStanza:
    """The stanza an ``interface`` *header* line opens."""
    words = header.split()
    if len(words) < 2:
        return _TagStanza([header])
    name = spaced_port_name(words[1], words[2] if len(words) > 2 else None)
    return _TagStanza([header], name, needs_a_tag is not None and needs_a_tag(name))


def _on_a_line_of(
    stanza: _TagStanza,
    line: str,
    is_tag_statement: Callable[[str], bool],
    tags_of: Callable[[str], Tags | None],
) -> None:
    """Note what *line* of *stanza* says of its tags."""
    statement = line.strip()
    if stanza.unread or not statement:
        return
    width = len(line) - len(line.lstrip())
    if stanza.depth is None:
        stanza.depth = width
    if width != stanza.depth:
        return
    if is_tag_statement(statement):
        stanza.stated = True
        if tags_of(statement) is None:
            stanza.unread = statement
    elif _states_an_encapsulation(statement):
        stanza.stated = True
        if stanza.needs_a_tag:
            stanza.unread = statement


def without_unread_tags(
    raw: str,
    is_tag_statement: Callable[[str], bool],
    tags_of: Callable[[str], Tags | None],
    needs_a_tag: Callable[[str], bool] | None = None,
) -> tuple[str, list[str]]:
    """*raw* without each ``interface`` stanza whose tag statement is
    not read whole, and a row for each.

    A tag statement is read whole or not at all.  The readers took the
    first id of one (``encapsulation dot1Q 2234 second-dot1q 15`` was
    VLAN 2234, and so were the five other units of a committed capture
    on that outer tag), and an inner tag that is a range, a list or
    ``any`` has no form in the tree.  So a stanza whose own tag
    statement *tags_of* cannot read is taken out before any reader sees
    it -- its addresses and its VRF with it, since a sub-interface
    written with fewer tags than it matches is another sub-interface --
    and :func:`unread_tags_row` says which.

    Where *needs_a_tag* names the sub-interface, an ``encapsulation``
    line of its own that is not a tag statement is one too, and is not
    read whole: what it matches is not the one tag, or the pair, the
    tree can hold (IOS XR ``encapsulation untagged``, the frames that
    carry no tag; ``encapsulation default``, every frame no other
    sub-interface takes).  Kept, the sub-interface was one of no tag on
    every target, and VyOS wrote its number as the tag.  A port's own
    ``encapsulation`` (a serial line's ``ppp``) is not asked about.

    And where *needs_a_tag* is given, without each stanza of a
    sub-interface it names that states no tag at all: no tag statement
    and no other ``encapsulation`` line among its own lines.  On such
    a platform a sub-interface passes no traffic until it has a tag, so
    the stanza is one the device holds and does not run, and its row is
    a left-out row (``untagged: interface <name> (...)``, from
    ``_tier3_detection.left_out_rows``): bounded, and not taken for a
    sign that the text was read.  Kept, it was a sub-interface of no tag
    on every target, and a target that names a sub-interface by its tag
    (VyOS ``vif``) wrote its number as the tag.

    A stanza ends where :func:`without_keyword_or_range_stanzas` ends one.  Its
    own lines are at the indent of its first body line; a line indented
    deeper is a submode's (an IOS-XE ``service instance`` has an
    ``encapsulation`` of its own) and is not the stanza's statement.

    A device takes the lines of a sub-interface together, whichever
    stanza they are in, so what is said of a stanza above is asked of
    all the stanzas of its interface's name, in any order: one that says
    ``shutdown`` alone is kept where another states the tag, and goes
    with one whose statement is not read whole.

    Args:
        raw: The config text.
        is_tag_statement: Whether a line, white space at its ends apart,
            is a tag statement of the platform.
        tags_of: Its tags, read whole, or ``None``.
        needs_a_tag: Whether the interface a header line opens, its
            name as :func:`spaced_port_name` reads it, is a
            sub-interface that passes no traffic without a tag.  When
            ``None`` no stanza is taken out for stating none.

    Returns:
        ``(text, rows)``: *raw* itself when no stanza is taken out; the
        left-out rows come first.
    """
    parts: list[_TagStanza] = []
    here: _TagStanza | None = None
    stated: set[str] = set()
    unread: set[str] = set()
    for line in ticked(raw.splitlines(keepends=True)):
        if here is not None and line[:1].isspace():
            here.lines.append(line)
            _on_a_line_of(here, line, is_tag_statement, tags_of)
            if here.stated:
                stated.add(here.name.lower())
            if here.unread:
                unread.add(here.name.lower())
            continue
        here = _tag_stanza(line, needs_a_tag) if _HEADER_WORD_RE.match(line) else None
        parts.append(here or _TagStanza([line]))

    kept: list[str] = []
    rows: list[str] = []
    held: list[tuple[str, list[str]]] = []
    for part in ticked(parts):
        name = part.name.lower()
        if part.unread:
            rows.append(unread_tags_row(part.lines[0], part.unread))
        elif name and name in unread:
            continue
        elif part.needs_a_tag and name not in stated:
            held.append((_UNTAGGED, ["interface", part.name]))
        else:
            kept.extend(part.lines)
    if not rows and not held:
        return raw, []
    return "".join(kept), [*left_out_rows(held, rest=_UNTAGGED), *rows]


def no_trap_community(comment: str, line: str) -> str:
    """The line a renderer writes for an SNMP trap host when the tree
    holds no community.

    A host line names the community its traps are sent with, a
    "password-like community string" in Cisco's words, and the tree
    sends every trap host the source's first community
    (``CanonicalSNMP.trap_community``): none when the source sends its
    traps as SNMPv3 (an OS10 ``traps version 3 priv <user>`` host),
    names the community on the host line alone, or restricts every
    community it states, so that none is read.  Up to
    0.7.7 the EOS, IOS-XE CLI, NX-OS and OS10 renderers wrote
    ``public`` in its place under a review line, AOS-S wrote it with
    none, and FortiOS made a ``public`` community record for the host
    -- a record whose ``query-v1-status`` and ``query-v2c-status``
    are ``enable`` by default, so that the host could query the
    device with it.  Cisco documents IOS releases that insert a host
    line's undefined community as an ``snmp-server community`` of
    its own.  A community is a credential, and ``public`` the one
    every scanner tries first: none is invented, and the host is this
    line, for the operator to finish.

    Args:
        comment: The target's comment marker, with the white space
            before it (``!``, ``;``, ``#``).
        line: The target's words for the host, without a community
            (``snmp-server host 192.0.2.20``).

    Returns:
        ``<comment> <line> -- review: ...``, a comment on the target.
    """
    return f"{comment} " + no_trap_community_said(line)


def no_trap_community_said(line: str) -> str:
    """What :func:`no_trap_community` says, with no comment marker: for
    a target whose comment closes as well as opens (VyOS's ``/* */``).

    Args:
        line: The target's words for the host, without a community.

    Returns:
        ``<line> -- review: ...``.
    """
    return review_line(
        line,
        "no SNMP community of this trap host is known, and none is "
        "invented; give it the community its traps are sent with, or a "
        "v3 user",
    )


#: The words of a Cisco-style host line, after its address, that come
#: before its community: ``[vrf <vrf>] [informs | traps] [version {1 |
#: 2c}]`` (IOS-XE, ``snmp-server host``; EOS, NX-OS and OS10 print the
#: same order).  Each with how many words it takes.
_BEFORE_THE_COMMUNITY = {"vrf": 2, "informs": 1, "traps": 1, "version": 2}

#: Words that, where the community goes, say the line names none: what
#: follows a community (``udp-port``), or an NX-OS line that states a
#: host's VRF or source interface, which the parsers leave to a row.
_NOT_A_COMMUNITY = frozenset({
    "udp-port", "use-vrf", "filter-vrf", "source-interface",
})


#: The security levels of an SNMPv3 host line, as the line and the tree
#: write them: ``noauth`` (noAuthNoPriv), ``auth`` (authNoPriv) and
#: ``priv`` (authPriv).
V3_HOST_LEVELS = ("noauth", "auth", "priv")

#: The words of a Cisco-style host line that name the VRF its
#: notifications are sent in: ``vrf <name>`` (IOS-XE, EOS) and NX-OS's
#: ``use-vrf <name>``.
_THE_HOSTS_VRF = frozenset({"vrf", "use-vrf"})

#: The UDP port a host is sent notifications to where its line names
#: none (Cisco, ``snmp-server host``: "The default is 162").
TRAP_PORT = "162"


def _sent_elsewhere(words: Sequence[str], default_vrf: str | None) -> bool:
    """Whether a host line's *words* send its notifications somewhere the
    tree cannot hold: in a VRF other than the global table, to a UDP
    port other than :data:`TRAP_PORT`, or filtered by a VRF (NX-OS
    ``filter-vrf``: only notifications that occurred in it are sent).

    Args:
        words: The words of the line after the host's address.
        default_vrf: The name the platform gives its global table on
            such a line (``default``), or ``None`` where every VRF a line
            names is another.
    """
    for at, word in enumerate(words):
        low = word.lower()
        value = words[at + 1] if at + 1 < len(words) else ""
        if low in _THE_HOSTS_VRF and (
            default_vrf is None or value.lower() != default_vrf
        ):
            return True
        if low == "filter-vrf" or (low == "udp-port" and value != TRAP_PORT):
            return True
    return False


def host_line_sends_informs(rest: str) -> bool:
    """Whether a Cisco-style ``snmp-server host <address> <rest>``
    line sends its host informs: ``informs`` among the words that
    may come before what the host is sent with
    (:data:`_BEFORE_THE_COMMUNITY`).  ``traps``, or neither, sends
    traps (Cisco: "If no keyword is specified, traps are sent").

    Args:
        rest: The line after the host's address.
    """
    words = rest.split()
    at = 0
    while at < len(words):
        word = words[at].lower()
        if word == "informs":
            return True
        if word not in _BEFORE_THE_COMMUNITY:
            return False
        at += _BEFORE_THE_COMMUNITY[word]
    return False


def host_line_trap_host(
    address: str, rest: str, *, default_vrf: str | None = None,
) -> CanonicalSNMPTrapHost | None:
    """The trap host a Cisco-style ``snmp-server host <address> <rest>``
    line states, or ``None`` where the line is one this reader does not
    read, which is then a row of the parse.

    A host's VRF and port are not in the tree, which writes every host
    in the target's global table to port 162.  A line that names a VRF
    other than the global table (``vrf <name>``, ``use-vrf <name>``),
    filters by one (``filter-vrf``) or names a UDP port other than 162
    (``udp-port <n>``, anywhere on the line) is not read: read past
    them, such a host was written onto every target where its traps
    reach nothing, in a job that said nothing.  A v1/v2c line that
    sends its host informs (:func:`host_line_sends_informs`) is a host
    sent informs (``notification``); the tree held no kind up to
    0.8.2, and such a line was a trap host, then a row.  A ``version
    3`` line that sends informs is not read: an SNMPv3 inform is sent
    as a user of the receiver's engine, which the tree does not hold.

    The words that may come before what the host is sent with
    (:data:`_BEFORE_THE_COMMUNITY`) are passed over.  A line of
    ``version 1`` or ``version 2c``, or of no version, sends its traps
    with the first word after them, a community.  A line of ``version
    3`` names a security level and then a USER where the community goes
    (``... version 3 {noauth | auth | priv} <user>``: IOS-XE, NX-OS,
    EOS and OS10 print this order), and the host is sent SNMPv3
    notifications as that user.  A ``version 3`` line that does not
    state a level of :data:`V3_HOST_LEVELS` and then a user is not
    read: read as a v2c host, as it once was, it was sent the tree's
    first community.

    Args:
        address: The host's address.
        rest: The line after the host's address.
        default_vrf: The name the platform's host line gives the
            global table (``default`` on EOS and NX-OS), or ``None``
            where no vendor page read names it, so that every VRF a
            line names is another.

    Returns:
        The host: with its community, or ``""`` where the line names
        none (it ends first, or a keyword stands where the community
        goes); or with its v3 user and level.  ``None`` for a ``version
        3`` line not read (a v3 inform among them), and for a line
        that sends its notifications in another VRF or to another port.
    """
    from ..canonical.intent import CanonicalSNMPTrapHost  # lazy local import
    words = rest.split()
    if _sent_elsewhere(words, default_vrf):
        return None
    kind = "inform" if host_line_sends_informs(rest) else "trap"
    at = 0
    while at < len(words):
        word = words[at].lower()
        if word == "version" and words[at + 1:at + 2] == ["3"]:
            level = " ".join(words[at + 2:at + 3]).lower()
            user = " ".join(words[at + 3:at + 4])
            # An SNMPv3 inform is sent as a user of the receiver's
            # engine, which the tree does not hold.
            if kind == "inform" or level not in V3_HOST_LEVELS or not user or (
                user.lower() in _NOT_A_COMMUNITY
            ):
                return None
            return CanonicalSNMPTrapHost(
                address=address, v3_user=user, security_level=level,
                notification=kind,
            )
        if word in _BEFORE_THE_COMMUNITY:
            at += _BEFORE_THE_COMMUNITY[word]
            continue
        community = "" if word in _NOT_A_COMMUNITY else words[at]
        return CanonicalSNMPTrapHost(
            address=address, community=community, notification=kind,
        )
    return CanonicalSNMPTrapHost(address=address, notification=kind)


def v3_trap_host_words(host: CanonicalSNMPTrapHost) -> str:
    """The words a Cisco-style host line writes for a host sent SNMPv3
    notifications, after ``snmp-server host <address>`` and any
    ``traps``: ``version 3 <level> <user>``, the order IOS-XE, NX-OS,
    EOS and OS10 print (:func:`host_line_trap_host` reads it back).

    Args:
        host: The host; its ``v3_user`` is set.
    """
    return f"version 3 {host.security_level} {host.v3_user}"


def v3_trap_user_not_written(comment: str, line: str, user: str) -> str:
    """The line a renderer writes in place of a trap host sent SNMPv3
    notifications as a user the output does not hold.

    A v3 host line names its user, and is sent notifications with that
    user's keys: written beside no such user, it names a user the device
    does not have, and sends nothing a receiver can read.  The user is
    left out above (a key bound to the source device, a protocol the
    target has not), or is not in the tree (the source states it in a
    form the parser does not read, or not at all).  The host is this
    line, said in the job's warnings, for the operator to finish.

    Args:
        comment: The target's comment marker (``!``).
        line: The target's words for the host, without the user.
        user: The user, by name (a name, not a secret).

    Returns:
        ``<comment> <line> -- review: ...``, a comment on the target.
    """
    return f"{comment} " + review_line(line, v3_trap_user_why(user))


def v3_trap_user_why(user: str) -> str:
    """The words :func:`v3_trap_user_not_written` says after ``review:``,
    for a target that wraps its comment itself (VyOS's ``/* */``)."""
    return (
        f"this trap host is sent SNMPv3 notifications as the user {user}, "
        f"which is not written here (left out above, or not stated in a "
        f"form the source's parser reads); not written: create the user, "
        f"then the host, on the device"
    )


def inform_host_why(vendor: str) -> str:
    """What a target with no form for a host sent v1/v2c informs says
    for one after ``review:``, for a target whose comment cannot hold
    ``--`` (an XML comment) or wraps itself (VyOS's ``/* */``).

    An inform is acknowledged by the host, and the device sends it
    again until it is; written as a trap host, the receiver would be
    sent once and nothing would ask whether it had it, so the host is
    not written.

    Args:
        vendor: The target's name, as its pages give it.
    """
    return (
        f"this host is sent informs, which it acknowledges and the "
        f"device sends again until it does, and no {vendor} form for a "
        f"host sent v1/v2c informs is written by this codec; not "
        f"written as a trap host: re-create it on the device"
    )


def inform_host_not_written(comment: str, line: str, vendor: str) -> str:
    """The line a renderer with no form for a host sent informs writes
    in place of one (:func:`inform_host_why`).

    Args:
        comment: The target's comment marker (``#``).
        line: The target's words for the host.
        vendor: The target's name, as its pages give it.

    Returns:
        ``<comment> <line> -- review: ...``, a comment on the target.
    """
    return f"{comment} " + review_line(line, inform_host_why(vendor))


def v3_trap_host_why(user: str, level: str, vendor: str) -> str:
    """What a target that is not written an SNMPv3 trap host says for
    one after ``review:``: the host is sent SNMPv3 notifications as
    *user* at *level*, and the renderer has no form for it.  For a
    target whose comment cannot hold ``--`` (an XML comment).

    Args:
        user: The user, by name.
        level: Its security level (``noauth``, ``auth`` or ``priv``).
        vendor: The target's name, as its pages give it.
    """
    return (
        f"this trap host is sent SNMPv3 notifications as the user {user} "
        f"({level}), and no {vendor} form for an SNMPv3 trap host is "
        f"written by this codec; not written: re-create it on the device"
    )


#: Why a target cannot be given a trap host whose community is none of
#: the device's communities (``CanonicalSNMP.is_a_read_community``):
#: the form it has for the host makes the community one the device
#: answers queries with.
TRAP_ONLY_IOS = (
    "Cisco documents IOS releases that insert a host line's community "
    "that is not defined as an snmp-server community of its own"
)
TRAP_ONLY_RECORD = (
    "a FortiOS community record answers queries from its hosts"
)
TRAP_ONLY_ROUTEROS = (
    "RouterOS sends its traps with a community record "
    "(trap-community), which answers queries"
)

#: Why a target that has ONE community for its trap hosts cannot be
#: given a host the source sends another.
ONE_TRAP_COMMUNITY_ROUTEROS = (
    "RouterOS sends every trap host the one community its "
    "trap-community names"
)


def trap_only_community(comment: str, line: str, why: str) -> str:
    """The line a renderer writes for an SNMP trap host whose community
    is none of the device's communities, on a target whose form for the
    host would make it one.

    A host line's community is a string the device SENDS, and is often
    not one it answers queries with (a Junos trap group's name, a VyOS
    ``trap-target``'s ``community``, an IOS-XE host whose community is
    restricted by an ACL).  Up to 0.8.2 every host was sent the first
    community; with its own, a target that keeps a community per record
    (FortiOS, RouterOS), or that inserts a host line's unknown community
    as a community of its own (IOS), would let any host query the device
    with a string the source only sent.  The host is this line, for the
    operator to finish; the line names no community.

    Args:
        comment: The target's comment marker (``!``, ``#``).
        line: The target's words for the host, without a community.
        why: Why the target's form would answer queries (one of the
            ``TRAP_ONLY_*`` sentences).

    Returns:
        ``<comment> <line> -- review: ...``, a comment on the target.
    """
    return f"{comment} " + trap_only_community_said(line, why)


def trap_only_community_said(line: str, why: str) -> str:
    """What :func:`trap_only_community` says, with no comment marker:
    for a target whose comment is not a line (OPNsense's XML)."""
    return review_line(
        line,
        f"this trap host's SNMP community is none of the device's "
        f"communities, and {why}, so written it would answer queries the "
        f"source did not; not written: send its traps with one of the "
        f"device's communities, or as SNMPv3",
    )


def another_trap_community_said(line: str, why: str) -> str:
    """What a target that has ONE community for its trap hosts writes
    for a host the source sends another (RouterOS ``trap-community``),
    with no comment marker; the line names no community.

    Args:
        line: The target's words for the host, without a community.
        why: Why the target has one (one of the
            ``ONE_TRAP_COMMUNITY_*`` sentences).
    """
    return review_line(
        line,
        f"this trap host is sent its traps with another SNMP community "
        f"than the one written, and {why}; not written: send it that "
        f"community, or re-create the host on the device",
    )


#: Why a target holds ONE host line for an address: a later line for
#: the address replaces the earlier.  Cisco's IOS SNMP Support Command
#: Reference, ``snmp-server host``, Usage Guidelines: for the same host
#: and kind of notification, "each succeeding command overwrites the
#: previous command", and only the last is in effect.
ONE_HOST_LINE_IOS = (
    "Cisco's IOS command reference says a later snmp-server host line "
    "for the same host and kind of notification overwrites the earlier"
)


def second_host_line_said(line: str, why: str) -> str:
    """What a target that holds one host line for an address writes for
    a second host of that address sent another community, with no
    comment marker: the address is written with its first host's
    community, and this host is not written.

    A Cisco-style source can send one address its traps with two
    communities (two host lines; two Junos trap groups that list it).
    Written as two lines on a target where the second line replaces the
    first, the output says two hosts and the device keeps one -- the
    LAST.  Written once, it keeps the first, and this line says the
    rest.

    Args:
        line: The target's words for the host, without a community.
        why: Why the target holds one line for an address (one of the
            ``ONE_HOST_LINE_*`` sentences).
    """
    return review_line(
        line,
        f"the source sends this address its traps with another SNMP "
        f"community, or as another SNMPv3 user, as well, and {why}: the "
        f"address is written as its first host; not written: this host, "
        f"sent the other",
    )


def second_host_line_doubted(comment: str, line: str, vendor: str) -> str:
    """The line a renderer writes above a second host line for an
    address, sent its notifications another way (another community,
    another SNMPv3 user, or informs beside traps), on a target where
    no vendor page
    found says whether that line adds a receiver or replaces the first.

    A DOUBT, not a loss (``netcanon/migration/_said.py``): both lines
    are written, as the source holds them, and the line asks for a check
    on the device.  It makes no warning and does not hold the job.

    Args:
        comment: The target's comment marker (``!``).
        line: The target's words for the host, without a community.
        vendor: The target's name, as its pages give it.

    Returns:
        ``<comment> <line> -- review: ...``, a comment on the target.
    """
    return (
        f"{comment} {line} -- review: the source sends this address "
        f"notifications another way as well (with another SNMP "
        f"community, as another SNMPv3 user, or as informs beside "
        f"traps), and no {vendor} page "
        f"found says whether a second host line for one address adds a "
        f"receiver or replaces the first; each is written as the source "
        f"holds it, check it on the device"
    )


#: Why a community a config states is not read: what restricts it.
RESTRICTED = "restricted"


def community_access(
    words: Sequence[str],
    read_only: frozenset[str],
    read_write: frozenset[str],
) -> tuple[bool | None, str]:
    """What the words after a community's string on its line say of it,
    for :meth:`Communities.state`.

    Args:
        words: The words of the line after the community string.
        read_only: The platform's words for read-only access, each a
            phrase in lower case (``ro``, ``group network-operator``).
        read_write: Its words for read-write access.

    Returns:
        ``(access, why)``: ``(None, "")`` where the line says nothing
        after the string, the access where the words are exactly one of
        the phrases, and ``(None, RESTRICTED)`` where they are anything
        else -- an ACL, a view, a word this reader does not know, which
        is never taken for nothing.
    """
    if not words:
        return None, ""
    said = " ".join(words).lower()
    if said in read_write:
        return True, ""
    if said in read_only:
        return False, ""
    return None, RESTRICTED


#: The words of a community's or a user's line that are followed by the
#: name of what restricts it, each as a platform writes it.
_HELD_BY = frozenset({
    "view", "ipv4", "ipv6", "acl", "access-list", "client-list-name",
    "use-acl", "use-ipv4acl", "use-ipv6acl",
})

#: The words of such a line that restrict nothing: the access, and the
#: owner IOS XR writes after it.
_NAMES_NO_LIST = frozenset({"ro", "rw", "sdrowner", "systemowner"})


def held_by(words: Sequence[str]) -> str:
    """What restricts an SNMP community or user, as its line writes it:
    ``view OPS ipv6 ADMINS6 10``, for a row that must not hold the
    community string or the user's name.

    A line is read whole or not at all.  A name stands behind the word
    that says what it is (:data:`_HELD_BY`), or last on the line, where
    it is a number or comes after the access.  With anything else, or a
    quote mark, which a string of several words has, the words may be
    part of a community string, and none is given.

    Args:
        words: The words of the line after the community string or the
            user's name.

    Returns:
        The restriction, or ``""``.
    """
    shown: list[str] = []
    after_the_access = False
    rest = iter(words)
    for word in rest:
        lowered = word.lower()
        if "\"" in word or "'" in word:
            return ""
        if lowered in _NAMES_NO_LIST:
            after_the_access = True
        elif lowered in _HELD_BY:
            name = next(rest, "")
            if not name or "\"" in name or "'" in name:
                return ""
            shown.append(f"{word} {name}")
        elif (after_the_access or word.isdigit()) and next(rest, None) is None:
            shown.append(word)
        else:
            return ""
    return " ".join(shown)


class _ClientsNotStated:
    """The type of :data:`CLIENTS_NOT_STATED`."""

    __slots__ = ()


#: What a statement of a community says of its list of clients where it
#: states none (``None`` is a statement: every host).
CLIENTS_NOT_STATED = _ClientsNotStated()


class Communities:
    """The SNMP v1/v2c communities a config states, gathered from the
    lines that state them, one record a community string.

    A platform states a community on one line or on several (NX-OS
    prints a community's ACL on a line of its own; a Junos or VyOS
    community is a block of statements; a RouterOS one is changed by a
    later ``set``), so a parser hands each statement here as it meets
    it, and the records are made after the last.  A statement says one
    of three things of its community:

    * its access -- read-write (``True``) or read-only (``False``).
      The last statement that states one decides, as a later command
      does on the device;
    * nothing of it (``None``): the community keeps what another
      statement says, or its platform's default (*default*);
    * that something restricts it -- an ACL, a MIB view, a list of
      clients -- or an access the tree has no word for (*why* names
      it).  The tree has no form for a restriction, and written
      without one a community is open to every host or every object,
      so the WHOLE community is left out, whichever statement said it,
      and counted in a row (:meth:`rows`), never shown.

    The one restriction the tree does hold is the list of networks a
    community is answered from (``CanonicalSNMPCommunity.clients``,
    :mod:`netcanon.migration._snmp_clients`): a parser that reads its
    platform's form of it whole states it as *clients*, and the last
    statement that states one decides, ``None`` (every host) included.

    Each statement is one dictionary lookup: a config of many
    communities costs a line each.
    """

    def __init__(self, default: bool | None) -> None:
        """Args:
            default: What a community none of whose statements states
                an access is on its platform: ``False`` (read-only)
                where the vendor says so, ``None`` where the platform
                requires the access and has no default (OS10): such a
                community is left out, as one the parser cannot read.
        """
        self._default = default
        self._access: dict[str, bool | None] = {}
        self._why: dict[str, str] = {}
        self._clients: dict[str, list[str] | None] = {}
        # What restricts the communities, as their lines write it.
        self._held_by: dict[str, None] = {}

    def state(
        self, community: str, access: bool | None = None, why: str = "",
        clients: list[str] | _ClientsNotStated | None = CLIENTS_NOT_STATED,
        by: str = "",
    ) -> None:
        """One statement of *community*: its *access* and *clients*, or
        *why* it is not read (``""``: nothing restricts it).

        Args:
            community: The community string.
            access: Read-write, read-only, or ``None`` (not stated).
            why: Why the community is not read, or ``""``.
            clients: The networks it is answered from, ``None`` for
                every host, or :data:`CLIENTS_NOT_STATED`.  A statement
                that does not pass it says nothing of the list.
            by: What restricts it, as its line writes it
                (:func:`held_by`), which the row names.
        """
        if by:
            self._held_by.setdefault(by)
        if community not in self._access:
            self._access[community] = None
        if why:
            self._why.setdefault(community, why)
            return
        if access is not None:
            self._access[community] = access
        if not isinstance(clients, _ClientsNotStated):
            self._clients[community] = clients

    def set_aside(self, why: str) -> None:
        """Leave out every community stated so far, for *why*: a
        statement of the whole agent that restricts each of them (VyOS
        ``service snmp vrf``).  A community left out already keeps the
        reason it was first left out for."""
        for community in self._access:
            self._why.setdefault(community, why)

    def read_only(self) -> int:
        """Every community stated so far reads and does not write,
        whatever its own line says: a statement of the whole agent
        (AOS-S ``snmpv3 restricted-access``).  Gives how many of those
        that are read had write access."""
        wrote = 0
        for community, access in self._access.items():
            wrote += access is True and community not in self._why
            self._access[community] = False
        return wrote

    def read(self) -> list[CanonicalSNMPCommunity]:
        """The communities that are read, in the order the config first
        states them."""
        from ..canonical.intent import CanonicalSNMPCommunity
        out = []
        for community, access in self._access.items():
            if community in self._why:
                continue
            if access is None:
                access = self._default
            if access is None:
                continue
            out.append(CanonicalSNMPCommunity(
                community=community, read_write=access,
                clients=self._clients.get(community),
            ))
        return out

    def rows(self, head: str) -> list[str]:
        """One row for each reason a community is left out, with how
        many, never which, and the names of the lists and views that
        restrict them.

        Args:
            head: Where the communities are, as the row begins
                (``snmp-server community``, ``/snmp community``).
        """
        by_reason: dict[str, int] = {}
        for community, access in self._access.items():
            why = self._why.get(community)
            if why is None and access is None and self._default is None:
                why = "no access stated, which the platform requires"
            if why is not None:
                by_reason[why] = by_reason.get(why, 0) + 1
        by = f" ({a_few_named(list(self._held_by))})" if self._held_by else ""
        return [
            f"{head}: {count} community(ies) "
            + (
                f"restricted to an ACL, a view or a list of clients{by}: the "
                "tree has no form for what restricts a community, and "
                "written without it the community would be open to more "
                "hosts or objects"
                if why == RESTRICTED else why
            )
            + "; not translated"
            for why, count in by_reason.items()
        ]


#: The words for the root of the MIB in a view's subtree (``iso``, and
#: its number with or without a dot before it).  A view whose subtrees
#: are each one of these, included, is every object; Junos writes such a
#: view ``oid .1 include`` (:mod:`.juniper_junos.snmp_notify`).
EVERY_OBJECT = frozenset({"iso", "1", ".1"})

#: The four numbers under ``iso`` (1), one level down: ISO/IEC 9834-1
#: gives it no others, so a view that includes each of them is every
#: object too.  OS10 is written such a view: its guide has the subtree
#: as a number in dotted form (``snmp-server view readview 1.3.6.5
#: excluded``) and shows no name there, so ``iso`` is not a word it is
#: known to take.
EVERY_OBJECT_IN_NUMBERS = ("1.0", "1.1", "1.2", "1.3")


class V3Groups:
    """The SNMPv3 groups and MIB views a config states, so that an
    SNMPv3 user whose group restricts what it may read, write or be
    sent is left out (:meth:`keep`).

    In the grammar IOS-XE, EOS and OS10 share (:func:`v3_groups_of`),
    ``snmp-server group <g> v3 <level> [read <v>] [write <v>] [notify
    <v>] ...`` (OS10 writes ``3`` for ``v3``) gives the users of
    ``<g>`` the views it names, and ``snmp-server view <v> <subtree>
    included | excluded`` says what a view holds.  Junos (``snmp v3
    vacm access``, ``snmp view``) and VyOS (``service snmp v3 group``,
    ``service snmp v3 view``) state the same in grammars of their own,
    which their parsers read into the same calls (:meth:`group`,
    :meth:`view`, and :meth:`other` and :meth:`unread_view` for what
    they do not read).  The tree holds a user's group by its name and
    nothing of the group: written without it, a user reads every object
    on a target that has no group (FortiOS, RouterOS, AOS-CX), and on
    the others is in a group the output does not declare.  So, as a
    community restricted to a view is
    (:class:`Communities`), a user whose group restricts it is left out
    and counted in a row, never shown -- and with it every trap host
    sent notifications as the user: a host line is a line that composes
    the user, and left behind it is a host the target is told to send
    as a user it does not have.

    A group restricts its users where one of its v3 lines names a view
    that is not every object -- a view whose subtrees are not the root
    (:data:`EVERY_OBJECT`, or all of :data:`EVERY_OBJECT_IN_NUMBERS`),
    included, one that excludes a subtree, or one the config does not
    define -- or says anything else of the group: an ACL
    (``access``), a context, a word this reader does not know, which is
    never taken for nothing.  So does a user's own line
    that names an ACL (``snmp-server user ... access <acl>`` on IOS-XE
    and OS10), which the parser says by the user's name.  A group that
    names no view gives its users the platform's default; the tree has
    no form for that either, and such a user is kept, as is a user whose
    group the config does not state.  A v1 or v2c line of a group is no
    v3 line.

    A user that is kept is given what its group grants
    (``group_access``), where that is a grant every target that declares
    a group can write: ``read`` for a group that reads a view of every
    object, ``read-write`` for one that writes it too.  A group is
    entries, one a security level (and on Junos a model), and a request
    meets the entry of the strongest level that is not stronger than
    its own, an entry of the user's model before one of ``any`` (RFC
    3415, 4); so the grant is that of the entry a request at the
    strongest level the user's keys give meets.  A target writes the
    group at that level: a request at a weaker level, which on the
    source may meet a weaker entry, meets none there, the narrower
    side.  A user that meets no entry of its group -- a group the config
    does not declare, or one with no entry at the user's level or a
    weaker one -- is given ``none``: RFC 3415 refuses such a request
    every object (``noAccessEntry``), and a target that declares groups
    writes the user into a group of which the output declares no entry
    it meets, which refuses it the same.  Nothing is given for an entry
    that names no read view (the user reads the platform's default view
    on IOS-XE, EOS and OS10, and nothing on Junos); a target writes such
    a user under a line that asks for a check.

    Each line is one dictionary lookup, and :meth:`keep` reads each
    view, each group and each user once.  (Asked of each user, whether
    its group restricts it walked every line of the group's views again:
    a config of many users in a group whose view has many lines cost the
    square of the two.)
    """

    def __init__(self) -> None:
        self._views: dict[str, list[tuple[str, bool]]] = {}
        #: Views whose line this reader could not read.
        self._unread_views: set[str] = set()
        #: The views each group's v3 lines name.
        self._named: dict[str, set[str]] = {}
        #: The groups a v3 line of which says something else of.
        self._other: set[str] = set()
        #: Each group's entries (an IOS-XE group line is one a level, a
        #: Junos access entry one a model and level): its level
        #: (``noauth``, ``auth``, ``priv``, or ``""`` where none is
        #: read), whether its model is the user's own (Junos ``usm``
        #: before ``any``), and what it names a view for (``read``,
        #: ``write``, ``notify``).
        self._entries: dict[str, dict[str, _V3Entry]] = {}

    def view(self, name: str, words: Sequence[str]) -> None:
        """One ``snmp-server view`` line: *name* and the *words* after it
        (the subtree, then ``included`` or ``excluded``)."""
        if len(words) == 2 and words[1].lower() in ("included", "excluded"):
            self._views.setdefault(name, []).append(
                (words[0].lower(), words[1].lower() == "included"),
            )
        else:
            self._unread_views.add(name)

    def group(
        self, name: str, words: Sequence[str], *,
        entry: str = "", level: str = "", own_model: bool = False,
    ) -> None:
        """One v3 ``snmp-server group`` line: *name* and the *words*
        after its level (``priv``, ``auth``, ``noauth``).

        Args:
            name: The group.
            words: Pairs of a kind (``read``, ``write``, ``notify``)
                and a view.
            entry: Which of the group's entries the line is of (its
                level, on IOS-XE; its model and level, on Junos).
            level: The entry's level: ``noauth``, ``auth``, ``priv``,
                or ``""`` where the line states none.
            own_model: Whether the entry's model is the user's own
                (Junos ``usm``), met before one of ``any``.
        """
        named = self._named.setdefault(name, set())
        kinds = self.at_level(name, entry, level, own_model=own_model).kinds
        pairs = iter(words)
        for word in pairs:
            view = next(pairs, None)
            if word.lower() not in ("read", "write", "notify") or view is None:
                self._other.add(name)
                return
            named.add(view)
            kinds.add(word.lower())

    def at_level(
        self, group: str, entry: str, level: str, *, own_model: bool = False,
    ) -> _V3Entry:
        """The entry *entry* of *group*, made where it is new, with the
        *level* a grammar states, here or on a line of its own (VyOS
        ``seclevel``)."""
        held = self._entries.setdefault(group, {}).setdefault(
            entry, _V3Entry(own_model=own_model),
        )
        if level:
            held.level = level
        return held

    def writes(self, group: str) -> None:
        """*group* writes the views it reads (VyOS ``mode rw``)."""
        self.at_level(group, "", "").kinds.add("write")

    def _access(self, group: str, user: CanonicalSNMPv3User) -> str:
        """What *group* grants *user*, as the tree writes it: ``read``,
        ``read-write``, ``none`` where the user meets no entry of the
        group, or ``""`` (:class:`V3Groups`)."""
        strongest = _V3_LEVEL_RANK[v3_user_level(user)]
        met: _V3Entry | None = None
        for held in self._entries.get(group, {}).values():
            # A level the reader does not know is met by no request.
            rank = _V3_LEVEL_RANK.get(held.level, 3) if held.level else 0
            if rank <= strongest and (
                met is None or (rank, held.own_model) > (met.rank, met.own_model)
            ):
                met = held
        if met is None:
            return V3_NO_ACCESS
        if "read" not in met.kinds:
            return ""
        return "read-write" if "write" in met.kinds else "read"

    def other(self, group: str) -> None:
        """A statement of *group* that this reader does not read, or
        that binds the group to something the tree has no form for (a
        context): the group restricts its users."""
        self._other.add(group)

    def unread_view(self, name: str) -> None:
        """A statement of the view *name* that this reader does not
        read: the view is not taken for every object."""
        self._unread_views.add(name)

    def _every_object(self, view: str) -> bool:
        """Whether *view* holds every object: it is defined, read, and
        its subtrees are the root (:data:`EVERY_OBJECT`) or the four
        numbers under it, all of them, each included."""
        entries = self._views.get(view)
        if not entries or view in self._unread_views:
            return False
        if not all(included for _subtree, included in entries):
            return False
        subtrees = {subtree for subtree, _included in entries}
        numbers = {subtree.removeprefix(".") for subtree in subtrees - EVERY_OBJECT}
        arcs = set(EVERY_OBJECT_IN_NUMBERS)
        return numbers <= arcs and (not subtrees.isdisjoint(EVERY_OBJECT) or numbers == arcs)

    def _restricting(self) -> set[str]:
        """The groups that restrict what their users may read, write
        or be sent: each view is read once, and each group's views."""
        whole = {view for view in ticked(self._views) if self._every_object(view)}
        return self._other | {
            group for group, views in ticked(self._named.items()) if not views <= whole
        }

    def keep(
        self, snmp: CanonicalSNMP, head: str,
        restricted_by_line: Collection[str] = frozenset(),
    ) -> list[str]:
        """Take out of *snmp*, in place, the users whose group restricts
        them or whose own line does, and every trap host sent as one of
        them; return a row that counts those, never names them.

        Args:
            snmp: The SNMP record the parser made.
            head: Where the users are, as the row begins
                (``snmp-server user``).
            restricted_by_line: The names of the users whose own line
                names an ACL.

        Returns:
            The row, or none where nothing was left out.
        """
        restricting = self._restricting()
        left = {
            user.name for user in ticked(snmp.v3_users)
            if user.group in restricting or user.name in restricted_by_line
        }
        for user in ticked(snmp.v3_users):
            if user.name not in left:
                user.group_access = self._access(user.group, user)
        if not left:
            return []
        users = len(snmp.v3_users)
        snmp.v3_users = [user for user in snmp.v3_users if user.name not in left]
        hosts = len(snmp.trap_hosts)
        snmp.trap_hosts = [
            host for host in ticked(snmp.trap_hosts) if host.v3_user not in left
        ]
        return [
            f"{head}: {users - len(snmp.v3_users)} SNMPv3 user(s) restricted "
            f"to a MIB view, an ACL or a context, by their group or their "
            f"own line, and {hosts - len(snmp.trap_hosts)} trap host(s) sent "
            f"notifications as one: the tree has no form for either "
            f"restriction, and written without it the user would read more "
            f"objects, or be in a group the target does not declare; not "
            f"translated"
        ]


#: The order of the SNMPv3 security levels, as :class:`V3Groups` keeps
#: them.
_V3_LEVEL_RANK = {"noauth": 0, "auth": 1, "priv": 2}


class _V3Entry:
    """One entry of an SNMPv3 group (:class:`V3Groups`): its level,
    whether its model is the user's own, and the kinds of view it
    names."""

    __slots__ = ("kinds", "level", "own_model")

    def __init__(self, *, own_model: bool = False) -> None:
        self.level = ""
        self.own_model = own_model
        self.kinds: set[str] = set()

    @property
    def rank(self) -> int:
        """Where the entry's level is in the order of levels."""
        return _V3_LEVEL_RANK.get(self.level, 3) if self.level else 0


#: The number at the end of a LAG's name, as the IOS-XE CLI, NX-OS,
#: IOS XR and AOS-CX renderers read it for a member's line
#: (``channel-group N``, ``bundle id N``, ``lag N``).
_ENDS_IN_ITS_NUMBER = re.compile(r"(?<!\d)\d+\s*$")


def a_member_line_is_written_for(lag_name: str) -> bool:
    """Whether a renderer that numbers a member's aggregate by the
    digits the LAG's name ends in writes one for *lag_name*: only
    where the name ends in digits.  A LAG whose name ends in none (a
    FortiOS ``red`` the port-name translator left as it was) has its
    members written into no aggregate, and a warning that says it is
    one is false (:meth:`CodecBase.aggregate_written_for`)."""
    return _ENDS_IN_ITS_NUMBER.search(lag_name or "") is not None


def v3_user_level(user: CanonicalSNMPv3User) -> str:
    """The strongest level *user*'s keys can give: ``priv``, ``auth``
    or ``noauth``."""
    if user.priv_protocol or user.priv_passphrase:
        return "priv"
    if user.auth_protocol or user.auth_passphrase:
        return "auth"
    return "noauth"


#: ``snmp-server group <g> v3 <level> <words>`` (IOS-XE, EOS; OS10
#: writes ``3``): the group, its level, then the words after it.  A v1
#: or v2c line is not matched.  Each reads one line (``[^\S\n]``, never
#: ``\s``).
_V3_GROUP_RE = re.compile(
    r"^snmp-server[^\S\n]+group[^\S\n]+(\S+)[^\S\n]+v?3[^\S\n]+(\S+)([^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)

#: ``snmp-server view <v> <subtree> included | excluded``: the view, and
#: the rest of its line.
_V3_VIEW_RE = re.compile(
    r"^snmp-server[^\S\n]+view[^\S\n]+(\S+)([^\n]*)",
    re.IGNORECASE | re.MULTILINE,
)


#: The name of the view a target that declares groups writes for a
#: group of every object (``group_access``).  Nothing else of the tree
#: names a view: a community restricted to one is not in it.
V3_EVERY_OBJECT_VIEW = "all-objects"


def v3_groups_declared(
    users: Iterable[CanonicalSNMPv3User],
    *,
    beside: Iterable[CanonicalSNMPv3User] | None = None,
    default: str = "",
) -> list[tuple[str, str, str]]:
    """The groups to declare for the users *users* a target writes,
    each ``(group, level, access)`` in the order first met: one for each
    group and level of a user whose group's grant the tree states
    (``group_access``), at the user's own level (:func:`v3_user_level`).

    A grammar keys a group by its level (IOS-XE, EOS, OS10, Junos), so
    a group whose users are at two levels is two entries.  The entry
    writes only where every user of it writes: two records that disagree
    are given the narrower grant.

    A user meets the strongest entry of its group at its own level or a
    weaker one (RFC 3415), so an entry is not declared at a level that a
    user of the group whose grant the tree does NOT state, or states as
    ``none``, would meet -- its own level or a weaker one: declared, it
    would grant that user what the source did not.  Such a user is
    counted in the group the target writes it into, which for a user
    with no group is the target's own default.

    Args:
        users: The users the target writes.
        beside: The users an entry is decided over -- those whose grant
            is not stated keep it from being declared, and those whose
            grant is stated are folded into it -- *users* where not
            given.  A renderer that checks each user against the
            declarations before it knows which it will write passes
            every user of the tree, to both calls, so that what it
            writes is what it checked against: an entry is declared
            only for a group and level of a user it writes, with the
            grant every user of the tree at that group and level allows.
        default: The group the target writes a user with no group into;
            ``""`` where it writes such a user into none.
    """
    users = list(users)
    pool = users if beside is None else list(beside)
    blank: dict[str, int] = {}
    for user in ticked(pool):
        group = user.group or default
        if group and not v3_grant_stated(user):
            rank = _V3_LEVEL_RANK.get(v3_user_level(user), 3)
            blank[group] = max(rank, blank.get(group, rank))

    def stated(user: CanonicalSNMPv3User) -> tuple[str, str] | None:
        if not user.group or not v3_grant_stated(user):
            return None
        key = (user.group, v3_user_level(user))
        if _V3_LEVEL_RANK.get(key[1], 3) <= blank.get(user.group, -1):
            return None
        return key

    grants: dict[tuple[str, str], str] = {}
    for user in ticked(pool):
        key = stated(user)
        if key is not None:
            held = grants.get(key)
            grants[key] = (
                user.group_access if held is None or held == user.group_access else "read"
            )
    declared: dict[tuple[str, str], str] = {}
    for user in ticked(users):
        key = stated(user)
        if key is not None and key in grants:
            declared[key] = grants[key]
    return [(group, level, access) for (group, level), access in declared.items()]


def v3_group_lines(
    users: Iterable[CanonicalSNMPv3User],
    version: str,
    *,
    beside: Iterable[CanonicalSNMPv3User] | None = None,
    default: str = "",
    every_object: Sequence[str] = ("iso",),
) -> list[str]:
    """``snmp-server view`` and ``snmp-server group`` lines that declare
    the groups of the users *users* a target writes
    (:func:`v3_groups_declared`), in the grammar IOS-XE, EOS and OS10
    share: a view of every object, read, and written where the group
    writes.

    Args:
        users: The users the target writes.
        version: The word for SNMPv3 on a group line: ``v3`` (IOS-XE,
            EOS) or ``3`` (OS10).
        beside: As :func:`v3_groups_declared`.
        default: As :func:`v3_groups_declared`.
        every_object: The subtrees the view includes, a line each, in
            the form the target takes: ``iso``, or on OS10
            :data:`EVERY_OBJECT_IN_NUMBERS`.

    Returns:
        The lines, the view first; none where no group is declared.
    """
    view = V3_EVERY_OBJECT_VIEW
    groups = [
        f"snmp-server group {group} {version} {level} read {view}"
        + (f" write {view}" if access == "read-write" else "")
        for group, level, access in v3_groups_declared(
            users, beside=beside, default=default,
        )
    ]
    if not groups:
        return []
    return [
        *(f"snmp-server view {view} {subtree} included" for subtree in every_object),
        *groups,
    ]


#: What a grant gives a user, as a sentence says it.
_V3_GRANT_WORDS = {
    "read": "read access to every object",
    "read-write": "read and write access to every object",
}

#: ``group_access`` of a user that meets no entry of its group: RFC
#: 3415 refuses such a request every object (``noAccessEntry``).
V3_NO_ACCESS = "none"


def v3_grant_stated(user: CanonicalSNMPv3User) -> bool:
    """Whether the tree states a grant of *user*'s group that a target
    declares an entry for: ``read`` or ``read-write``.  Not so for
    ``none``, the grant of nothing, for which no entry is declared, nor
    for ``""``, which states no grant."""
    return user.group_access in _V3_GRANT_WORDS


def v3_grant_met(
    user: CanonicalSNMPv3User, group: str, declared: Iterable[tuple[str, str, str]],
) -> str:
    """What *user*, written into the group *group*, meets among the
    entries *declared* (``(group, level, access)``, as
    :func:`v3_groups_declared` gives them): the grant of the strongest
    entry of its group at its own level or a weaker one, or ``""``
    where it meets none."""
    rank = _V3_LEVEL_RANK.get(v3_user_level(user), 3)
    met, best = "", -1
    for name, level, access in declared:
        held = _V3_LEVEL_RANK.get(level, 3)
        if name == group and best < held <= rank:
            met, best = access, held
    return met


def v3_group_not_declared(
    user: CanonicalSNMPv3User,
    group: str,
    target: str,
    *,
    as_the_source: bool = False,
    declared: Iterable[tuple[str, str, str]] | None = None,
    no_entry_is_no_access: bool = True,
) -> str | None:
    """The review line for a user a target writes into the group
    *group* where what it meets there is not what the source granted
    it, or ``None`` where it is: a user whose group's grant the tree
    does not state (``group_access``), written into a group the output
    does not declare for it; and a user whose grant is stated, where
    the output declares its group otherwise (:func:`v3_grant_met`).

    Args:
        user: The user written.
        group: The group the line writes it into.
        target: The target's name, as a sentence gives it.
        declared: The entries the target declares, as
            :func:`v3_groups_declared` gives them; where not given, a
            user whose grant is stated is taken to meet it.
        as_the_source: Whether the source is the target's own platform
            and its parser states no grant only where the user's group
            grants it nothing to read: Junos (no access entry the user
            meets, or one with no read view) and VyOS (a group the
            config does not state).  The user is then written as the
            source had it, and no line is written.  Not so where the
            parser also states none for a group whose entry names no
            read view, and the user reads the platform's default view
            (IOS-XE, EOS, OS10), nor for a role the config defines
            (NX-OS): the definition is not written.
        no_entry_is_no_access: Whether a user written into a group of
            which the output declares no entry it meets is refused every
            object, as RFC 3415 has it: a user whose group grants it
            nothing (``none``) is then written with no line.  ``False``
            for a target whose group is not a VACM group (NX-OS, whose
            group is a role).
    """
    grant = user.group_access
    if grant == V3_NO_ACCESS:
        # No entry such a user meets is declared
        # (:func:`v3_groups_declared`); what it meets is asked all the
        # same, since a user that met one would be granted it.
        met = "" if declared is None else v3_grant_met(user, group, declared)
        if no_entry_is_no_access and group and not met:
            return None
        return review_line(
            f"snmpv3 user {user.name}",
            "the source's group grants it no access (it meets no entry of "
            "the group), and "
            + (
                f"what this output declares of the group {group} grants it "
                f"{_V3_GRANT_WORDS[met]}"
                if met else
                f"{target} has no form written here that grants none"
            )
            + "; check what the user may read",
        )
    met = grant if declared is None else v3_grant_met(user, group, declared)
    if grant and met != grant:
        return review_line(
            f"snmpv3 user {user.name}",
            f"the source's group grants it {_V3_GRANT_WORDS[grant]}, and "
            + (
                f"what this output declares of the group {group} grants it "
                f"{_V3_GRANT_WORDS[met]}"
                if met else
                f"this output declares no entry of the group {group} it meets"
            )
            + f": another user of the group, granted less or with no grant "
            f"the tree can carry, shares the declaration; declare a group "
            f"of its own on {target} with what it may read",
        )
    # A user whose grant is not stated meets nothing the output
    # declares: no entry is declared at a level such a user meets
    # (:func:`v3_groups_declared`).
    if grant or as_the_source:
        return None
    return review_line(
        f"snmpv3 user {user.name}",
        f"it is written into the group {group}, which this output does "
        f"not declare: the source states no grant of its group that "
        f"the tree can carry (a group it does not declare, one whose "
        f"entry at the user's level names no read view, a role); "
        f"declare the group on {target} with what the user may read",
    )


def v3_groups_of(raw: str) -> V3Groups:
    """The SNMPv3 groups and MIB views *raw* states, in the grammar
    IOS-XE, EOS and OS10 share (:class:`V3Groups`)."""
    groups = V3Groups()
    for m in ticked(_V3_VIEW_RE.finditer(raw)):
        groups.view(m.group(1), m.group(2).split())
    for m in ticked(_V3_GROUP_RE.finditer(raw)):
        level = m.group(2).lower()
        groups.group(m.group(1), m.group(3).split(), entry=level, level=level)
    return groups


def no_vtep_source(indent: str, line: str, address: str = "", comment: str = "!") -> str:
    """The line a renderer writes where its VTEP's source interface
    would go, when no record of the tree states one.

    A source config that states the VTEP's source as an ADDRESS which
    is the first address of no one interface (AOS-CX, VyOS:
    :func:`vtep_source_by_its_address`) gives the tree an address and
    no interface: the line then gives the address, for the operator to
    find the interface that holds it.

    The tree holds no source when the source config states none (a
    VyOS ``vxlan`` interface with neither ``source-interface`` nor
    ``source-address``), when the operator's map dropped the
    interface it named, and when the overlay is L3 VNIs only, which
    have no record to hold one.  Up to 0.7.7 the EOS, IOS-XE CLI and
    NX-OS renderers wrote ``Loopback0`` / ``loopback0`` in its place:
    an interface nothing names, which the target may not have.  None
    is written now, and this line says so where the source line
    would be.  Junos wrote no ``vtep-source-interface`` line and said
    nothing up to 0.8.2; it writes this line too.

    Args:
        indent: The white space of the stanza's own lines.
        line: The target's words for the source line, without a
            value (``vxlan source-interface``, ``source-interface``).
        address: The VTEP's source address, where the tree has one
            (:func:`vtep_source_address_of`).
        comment: The target's comment marker (``#`` on Junos).

    Returns:
        ``<indent><comment> <line> -- review: ...``, a comment on the
        target.
    """
    return f"{indent}{comment} " + review_line(line, _no_vtep_source_why(address))


def _no_vtep_source_why(address: str) -> str:
    if address:
        return (
            f"the source's VTEP sends from {address}, which is the first "
            "address of no interface of the source config (or of more than "
            "one), so no source interface is written; give it the "
            "interface that holds that address"
        )
    return (
        "no source interface of this VTEP is known, so none is written; "
        "give it one"
    )


def vtep_source_address_of(vxlans: Sequence[Any]) -> str:
    """The VTEP's source address: the first record's that states one."""
    return next((v.source_address for v in vxlans if v.source_address), "")


def _first_address(iface: Any, family: int) -> str:
    """*iface*'s first address of *family* (4 or 6) that is not a
    secondary one, or ``""``."""
    held = iface.ipv4_addresses if family == 4 else iface.ipv6_addresses
    return next((a.ip for a in held if not a.is_secondary), "")


def vtep_source_by_its_interface(intent: Any) -> None:
    """Give each VTEP record the address its source interface sends
    from, where the config states the source as an INTERFACE.

    EOS (``vxlan source-interface``), NX-OS and IOS-XE (``nve``
    ``source-interface``) and Junos (``vtep-source-interface``) send a
    VTEP's packets from that interface's first address.  The record
    keeps the name, and ``source_address`` is that address, where the
    tree has the interface and it has one: a target that states the
    source as an address (AOS-CX, VyOS) writes it, and a config of
    either kind gives the same tree.  A record that states an address
    already keeps it.  Junos names the unit (``lo0.0``), whose unit 0
    is the device's record (``lo0``).

    Args:
        intent: The finished tree; its ``vxlan_vnis`` are changed in
            place.
    """
    wanted = [
        r for r in intent.vxlan_vnis
        if r.source_interface and not r.source_address
    ]
    if not wanted:
        return
    by_name = {i.name.casefold(): i for i in ticked(intent.interfaces)}
    for record in ticked(wanted):
        name = record.source_interface.casefold()
        iface = by_name.get(name)
        if iface is None and name.endswith(".0"):
            iface = by_name.get(name[:-2])
        if iface is not None:
            record.source_address = (
                _first_address(iface, 4) or _first_address(iface, 6)
            )


def vtep_source_by_its_address(intent: Any) -> None:
    """Give each VTEP record the interface its source address is the
    first address of, where the config states the source as an
    ADDRESS (AOS-CX ``source ip``, VyOS ``source-address``).

    A target that states the source as an interface (EOS, NX-OS,
    IOS-XE, Junos) sends from that interface's first address, so the
    interface is named only where the address is the FIRST address of
    exactly one interface: an address that is a secondary one, or is
    held by none or by more than one, names none, and such a target
    writes a review line where the source line would be
    (:func:`no_vtep_source`).  The address stays in
    ``source_address`` either way, for a target that states an
    address.  Up to 0.8.2 the address was put in ``source_interface``,
    and those four targets wrote it where an interface name goes.

    Args:
        intent: The finished tree; its ``vxlan_vnis`` are changed in
            place.
    """
    wanted = {
        _one_spelling(r.source_address) for r in ticked(intent.vxlan_vnis)
        if r.source_address and not r.source_interface
    }
    if not wanted:
        return
    holders: dict[str, list[str]] = {address: [] for address in wanted}
    for iface in ticked(intent.interfaces):
        for family in (4, 6):
            first = _one_spelling(_first_address(iface, family))
            if first in holders:
                holders[first].append(iface.name)
    for record in ticked(intent.vxlan_vnis):
        named = holders.get(_one_spelling(record.source_address), [])
        if not record.source_interface and len(named) == 1:
            record.source_interface = named[0]


def _one_spelling(address: str) -> str:
    """*address* as :mod:`ipaddress` writes it (an IPv6 address has
    many spellings), or as it stands where it is not one."""
    try:
        return ipaddress.ip_address(address).compressed
    except ValueError:
        return address


def vni_vlan_not_stated(record: Any) -> str:
    """Why the VLAN a VNI *record* is written with is not the source's,
    said as a review (:func:`netcanon.migration._said.review`), or "".

    VyOS binds a VNI of a ``vxlan`` device that has one to a bridge and
    states no VLAN for it, and its parser gives the VNI an id derived
    from the VNI, since the tree's field is required, and marks the
    record (``vlan_derived``).  Written onto another platform as the
    VNI's VLAN, that id is one the operator never wrote: a renderer
    that writes it calls this, and writes what it returns on a review
    line.  A VyOS single VXLAN device's map states its VLANs, and is
    not said.

    Args:
        record: The VNI's record (:class:`CanonicalVxlan`).

    Returns:
        The words of the review line, or "" where the source states the
        VNI's VLAN.
    """
    if not getattr(record, "vlan_derived", False):
        return ""
    return review(
        f"VNI {record.vni}: the source states no VLAN for it (VyOS binds a "
        f"VNI to a bridge); it is written with VLAN {record.vlan_id}, an id "
        "derived from the VNI, which the source does not have"
    )


def replication_not_known(record: Any) -> str:
    """Why how a VNI *record* replicates broadcast is not written, said as
    a review.

    A record with no group and no flood list is head-end replication,
    but for one its parser marked (``_replication_unknown``): the source
    gives the VNI no way, or gives it in a form the parser does not read.

    Args:
        record: The VNI's record (:class:`CanonicalVxlan`), marked.

    Returns:
        The words of the review line.
    """
    said = (
        "a line of the source that says how VNIs replicate broadcast is in a "
        "form that is not read"
        if record._replication_unknown == "not read"
        else "the source does not say how it replicates broadcast"
    )
    return review(
        f"VNI {record.vni}: {said}, so no way is written: give it a multicast "
        "group or ingress replication by hand",
        "interface nve1",
    )


def replication_of_an_l3_vni(record: Any) -> str:
    """Why the multicast group or the peers of *record*, whose VNI is a
    VRF's L3 VNI, are not written, said as a review; or "".

    Cisco binds an L3 VNI to its VRF on the ``member vni`` line, which
    then has no way to replicate a VLAN's broadcast: the VLAN the VNI is
    on is the L3 VNI's own.  A source that gives such a VNI one states
    two things of one number.

    Args:
        record: The VNI's record (:class:`CanonicalVxlan`).

    Returns:
        The words of the review line, or "" where the record has neither.
    """
    if not (record.mcast_group or record.flood_list):
        return ""
    return review(
        f"VNI {record.vni} is a VRF's L3 VNI, and is written as that alone: how "
        f"the source has it replicate the broadcast of VLAN {record.vlan_id} is "
        "not written",
        "interface nve1",
    )
