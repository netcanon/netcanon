"""Which of an interface's IPv4 addresses is its primary one.

EOS, NX-OS, IOS-XE, IOS XR, AOS-CX and OS10 keep ONE primary address
an interface: an ``ip address`` line with no ``secondary`` takes the
place of the one before it, and the address it replaced is gone.  The
other platforms state several addresses as equals, one line each, and
their parsers had no mark to set.  Written from the tree as it stood,
each of them was a line with no ``secondary``, so a port of two
addresses from Junos, RouterOS, VyOS or AOS-S reached all of them but
IOS-XE with the last one alone, in a job that said ``completed``.  And a
config may state its secondary address FIRST (the word, not the order,
is what tells): IOS-XE, FortiOS and OPNsense, written by position, had
the two the wrong way round, IOS-XE onto IOS-XE included.

So the tree says it one way, whoever made it: the FIRST address of an
interface or of a VLAN is the primary one, and every address after it
is marked ``is_secondary``.  :func:`primary_address_first` brings a
tree to it where every parse ends (``CodecBase.parse``), so that a
renderer that writes the word from the mark and one that writes by
position say the same thing.

Which address is the primary where the platform has no word for the
others: the first stated -- and on Junos the numerically lowest, as
Juniper's reference for the ``primary`` statement has it, unless one
is stated ``primary`` (which its parser reads by marking the others).
The Junos renderer states ``primary`` where the lowest is not the one
(:func:`lowest`).

A config of a platform that HAS the word and states two addresses
without it is left as it is: the device would keep one of them, no
device prints such a text, and which one it keeps is not this
module's to say for six platforms.

IPv6 is not here: an interface holds several IPv6 addresses as
equals on every platform.

Guarded by ``tests/unit/migration/test_one_primary_address.py``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .limits import ticked

#: The codecs of the platforms whose grammar marks an address that is
#: not the primary one (``secondary``, FortiOS's ``config
#: secondaryip``, OPNsense's IP alias), so that their parsers have
#: said which is which.
SAYS_SECONDARY = frozenset({
    "arista_eos",
    "aruba_aoscx",
    "cisco_iosxe_cli",
    "cisco_iosxr",
    "cisco_nxos",
    "dell_os10",
    "fortigate_cli",
    "opnsense",
})

#: The codecs of the platforms on which the numerically lowest address
#: is the primary one, where none is stated to be.
LOWEST_IS_PRIMARY = frozenset({"juniper_junos"})


def _number(address: Any) -> tuple[int, ...]:
    """The four numbers of *address*; for a text that is not four
    numbers of up to three digits, one that sorts after every address
    (a pasted config can hold more digits than ``int`` converts)."""
    parts = address.ip.split(".")
    if len(parts) != 4 or not all(
        p.isascii() and p.isdigit() and len(p) <= 3 for p in parts
    ):
        return (1000,)
    return tuple(int(p) for p in parts)


def lowest(addresses: Sequence[Any]) -> Any:
    """The numerically lowest of *addresses* (at least one)."""
    return min(addresses, key=_number)


def _primary_first(held: list[Any], codec_name: str) -> list[Any]:
    """*held* with its primary address first and, on a platform that
    states several as equals, the others marked."""
    if len(held) < 2:
        return held
    plain = [a for a in held if not a.is_secondary]
    marked = [a for a in held if a.is_secondary]
    if codec_name in LOWEST_IS_PRIMARY and len(plain) > 1:
        first = lowest(plain)
        plain = [first, *(a for a in plain if a is not first)]
    if codec_name not in SAYS_SECONDARY:
        plain = plain[:1] + [
            a.model_copy(update={"is_secondary": True}) for a in plain[1:]
        ]
    return plain + marked


def primary_address_first(tree: Any, codec_name: str) -> None:
    """Put the primary IPv4 address of each interface and of each VLAN
    of *tree* first and mark the others (in place).

    Args:
        tree: What *codec_name*'s parser made: a ``CanonicalIntent``;
            anything else is left alone.
        codec_name: The codec whose parser made it, which says what a
            platform with no word for a secondary address means.
    """
    for field in ("interfaces", "vlans"):
        for record in ticked(getattr(tree, field, None) or ()):
            held = getattr(record, "ipv4_addresses", None)
            if held and len(held) > 1:
                record.ipv4_addresses = _primary_first(held, codec_name)
