"""SNMP on IOS-XE over NETCONF, in Cisco's native model.

OpenConfig has no SNMP model, and IOS-XE states its SNMP configuration
in its native YANG model: the container ``/native/snmp-server``
(Cisco-IOS-XE-native), whose children Cisco-IOS-XE-snmp augments in
(the YangModels repository, ``vendor/cisco/xe/1791`` for IOS-XE 17.9
and ``17121`` for 17.12).  This module reads and writes:

* a community: ``community-config`` (key ``name``; ``permission``
  ``ro`` or ``rw``, ``ro`` by default).  The older ``community`` list
  (``RO`` / ``RW`` empty leaves), which both releases mark deprecated
  and still hold, is read and never written;
* ``location`` and ``contact``, string leaves;
* a v1/v2c trap host: ``host-config``'s ``ip-community`` (keys
  ``ip-address`` and ``community-or-user``; the port is the default,
  162) and ``ip-community-port`` (with ``udp-port``).  The older
  ``host`` list, deprecated in both releases, is read and never
  written.

Left out where read, and counted in a row that shows no value: a
community restricted to a view or an ACL (``view``, ``access-list-name``,
``ipv6``), one stored encrypted (``encryption`` other than ``0``: the
value is the device's encryption of the community, not the community),
and one with a setting this module does not read; a host in a VRF
(``ip-vrf-community``, ``ip-vrf-community-port``, ``vrf`` on the older
list), one sent to a UDP port other than 162, one stored encrypted, one
sent SNMPv3 notifications (this codec reads and writes no SNMPv3 user),
and one of a list of ``host-config`` this module does not read; and
every other element of ``snmp-server`` -- an SNMPv3 user or group, a
view, a trap setting -- named in its row where its name is one of
:data:`_NAMED`, and counted without a name where it is not (a name in
the document is text nobody vouches for).

Written: each community as a ``community-config`` entry with its
``permission``; the location and the contact; each v1/v2c host as an
``ip-community`` entry of ``version`` ``2c``, as the IOS-XE CLI
renderer writes ``snmp-server host <address> version 2c <community>``.
A v1/v2c host with an ``informs`` leaf is read as a host sent informs
(``notification``), and written as a comment with ``review:``, not an
entry: where an ``informs`` leaf goes in an ``ip-community`` entry is
not established.
What that renderer writes as a comment line -- a host with no
community, one whose community is none of the device's, a second host
of one address sent another, one sent SNMPv3 notifications -- is an XML
comment here, saying the same.  A value is the text of an element, held
whole whatever it holds, so a community with white space or a quote in
it is written as it stands, where the CLI renderer, whose line is read
a word at a time, leaves it out; whether the device takes it is for the
device to say when the ``<edit-config>`` is sent.  The elements are
written as Cisco's YANG names them, which a 17.x device takes; no IOS-XE
16.x release holds ``community-config`` or ``host-config``.
"""

from __future__ import annotations

from typing import Any
from xml.etree import ElementTree as ET

from ..._comments import comment_text
from ..._said import review_line
from ...canonical.intent import CanonicalSNMP, CanonicalSNMPTrapHost
from ...limits import ticked
from .._helpers import (
    ONE_HOST_LINE_IOS,
    RESTRICTED,
    TRAP_ONLY_IOS,
    TRAP_PORT,
    Communities,
    inform_host_why,
    no_trap_community_said,
    second_host_line_said,
    trap_only_community_said,
    v3_trap_user_why,
)
from .._xml_text import count_ahead
from .clock import put_timezone

#: The namespace of the native model, and of the SNMP nodes it is
#: augmented with (Cisco-IOS-XE-native, Cisco-IOS-XE-snmp).
NS_NATIVE = "http://cisco.com/ns/yang/Cisco-IOS-XE-native"
NS_SNMP = "http://cisco.com/ns/yang/Cisco-IOS-XE-snmp"

#: The children of a ``community-config`` entry, or of an entry of the
#: older ``community`` list, that restrict the community.
_RESTRICTS = frozenset({"view", "access-list-name", "ipv6"})

#: The children of a community entry this module reads.
_COMMUNITY_READS = frozenset({"name", "permission", "encryption", "RO", "RW"})

#: The host lists of ``host-config`` that name a VRF.
_VRF_HOST_LISTS = frozenset({"ip-vrf-community", "ip-vrf-community-port"})

#: The host lists of ``host-config`` this module reads.
_HOST_LISTS = frozenset({"ip-community", "ip-community-port"})

#: Why a community is not read, by reason.
_ENCRYPTED_COMMUNITY = (
    "stored encrypted (encryption other than 0): the value is the "
    "device's encryption of the community, not the community, and "
    "written as one it would be another string"
)
_NOT_READ_SETTING = "with a setting this codec does not read"

