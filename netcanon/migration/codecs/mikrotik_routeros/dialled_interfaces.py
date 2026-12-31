"""The RouterOS interfaces that take their address from what they call:
the PPP clients and a mobile modem.

MikroTik's manual (manual.mikrotik.com, read 2026-12-31).  "PPPoE": IPCP,
the PPP step that gives an address, gives the client one; "L2TP",
"OpenVPN" and "SSTP": the server hands the client one from a pool;
"PPTP": the server's secret states it.  "PPP" does not say it of
``/interface ppp-client``, which is taken for a client like the others
since IPCP is a step of PPP itself (INFERRED).

Whether one is on.  "PPTP" says a new client is disabled until it is
enabled.  Of the other clients the manual does not say it: each of its
examples writes ``disabled=no``, which is all that speaks for the same
default there (UNVERIFIED).  An export leaves a default out, so a client
whose line does not say ``disabled=no`` is taken for one that is off, and
the row of its menu is all that is said of it.
"LTE" says the opposite of a modem: it is enabled by default.

Public surface:
    * :data:`MENUS`
    * :func:`note_a_client`
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ...limits import ticked
from .._helpers import shown_name
from .._lost_addresses import LostAddresses

_FROM_THE_SERVER = "takes its address from the server it calls"

#: The menus, with what each says of the address.
MENUS = {
    "/interface pppoe-client": "takes its address by PPPoE",
    "/interface l2tp-client": _FROM_THE_SERVER,
    "/interface ovpn-client": _FROM_THE_SERVER,
    "/interface ppp-client": _FROM_THE_SERVER,
    "/interface pptp-client": _FROM_THE_SERVER,
    "/interface sstp-client": _FROM_THE_SERVER,
    "/interface lte": "takes its address from the mobile network",
}


def note_a_client(
    menu: str, settings: Iterable[Mapping[str, str]], lost: LostAddresses,
) -> None:
    """Note each interface of *menu*, one of :data:`MENUS`, that is on.

    Args:
        menu: The menu.
        settings: The ``key=value`` words of each of its lines.
        lost: Where they are noted.
    """
    for stated in ticked(settings):
        is_on = (
            stated.get("disabled") != "yes" if menu == "/interface lte"
            else stated.get("disabled") == "no"
        )
        if is_on:
            name = stated.get("name") or stated.get("default-name")
            lost.add(f"{menu} {shown_name(name)}" if name else menu, MENUS[menu])
