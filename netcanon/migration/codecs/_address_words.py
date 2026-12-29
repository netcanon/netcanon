"""The words after an interface's address, for the parsers of the
platforms that have them on the address line.

``ipv6 address 2001:db8::1/64 tag 10`` states an address and a tag for
the routes made from it.  The canonical tree holds the address and has
no place for the tag.  Up to 0.9.0 the NX-OS, IOS XR and AOS-CX parsers
read such a line by a pattern that ended at the address, so the address
was in no output, and nothing said so.  AOS-CX lost an IPv4 address the
same way; NX-OS and IOS XR read one, and its tag was not mentioned.

A word the parser knows leaves the address as it is, and is named in a
row of ``dropped_tier3_sections`` that does not hold the job: the
address is right.  A word it does not know can change what the address
is (``anycast`` is an address other devices have as well), so an IPv6
address is left out with it, and the row holds the job ``partial``
(:func:`.._tier3_detection.row_that_holds_the_job`).  An IPv4 address is
read, under a row that holds the job too.  No row shows the word: it is
text of the config.  Nor does one show what stands in the place of the
address where that is no address (:func:`shown`).

An address with ``eui64`` is one the device makes itself, and is read
ahead of this (:mod:`._made_addresses`).

The words, by the vendors' pages, read as search excerpts:

* NX-OS (Nexus 9000 command reference, "I Commands", and the unicast
  routing guide): ``eui64``, ``route-preference <n>``, ``tag <n>``,
  ``secondary`` and ``anycast`` for IPv6; ``secondary``,
  ``route-preference <n>`` and ``tag <n>`` for IPv4.
* IOS XR (IP Addresses and Services command reference): ``eui-64``,
  ``route-tag <n>`` and, on the NCS 5500, ``algorithm <n>`` for IPv6;
  ``secondary``, ``route-tag <n>`` and ``algorithm <n>`` for IPv4.
* AOS-CX (its ``ipv6 address`` command page): ``eui64`` or ``tag <n>``
  for IPv6.  Its IPv4 page has ``secondary`` alone; a ``tag`` there is
  taken for what it is on the IPv6 line.
* IOS-XE (IPv6 and IP addressing command references): ``anycast``,
  ``eui-64`` and ``link-local`` for IPv6; ``secondary`` for IPv4.
* EOS (its manual's "IPv6"), OS10 and AOS-S (their user and IPv6
  guides): ``link-local`` for IPv6, with ``eui-64`` on OS10 and AOS-S;
  ``secondary`` for IPv4 on EOS and OS10.  No page of theirs was found
  that has ``anycast``.

On the last four no word was found that leaves an address as it is and
is not in the tree, so any other word is one that is not known.  Up to
0.9.0 the EOS parser read the address and dropped the word, an
``anycast`` address among them; the other three did not read the line.
"""

from __future__ import annotations

from collections.abc import Collection

from .._tier3_detection import LEFT_OUT_ROWS_SHOWN, row_that_holds_the_job
from ._helpers import a_few_named

#: The characters of an address, and the slash before its length.
_OF_AN_ADDRESS = frozenset("0123456789abcdef:./")


def shown(statement: str) -> str:
    """*statement* (``ipv6 address 2001:db8::1/64``) for a row: its
    address only where it is made of an address's characters, since the
    parsers take any text up to the slash."""
    family, _, rest = statement.partition(" address ")
    # ``ip address virtual <address>`` (EOS): the word is the platform's.
    rest = rest.removeprefix("virtual ")
    address = rest.split(None, 1)[0] if rest.split() else ""
    if (
        len(address) <= 49 and (":" in address or "." in address)
        and _OF_AN_ADDRESS.issuperset(address.lower())
    ):
        return statement
    return f"{family} address (an address not shown)"


class AddressWords:
    """What one config states after its interfaces' addresses.

    Args:
        numbered: The words that have a number after them and leave the
            address as it is (``tag``).
        alone: The words that stand alone, leave the address as it is,
            and are not in the tree.
    """

    def __init__(self, numbered: Collection[str], alone: Collection[str] = ()) -> None:
        self._numbered = frozenset(numbered)
        self._alone = frozenset(alone)
        # By statement and word (``ipv6 address``, ``tag``): the ports.
        self._not_held: dict[tuple[str, str], dict[str, None]] = {}
        # The addresses with a word that is not known, and whether each
        # is read all the same.
        self._unknown: dict[tuple[str, str], bool] = {}

    def read(
        self, port: str, address: str, tail: str, *,
        held: Collection[str] = (), kept: bool = False,
    ) -> bool:
        """Read what is stated after an address.

        Args:
            port: The interface's name, as the tree has it.
            address: The statement with its address (``ipv6 address
                2001:db8::1/64``), for the row.
            tail: The rest of the line.
            held: The words of the tail the parser holds in the tree
                (``secondary`` of an IPv4 address): named in no row.
            kept: Whether the address is read even with a word that is
                not known.

        Returns:
            Whether every word is known.
        """
        statement = " ".join(address.split(None, 2)[:2])
        words = iter(tail.lower().split())
        for word in words:
            if word in held:
                continue
            known = word in self._alone or (
                word in self._numbered and next(words, "").isdecimal()
            )
            if not known:
                self._unknown[(port, address)] = kept
                return False
            self._not_held.setdefault((statement, word), {})[port] = None
        return True

    def left_out(self) -> list[str]:
        """The ports with an address that is left out for the words after
        it, which is an IPv6 one."""
        return [port for (port, _address), kept in self._unknown.items() if not kept]

    def rows(self) -> list[str]:
        """One row for each known word, which names a few of its ports,
        and one that holds the job for each address with a word that is
        not known; past :data:`.._tier3_detection.LEFT_OUT_ROWS_SHOWN`
        of those one that counts the rest."""
        rows = [
            f"{statement} ... {word}: {a_few_named(list(ports))} -- the address is "
            f"read, and its {word} is not translated"
            for (statement, word), ports in self._not_held.items()
        ]
        unknown = list(self._unknown.items())
        for (port, address), kept in unknown[:LEFT_OUT_ROWS_SHOWN]:
            rows.append(row_that_holds_the_job(
                f"interface {port}: {shown(address)} has more after it that is not read; "
                + ("the address is read without it: check it against the source" if kept
                   else "the address is left out: write it on the target by hand")
            ))
        more = len(unknown) - LEFT_OUT_ROWS_SHOWN
        if more > 0:
            rows.append(row_that_holds_the_job(
                f"interface ...: {more} more addresses with something after them that "
                "is not read; not listed"
            ))
        return rows
