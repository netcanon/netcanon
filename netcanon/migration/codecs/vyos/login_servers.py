"""The RADIUS and TACACS+ servers of a VyOS config, for the rows that say so.

VyOS has them under ``system login`` (VyOS, Login/User Management:
https://docs.vyos.io/en/latest/configuration/system/login.html)::

    set system login radius server 192.0.2.10 key <secret>
    set system login tacacs server 192.0.2.11 key <secret>

No reader takes them, and ``system login`` is a node one does read, so the
rows of the unread nodes did not reach them: up to 0.9.0 nothing said that
the output has none.  A server of ``disable`` keeps its settings and is not
asked; it is said as a statement the device does not run.  No row shows an
address or a key.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..._tier3_detection import left_out_rows

_KINDS = ("radius", "tacacs")


class LoginServers:
    """The servers of one parse, by kind and address."""

    def __init__(self) -> None:
        self._disabled: dict[str, dict[str, bool]] = {kind: {} for kind in _KINDS}

    def node(self, stack: Sequence[tuple[str, str]], leaf: str = "") -> None:
        """Take the node *stack* ends in, or the word *leaf* in it."""
        if (
            len(stack) == 4
            and stack[0][0] == "system" and stack[1][0] == "login"
            and stack[2][0] in _KINDS and stack[3][0] == "server" and stack[3][1]
        ):
            servers = self._disabled[stack[2][0]]
            servers[stack[3][1]] = servers.get(stack[3][1], False) or leaf == "disable"

    def rows(self) -> list[str]:
        """One row for each kind with a server that is asked
        (``_login_servers.LOGIN_SERVER_ROWS``), and those of the disabled
        ones."""
        asked = [
            f"system login {kind} server"
            for kind, servers in self._disabled.items() if not all(servers.values())
        ]
        off = [
            (f"disabled-{kind}", ("system", "login", kind, "server"))
            for kind, servers in self._disabled.items()
            for disabled in servers.values() if disabled
        ]
        return [*asked, *left_out_rows(off, rest="disabled")]
