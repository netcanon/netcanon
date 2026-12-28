"""A port that takes its address from another interface, for the parsers
of the platforms that have the statement.

``ip unnumbered Loopback0`` gives a routed port no address of its own:
it uses the one of the interface it names, the lender.  The canonical
tree has no form for that, and no renderer writes one, so the port is in
the output with no address of the family.  Up to 0.8.2 the line was
read by nothing and nothing said so.  Each such port is now a row of
``dropped_tier3_sections`` that names the port and its lender, and the
row holds the job ``partial``: it says the output does not hold an
interface's address as the source has it
(:func:`.._tier3_detection.row_that_holds_the_job`).

The forms, by the vendors' pages: ``ip unnumbered <type> <number>
[poll]`` and ``ipv6 unnumbered <type> <number>`` (IOS and IOS-XE), ``ip
unnumbered loopback <number>`` (NX-OS), ``ipv4 unnumbered <type>
<number>`` (IOS XR) and ``ip address unnumbered <interface>`` (EOS).
An ``ipv6`` line is taken from each of them, though only the IOS pages
were seen to have it: a line nobody reads is worse than a row for it.

An IPv6 address the device makes itself is the other address a config
does not have, and the same parsers read it here
(:class:`._made_addresses.MadeAddresses`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ..canonical.intent import CanonicalInterface
from ._made_addresses import MadeAddresses, stay_routed

#: What a row shows as the lender's name: letters first, and the
#: characters an interface name is made of.  Anything else on the line
#: is not quoted.
_A_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9./:_-]{0,62}")

_FAMILY = {"ip": "IPv4", "ipv4": "IPv4", "ipv6": "IPv6"}


class Unnumbered:
    """The ports of one config that take an address from another
    interface, in the order they are met, and those that make one."""

    def __init__(self) -> None:
        self._made = MadeAddresses()
        # By port, by family (``IPv4``, ``IPv6``): the statement, and
        # the lender it names.
        self._ports: dict[str, dict[str, tuple[str, str]]] = {}

    def line(self, port: str, line: str) -> bool:
        """Read *line* of the stanza of *port*.

        Args:
            port: The interface's name, as the tree has it.
            line: The line, indented or not.

        Returns:
            Whether the line was an ``unnumbered`` statement, or the
            ``no`` form of one, which takes it back; or states an
            address the device makes itself.
        """
        if self._made.line(port, line):
            return True
        words = line.split(None, 7)
        taken_back = bool(words) and words[0].lower() == "no"
        if taken_back:
            del words[0]
        family = _FAMILY.get(words[0].lower()) if words else None
        at = 2 if len(words) > 1 and words[1].lower() == "address" else 1
        if family is None or len(words) <= at or words[at].lower() != "unnumbered":
            return False
        if taken_back:
            self._ports.get(port, {}).pop(family, None)
            return True
        statement = " ".join(word.lower() for word in words[: at + 1])
        self._ports.setdefault(port, {})[family] = (statement, _lender(words[at + 1:]))
        return True

    def rows(self) -> list[str]:
        """One row for each port, whichever families it borrows; past
        :data:`.._tier3_detection.LEFT_OUT_ROWS_SHOWN` of them one that
        counts the rest.  Then those of the addresses the device makes.
        Each holds the job ``partial``."""
        ports = [(port, stated) for port, stated in self._ports.items() if stated]
        rows = [_row(port, stated) for port, stated in ports[:LEFT_OUT_ROWS_SHOWN]]
        more = len(ports) - LEFT_OUT_ROWS_SHOWN
        if more > 0:
            rows.append(row_that_holds_the_job(
                f"interface ...: {more} more that take an address from another "
                "interface; not listed"
            ))
        return rows + self._made.rows()

    def stay_routed(self, interfaces: Iterable[CanonicalInterface]) -> None:
        """Note on the ports of *interfaces* whose address is not in the
        tree that they are routed (:func:`._made_addresses.stay_routed`)."""
        borrows = {port for port, stated in self._ports.items() if stated}
        stay_routed(interfaces, borrows | set(self._made.ports()))


def _lender(words: list[str]) -> str:
    """The interface the words after ``unnumbered`` name, its type and
    number together (``Loopback0``) or apart (``loopback 0``), or ``""``
    where they are no name."""
    if not words:
        return ""
    name = words[0]
    if len(words) > 1 and name.replace("-", "").isalpha() and words[1][:1].isdigit():
        name += words[1]
    return name if _A_NAME_RE.fullmatch(name) else ""


def _row(port: str, stated: dict[str, tuple[str, str]]) -> str:
    """The row of *port*: its statements, and what is not translated."""
    families = sorted(stated)
    said = ", ".join(
        " ".join(word for word in stated[family] if word) for family in families
    )
    return row_that_holds_the_job(
        f"interface {port}: {said} -- it uses the {' and '.join(families)} address "
        "of another interface, which is not translated: write the statement, "
        "or an address, on the target by hand"
    )
