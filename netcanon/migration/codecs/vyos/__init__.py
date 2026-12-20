"""
VyOS codec — bidirectional ``config.boot`` (curly-brace) translator for
the VyOS router/firewall NOS (the OSS Vyatta successor; VyOS 1.3 / 1.4 /
rolling).

VyOS stores its configuration as a JunOS-style curly-brace tree.  It is
a **distinct codec from ``juniper_junos``** (which consumes Junos
``set``-form): a VyOS ``config.boot`` has no ``set `` lines, uses
Linux-style ``ethN`` / ``lo`` / ``bondN`` device names, and terminates
leaves with bare newlines (no ``;``).  See ``VyOSCodec.probe`` for the
disambiguation.

Declares ``unsupported_rename_categories = {'syslog', 'radius'}``:
the render writes no logging line and no RADIUS server, so the
rename rail flips amber for the syslog and RADIUS panes (held to
the render by
``tests/unit/migration/test_server_rename.py``).

Module layout (mirrors ``aruba_aoscx`` post-split):
    * codec.py      — ``VyOSCodec`` class (metadata, delegation, probe,
                      port-name bridges).
    * parse.py      — brace-stack walker.  Entry: :func:`parse_intent`.
    * render.py     — canonical tree → VyOS text.  Entry: :func:`render_intent`.
    * port_names.py — cross-vendor port-name bridge (Linux device names).

Direction: ``bidirectional``.
Certainty: ``certified`` — Phase 1 (Tier-1: ``system host-name``;
    ethernet / loopback / dummy interfaces with address (IPv4+IPv6 CIDR /
    dhcp) / description / disable / mtu; ``vif`` VLAN sub-interfaces;
    ``protocols static`` routes) + Phase 2 (``system login`` local users;
    ``system`` / ``service`` ntp servers; ``bonding`` LAGs) + Phase 3
    (``service snmp`` v1/v2c + v3 USM; VRF ``vrf name`` routing-instances
    + per-interface binding) + Phase 5 (``interfaces vxlan`` netdevs, one
    VNI each).  Round-trip-validated against a real-capture corpus of VyOS
    1.4 ``config.boot`` files: 6 MIT ``cisagov/prescup-challenges`` +
    2 Apache-2.0 ``zhouleyan/wcni-kind`` VXLAN configs.  ``set``-form
    input (``show configuration commands``) is converted to the
    curly-brace form before the walk.

What no reader takes is said: the Tier-3 detector's rows (NAT, the
firewall, policy, VPN, the routing protocols), then a row for every
other node in the top two levels that no reader takes (``service
ssh``, ``system syslog``; ``_tier3_detection.unread_node_rows``), and
one that counts the lines in no node the parser knows.  The parser
puts all of them in ``dropped_tier3_sections`` itself.
"""

from __future__ import annotations

from .codec import VyOSCodec

__all__ = ["VyOSCodec"]
