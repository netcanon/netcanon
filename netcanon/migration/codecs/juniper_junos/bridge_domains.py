"""The bridge domains of a Junos config, which no reader translates.

A bridge domain (``set bridge-domains <name>``, on an MX or in a virtual
switch, ``set routing-instances <name> bridge-domains <name>``) puts
logical interfaces in one layer 2 network.  An interface joins one in
either of two ways: a line of the domain names it (``interface
ge-0/0/1.10``), or the unit states its VLANs under ``family bridge``
and belongs to the domain of each ("A trunk interface is implicitly
associated with bridge domains based on VLAN membership", Juniper).
The canonical tree has no form for the first and the parser reads
neither, so nothing connects those interfaces in the output.  A row says
it, and holds the job ``partial``.

A domain's routed unit (``routing-interface irb.5``) is another matter:
the tree holds it as the interface of a VLAN, and its VLAN is the
domain's ``vlan-id``, not the unit's own number
(:func:`.parse._units_by_their_vlans_number`).
"""

from __future__ import annotations

from ..._tier3_detection import row_that_holds_the_job
from .._bridges import Bridges
from .._helpers import a_few_named, sole_vlan_id
from .dhcp_pools import shown_name

#: The statements of ``family bridge`` that put a unit into the bridge
#: domains of its VLANs.
_JOINS_BY_VLAN = frozenset({"interface-mode", "vlan-id", "vlan-id-list"})


class BridgeDomains:
    """The bridge domains of one config, statement by statement."""

    def __init__(self) -> None:
        self._named = Bridges("set bridge-domains")
        self._by_vlan: dict[str, None] = {}
        # The interfaces and units the source holds disabled.
        self._off: set[str] = set()
        #: By domain (a key no VLAN's name is), its ``vlan-id`` and the
        #: logical interface its ``routing-interface`` names.
        self.numbers: dict[str, int] = {}
        self.routed: dict[str, str] = {}

    def read(self, tokens: list[str]) -> None:
        """Note what the statement *tokens* says of a bridge domain or
        of a port of one; any other statement says nothing here."""
        head = tokens[0]
        if head == "interfaces":
            self._interface(tokens[1:])
            return
        where = ""
        if head == "routing-instances" and tokens[2:3] == ["bridge-domains"]:
            where = f" of routing instance {tokens[1]}"
            tokens = tokens[2:]
        if tokens[0] != "bridge-domains" or len(tokens) < 4:
            return
        name, word, value = tokens[1] + where, tokens[2], tokens[3]
        if word == "interface":
            self._named.port(name, value)
        elif word == "routing-interface":
            self.routed[f"bridge-domains {name}"] = value
        elif word == "vlan-id":
            # ``none`` and ``all`` are no number, and a later line rules.
            self.numbers.pop(f"bridge-domains {name}", None)
            vid = sole_vlan_id(value)
            if vid is not None:
                self.numbers[f"bridge-domains {name}"] = vid

    def _interface(self, words: list[str]) -> None:
        """A statement under ``interfaces``: ``<name> disable``, or one
        of a unit of it."""
        if words[1:] == ["disable"]:
            self._off.add(words[0])
        elif len(words) > 3 and words[1] == "unit":
            unit = f"{words[0]}.{words[2]}"
            if words[3:] == ["disable"]:
                self._off.add(unit)
            elif words[3:5] == ["family", "bridge"] and words[5:6] and words[5] in _JOINS_BY_VLAN:
                self._by_vlan[unit] = None

    def rows(self) -> list[str]:
        """A row for each domain that names its interfaces, and one for
        the units that join by their VLANs."""
        units = [
            unit for unit in self._by_vlan
            if unit not in self._off and unit.partition(".")[0] not in self._off
        ]
        rows = self._named.rows()
        if units:
            rows.append(row_that_holds_the_job(
                f"interfaces {a_few_named([shown_name(unit) for unit in units])}: family bridge puts a unit into the "
                "bridge domain of each of its VLANs, which is not translated: put the "
                "port into those VLANs on the target by hand"
            ))
        return rows
