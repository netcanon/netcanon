"""
Cisco IOS-XE NETCONF adapter — 1st shipped codec; OpenConfig wire format.

Scope
-----
Operates against OpenConfig NETCONF ``<get-config>`` responses (and
produces the ``<config>`` element an ``<edit-config>`` carries).  Live ncclient transport
is the embedded server's responsibility — the same split as the backup
collectors vs. collectors-consumers in the existing app.

Shares ``vendor_id=cisco_iosxe`` with the CLI codec (``cisco_iosxe_cli``)
— both target the same vendor YAML.  Distinguished by
``INPUT_FORMATS`` (``netconf-xml`` vs ``cli``).

Supported / lossy / unsupported xpaths: see ``_CAPS`` on
:class:`.codec.CiscoIOSXECodec`.  The render path emits the
``openconfig-interfaces`` subtree and the v1/v2c SNMP of Cisco's native
model (``<native><snmp-server>``); other surfaces are explicitly
declared unsupported in the matrix.  IPv4 and IPv6 addresses on
sub-interfaces are both shipped.

Declares ``unsupported_rename_categories = {'snmpv3', 'ntp', 'dns',
'syslog', 'radius'}`` — no SNMPv3 user, NTP server or DNS server is
read or written, and no syslog or RADIUS server is written, so the
rename rail flips amber for those categories.  Port names go through the CLI sibling's shared port-name
bridge, so ``ports`` is not declared.

Module layout:
    * codec.py — ``CiscoIOSXECodec`` class (metadata, delegation,
                 probe, iter_xpaths) + inline parse + render helpers.
                 Parse/render are kept inline (not split to sibling
                 modules) because the XML-tree traversal differs
                 enough from the CLI-text codec pattern that a split
                 offered no clarity win; see ``codecs/README.md``.
    * snmp.py — SNMP in the native model: ``read_snmp`` (communities,
                location, contact and v1/v2c trap hosts of
                ``/native/snmp-server``, with a row for what is left
                out) and ``native_xml`` (the same, written, with an XML
                comment where the CLI sibling writes a comment line).
    * clock.py — the time zone in the native model: ``read_timezone``
                (``/native/clock/timezone``, an offset from UTC, or a
                row) and ``put_timezone`` (the same, written, and a
                review comment for a named zone).

Direction: ``bidirectional``.
Certainty: ``best_effort`` — Phase-0.5 NETCONF stub; render covers
    the ``openconfig-interfaces`` subtree, the v1/v2c SNMP and the time
    zone only.  See
    ``tests/fixtures/real/RESULTS.md`` for the under-development matrix.
"""

from __future__ import annotations

from .codec import CiscoIOSXECodec

__all__ = ["CiscoIOSXECodec"]