#: Why a host is not read, by reason.
_IN_A_VRF = (
    "sent in a VRF: the tree holds no host's VRF, and every output writes "
    "a host in the global table"
)
_ANOTHER_PORT = (
    "sent to a UDP port other than 162: the tree holds no host's port, and "
    "every output writes a host to port 162"
)
_ENCRYPTED_HOST = (
    "whose community is stored encrypted: the value is the device's "
    "encryption of the community, not the community"
)
_V3_HOST = "sent SNMPv3 notifications: this codec reads no SNMPv3 user"
_ANOTHER_LIST = "of a list of host-config this codec does not read"

#: The elements of ``snmp-server`` this module reads.
_READS = frozenset({
    "community-config", "community", "location", "contact", "host-config", "host",
})

#: The other elements of ``snmp-server`` a row names, from
#: Cisco-IOS-XE-snmp: an SNMPv3 user, group and view, the engine ID,
#: the traps enabled and where they are sent from.  Any other is
#: counted in a row that names none.
_NAMED = frozenset({
    "user", "group", "view", "engineID", "enable", "trap-source",
    "source-interface", "trap", "ifindex", "manager", "queue-length",
})


def _local(tag: str) -> str:
    """The local name of a Clark-notation *tag*."""
    return tag.rsplit("}", 1)[-1]


def _children(element: ET.Element) -> dict[str, ET.Element]:
    """*element*'s children by local name, the first of each name."""
    out: dict[str, ET.Element] = {}
    for child in element:
        if isinstance(child.tag, str):
            out.setdefault(_local(child.tag), child)
    return out


def _text(element: ET.Element | None) -> str:
    """The text of *element*, stripped, or ``""``."""
    if element is None or element.text is None:
        return ""
    return element.text.strip()


def snmp_server_of(root: ET.Element) -> ET.Element | None:
    """The ``snmp-server`` container of the first ``native`` element of
    the document *root*, or ``None``."""
    for element in ticked(root.iter()):
        if isinstance(element.tag, str) and _local(element.tag) == "native":
            return _children(element).get("snmp-server")
    return None


def _state_community(communities: Communities, entry: ET.Element) -> None:
    """Hand one community entry (``community-config`` or the older
    ``community``) to *communities*."""
    children = _children(entry)
    name = _text(children.get("name"))
    if not name:
        return
    if _text(children.get("encryption")) not in ("", "0"):
        communities.state(name, why=_ENCRYPTED_COMMUNITY)
        return
    if _RESTRICTS & children.keys():
        communities.state(name, why=RESTRICTED)
        return
    if children.keys() - _COMMUNITY_READS:
        communities.state(name, why=_NOT_READ_SETTING)
        return
    access: bool | None = None
    permission = _text(children.get("permission")).lower()
    if permission in ("ro", "rw"):
        access = permission == "rw"
    elif "RW" in children:
        access = True
    elif "RO" in children:
        access = False
    communities.state(name, access)


def _host(list_name: str, entry: ET.Element) -> tuple[CanonicalSNMPTrapHost | None, str]:
    """The trap host of one host entry of the list *list_name*, or why
    it is not read."""
    children = _children(entry)
    address = _text(children.get("ip-address"))
    if list_name in _VRF_HOST_LISTS or _text(children.get("vrf")):
        return None, _IN_A_VRF
    if _text(children.get("version")) == "3":
        return None, _V3_HOST
    if _text(children.get("encryption")) not in ("", "0"):
        return None, _ENCRYPTED_HOST
    port = _text(children.get("udp-port"))
    if port and port != TRAP_PORT:
        return None, _ANOTHER_PORT
    return CanonicalSNMPTrapHost(
        address=address, community=_text(children.get("community-or-user")),
        notification="inform" if "informs" in children else "trap",
    ), ""


