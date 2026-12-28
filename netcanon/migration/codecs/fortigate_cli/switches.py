"""The ports that each FortiOS switch connects.

Three tables connect interfaces (Fortinet, FortiOS CLI Reference and
Administration Guide):

* ``config system switch-interface``, a software switch: ``set member
  "port3" "port4"``.  Its members share one address and one subnet;
  ``set type hub`` connects them too.
* ``config system virtual-switch``, a hardware switch: ``config port``
  and an ``edit <port>`` for each.
* ``config system virtual-wire-pair``: ``set member``, two interfaces
  whose frames go from one to the other.

No reader puts the connection into the tree: a row of each switch says
so (:mod:`.._bridges`).  The address of a switch stands on the
interface of its name under ``config system interface``, which is read
as any other, so the row says that it is about the connection alone.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from ...limits import ticked
from .._bridges import Bridges

if TYPE_CHECKING:
    from .parse import _ConfigBlock, _EditBlock

#: The tables that connect interfaces, in the order of their rows.
_TABLES = ("system switch-interface", "system virtual-switch", "system virtual-wire-pair")


def switch_rows(blocks: Iterable[_ConfigBlock]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the switches of a
    config, each with the ports it connects; each holds the job
    ``partial``.

    Not named: a switch whose own interface is ``set status down``, a
    switch with no member, and a member that is down, by its interface
    or by its entry in the switch (``config port``, FortiOS 6.2).

    Args:
        blocks: Every block at the top of the config.  One with VDOMs
            is refused before this, so a name is one switch.
    """
    # An entry met again is the same one, and what it states later holds.
    # By table and by switch: its ports, and whether each is up there.
    tables: dict[str, dict[str, dict[str, bool]]] = {path: {} for path in _TABLES}
    # By interface: whether it is up.
    interfaces: dict[str, bool] = {}
    for block in ticked(blocks):
        if block.config_path == "system interface":
            for edit in ticked(block.edits):
                _note(interfaces, edit)
        elif block.config_path in tables:
            switches = tables[block.config_path]
            for edit in ticked(block.edits):
                members = edit.settings.get("member")
                if members is not None:
                    switches[edit.edit_id] = dict.fromkeys(members, True)
                ports = switches.setdefault(edit.edit_id, {})
                for table in ticked(edit.sub_blocks):
                    if table.config_path == "port":
                        for port in ticked(table.edits):
                            _note(ports, port)
    rows: list[str] = []
    for path, switches in tables.items():
        found = Bridges(f"config {path}")
        for switch, ports in ticked(switches.items()):
            if switch in interfaces:
                found.apart(switch)
                if not interfaces[switch]:
                    found.off(switch)
            for port, up in ticked(ports.items()):
                if up and interfaces.get(port, True):
                    found.port(switch, port)
        rows.extend(found.rows())
    return rows


def _note(up: dict[str, bool], edit: _EditBlock) -> None:
    """Note in *up* whether what *edit* configures is up: as its ``set
    status`` says, or, where it states none, as it was, and up at first."""
    status = edit.settings.get("status")
    if status is None:
        up.setdefault(edit.edit_id, True)
    else:
        up[edit.edit_id] = [word.lower() for word in status] != ["down"]
