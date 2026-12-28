"""The ports and the addresses of each VyOS bridge.

``interfaces bridge <br>`` holds its ports as ``member interface
<name>`` (VyOS, "Bridge", 1.3 on).  Before, a port named its bridge:
``interfaces ethernet eth0 bridge-group bridge br0`` (VyOS Support
Portal, "Bridge Interfaces").  The parser makes no interface of a
bridge, so neither its ports nor an address on it, or on a ``vif`` of
it, are in the tree: a row of each bridge says so (:mod:`.._bridges`).
"""

from __future__ import annotations

from collections.abc import Sequence

from .._bridges import Bridges

#: What ``ipv6 address`` takes that makes an address (VyOS, "Bridge").
_MADE = ("autoconf", "eui64")


class VyosBridges:
    """What the nodes of a configuration say of its bridges."""

    def __init__(self) -> None:
        self._bridges = Bridges("interfaces bridge")

    def node(self, stack: Sequence[tuple[str, str]], key: str, value: str) -> None:
        """Read *key* *value*, a setting or a node, of the node *stack*
        leads to.

        Args:
            stack: The open nodes from the top, each a word and its name.
            key: The word of the line.
            value: What follows it, unquoted.
        """
        if not 2 <= len(stack) <= 6 or stack[0][0] != "interfaces" or not stack[1][1]:
            return
        if stack[-1][0] == "bridge-group":
            if key == "bridge" and value:
                self._bridges.port(value, _interface_of(stack))
        elif stack[1][0] == "bridge":
            self._of_a_bridge(stack, key, value)

    def _of_a_bridge(
        self, stack: Sequence[tuple[str, str]], key: str, value: str,
    ) -> None:
        bridge = stack[1][1]
        if len(stack) == 3 and stack[2][0] == "member":
            if key == "interface" and value:
                self._bridges.port(bridge, value)
            return
        # What stands under the bridge, or under a ``vif`` of it.
        under = stack[3:] if len(stack) > 2 and stack[2][0] == "vif" else stack[2:]
        if not under and key == "disable":
            self._bridges.off(_interface_of(stack))
        elif _states_an_address([word for word, _name in under], key, value):
            self._bridges.address(bridge, _interface_of(stack))

    def rows(self) -> list[str]:
        """The rows of the bridges (:meth:`.._bridges.Bridges.rows`)."""
        return self._bridges.rows()


def _states_an_address(under: list[str], key: str, value: str) -> bool:
    """Whether *key* *value*, in the nodes *under* an interface, gives it
    an address: ``address``, or ``ipv6 address`` with ``autoconf`` or
    ``eui64 <prefix>``.  ``no-default-link-local`` gives none.

    A config prints the second as ``ipv6 { address { autoconf } }``, and
    the set form is read as the leaf ``address autoconf`` in ``ipv6``.
    """
    if key == "address":
        word = value.split(maxsplit=1)[0] if value else ""
        return bool(word) if not under else under == ["ipv6"] and word in _MADE
    return under == ["ipv6", "address"] and key in _MADE


def _interface_of(stack: Sequence[tuple[str, str]]) -> str:
    """The interface a node is in: ``eth0``, or ``eth0.10`` in a ``vif``."""
    name = stack[1][1]
    if len(stack) > 2 and stack[2][0] == "vif":
        name = f"{name}.{stack[2][1]}"
    return name