def read_snmp(root: ET.Element) -> tuple[CanonicalSNMP | None, list[str]]:
    """The SNMP the native ``snmp-server`` container of the document
    *root* states, and the rows of what is left out.

    Returns:
        The tree's SNMP block (``None`` where the document has no
        ``snmp-server`` this module reads anything of), and the rows:
        the communities left out, then the hosts.
    """
    server = snmp_server_of(root)
    if server is None:
        return None, []
    communities = Communities(default=False)
    location = contact = ""
    hosts: list[CanonicalSNMPTrapHost] = []
    not_read: dict[str, int] = {}
    others: dict[str, int] = {}
    seen = False
    for child in ticked(server):
        if not isinstance(child.tag, str):
            continue
        kind = _local(child.tag)
        if kind not in _READS:
            label = f"snmp-server {kind}" if kind in _NAMED else "snmp-server"
            others[label] = others.get(label, 0) + 1
        elif kind in ("community-config", "community"):
            seen = True
            _state_community(communities, child)
        elif kind == "location":
            seen, location = True, _text(child)
        elif kind == "contact":
            seen, contact = True, _text(child)
        elif kind in ("host-config", "host"):
            seen = True
            entries = (
                [(kind, child)] if kind == "host" else
                [(_local(e.tag), e) for e in child if isinstance(e.tag, str)]
            )
            for list_name, entry in ticked(entries):
                if list_name not in _HOST_LISTS | _VRF_HOST_LISTS | {"host"}:
                    not_read[_ANOTHER_LIST] = not_read.get(_ANOTHER_LIST, 0) + 1
                    continue
                host, why = _host(list_name, entry)
                if host is None:
                    not_read[why] = not_read.get(why, 0) + 1
                elif host.address:
                    hosts.append(host)
    rows = communities.rows("snmp-server community") + [
        f"snmp-server host: {count} host(s) {why}; not translated"
        for why, count in not_read.items()
    ] + [
        f"{label}: {count} element(s) this codec does not read; not translated"
        for label, count in others.items()
    ]
    if not seen:
        return None, rows
    return CanonicalSNMP(
        communities=communities.read(), location=location, contact=contact,
        trap_hosts=hosts,
    ), rows


def _said(parent: ET.Element, text: str) -> None:
    """Append *text*, a line that says what is not written, to *parent*
    as an XML comment (one that can hold no ``--``)."""
    comment = ET.Comment(f" {comment_text(text, 'xml')} ")
    parent.append(comment)
    count_ahead(comment, 3)


def put_native(config: ET.Element, snmp: Any, timezone: str = "") -> None:
    """Write under *config* the native ``<native>`` element of the
    tree's SNMP block *snmp* (``<snmp-server>``) and of its zone
    *timezone* (``<clock>``, :func:`.clock.put_timezone`), or nothing
    where there is nothing to write.

    Each element carries its own default namespace, as Cisco's examples
    print it, so the elements are made without one and are given an
    ``xmlns`` of their own.
    """
    has_snmp = snmp is not None and bool(
        snmp.communities or snmp.location or snmp.contact or snmp.trap_hosts
    )
    if not has_snmp and not timezone:
        return
    native = ET.SubElement(config, "native", xmlns=NS_NATIVE)
    if timezone:
        put_timezone(native, timezone)
    if not has_snmp:
        return
    server = ET.SubElement(native, "snmp-server")
    for c in snmp.communities:
        entry = ET.SubElement(server, "community-config", xmlns=NS_SNMP)
        ET.SubElement(entry, "name").text = c.community
        ET.SubElement(entry, "permission").text = "rw" if c.read_write else "ro"
        count_ahead(entry, 3, last=True)
    if snmp.location:
        ET.SubElement(server, "location", xmlns=NS_SNMP).text = snmp.location
    if snmp.contact:
        ET.SubElement(server, "contact", xmlns=NS_SNMP).text = snmp.contact
    _trap_hosts(snmp, server)


def _trap_hosts(snmp: Any, server: ET.Element) -> None:
    """The ``host-config`` entries of *snmp*'s trap hosts under
    *server*, one for each address (:data:`ONE_HOST_LINE_IOS`), and a
    comment for each host that is not written."""
    config: ET.Element | None = None
    written: dict[str, str] = {}
    seen: set[str] = set()
    for host in snmp.trap_hosts:
        where = f"snmp-server host {host.address}"
        if host.v3_user:
            # No SNMPv3 user is written by this codec.
            _said(server, review_line(where, v3_trap_user_why(host.v3_user)))
            continue
        if host.notification == "inform":
            # Where an ``informs`` leaf goes in an ``ip-community``
            # entry, keyed by address and community, is not
            # established: the host is said, not written.
            _said(server, review_line(
                where, inform_host_why("Cisco IOS-XE NETCONF"),
            ))
            continue
        community = snmp.community_of(host)
        if not community:
            _said(server, no_trap_community_said(where))
            continue
        if not snmp.is_a_read_community(community):
            _said(server, trap_only_community_said(where, TRAP_ONLY_IOS))
            continue
        before = written.setdefault(host.address, community)
        if before != community:
            _said(server, second_host_line_said(where, ONE_HOST_LINE_IOS))
            continue
        if host.address in seen:
            # The same host again: one entry, its keys written once.
            continue
        seen.add(host.address)
        if config is None:
            config = ET.SubElement(server, "host-config", xmlns=NS_SNMP)
        entry = ET.SubElement(config, "ip-community")
        ET.SubElement(entry, "ip-address").text = host.address
        ET.SubElement(entry, "community-or-user").text = community
        ET.SubElement(entry, "version").text = "2c"
        count_ahead(entry, 4, last=True)
