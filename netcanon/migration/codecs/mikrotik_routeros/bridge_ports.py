"""The ports of each RouterOS bridge (``/interface bridge port``).

``add bridge=<bridge> interface=<port>`` puts a port, or every interface
of a list (``/interface list``), into a bridge (MikroTik, "Bridging and
Switching").  Which ports a bridge connects is not translated, and a row
of each bridge says so (:mod:`.._bridges`).  A bridge's own address is
in the tree, as any interface's is.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from ...canonical.intent import CanonicalInterface
from ...limits import ticked
from .._bridges import Bridges
from .later_lines import settle

_MENU = "/interface bridge port"

#: What a line of the menu can state of a port (the same page): a word
#: cut short is read as the one it begins.
_KEYS = frozenset({
    "auto-isolate", "bpdu-guard", "bridge", "broadcast-flood", "comment",
    "disabled", "edge", "fast-leave", "frame-types", "horizon", "hw",
    "ingress-filtering", "interface", "internal-path-cost", "learn",
    "multicast-router", "path-cost", "point-to-point", "priority", "pvid",
    "restricted-role", "restricted-tcn", "tag-stacking", "trusted",
    "unknown-multicast-flood", "unknown-unicast-flood",
})

#: What a search of a later line may ask after, with what a port that
#: does not state it has.
_DEFAULTS = {"bridge": "none", "interface": "none", "disabled": "no", "comment": ""}

#: The lists every router has.
_BUILT_IN_LISTS = frozenset({"all", "dynamic", "static"})


def bridge_rows(
    sections: Sequence[tuple[str, list[str]]],
    interfaces: Mapping[str, CanonicalInterface],
    parse_kv: Callable[[str], dict[str, str]],
) -> list[str]:
    """A row for each bridge in force that has a port in force.

    Args:
        sections: The text's lines by menu, in order.
        interfaces: What the parser made of them, by name, in the state
            the last line leaves each.
        parse_kv: The parser's reader of ``key=value`` words.

    Returns:
        The rows.  A bridge that no line of the text adds has one as
        well: its ports are as little connected on the target.  A later
        line that cannot be tied to a port changes none, so the port it
        may take out stays named.
    """
    lines = [
        line for menu, held in sections if menu == _MENU for line in ticked(held)
    ]
    if not lines:
        return []
    lists = _BUILT_IN_LISTS | {
        parse_kv(line).get("name", "")
        for menu, held in sections if menu == "/interface list"
        for line in ticked(held) if line.startswith("add")
    }
    bridges = Bridges(_MENU)
    for port in ticked(settle(lines, parse_kv, keys=_KEYS, defaults=_DEFAULTS).records.values()):
        bridge = port.get("bridge", "none")
        name = port.get("interface", "none")
        if "none" in (bridge, name) or port.get("disabled", "no").lower() in ("yes", "true"):
            continue
        known = interfaces.get(bridge)
        if known is not None and not known.enabled:
            bridges.off(bridge)
        is_a_list = name in lists and name not in interfaces
        bridges.port(bridge, f"interface list {name}" if is_a_list else name)
    return bridges.rows()
