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
        elif len(stack) == 2 or (len(stack) == 3 and stack[2][0] == "vif"):
            if key == "address" and value:
                self._bridges.address(bridge, _interface_of(stack))
            elif key == "disable":
                self._bridges.off(_interface_of(stack))

    def rows(self) -> list[str]:
        """The rows of the bridges (:meth:`.._bridges.Bridges.rows`)."""
        return self._bridges.rows()


def _interface_of(stack: Sequence[tuple[str, str]]) -> str:
    """The interface a node is in: ``eth0``, or ``eth0.10`` in a ``vif``."""
    name = stack[1][1]
    if len(stack) > 2 and stack[2][0] == "vif":
        name = f"{name}.{stack[2][1]}"
    return name
