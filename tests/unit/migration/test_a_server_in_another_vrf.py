"""A DNS, NTP or syslog server reached in another VRF is not a server of
the global table.

A canonical server (``dns_servers``, ``ntp_servers``,
``syslog_servers``) is an address and nothing else, and every renderer
writes it in the target's global table.  These grammars name the VRF a
server is reached in, on the line of the server (RouterOS on the line
of its NTP client as well, VyOS on the line of its NTP service only):

* IOS-XE ``ip name-server vrf <name> ...``, ``ntp server vrf <name>
  <host>`` and ``logging host <address> vrf <name>``.  The global table
  has no name there: ``vrf default`` is refused ("% IP routing table
  default does not exist"), so any VRF a line names is another table;
* EOS ``ip name-server vrf <name> <address>``, ``ntp server vrf <name>
  <host>`` and ``logging vrf <name> host <address>``, where ``vrf
  default`` is the global table (Arista prints a resolver of the
  default VRF so);
* NX-OS ``use-vrf <name>`` at the end of ``ip name-server``, ``ntp
  server`` and ``logging server``, ``use-vrf default`` the global
  table.  Which VRF a bare ``logging server`` uses is not established
  by any Cisco page, so a line that names none is read as before;
* IOS XR ``server vrf <name> <address>`` in the ``ntp`` block and
  ``logging <address> vrf <name>``, ``vrf default`` the global table;
* Junos ``routing-instance <name>`` after a ``name-server``, an ``ntp
  server`` or a ``syslog host``, or at the ``syslog`` level for every
  host that names none (a host's own first, then the level's, and with
  neither the default instance);
* RouterOS ``<address>@<vrf>`` in the ``servers=`` of ``/ip dns`` and
  of the NTP client, ``@main`` the global table ("Upstream servers
  without a VRF suffix are reached through the main routing table"),
  and the NTP client's own ``vrf=`` for every server of the client --
  one written ``@main`` included, since which VRF the client uses for
  it is not established.  The resolver's ``/ip dns vrf=`` is where it
  answers clients, and is not read;
* VyOS ``vrf <name>`` of the NTP service (``service ntp`` from 1.4,
  ``system ntp`` on 1.3), for every server of it: "Bind the NTP
  service to the specified VRF instance".  ``vrf default`` is the
  global table, as it is for a next hop.  ``system name-server`` has
  no VRF on VyOS.

Read past its VRF, a management VRF's resolver, time server or syslog
server was written in the global table on every target, where the
device may not reach it, in a job that said nothing.  It is left out,
and one section row a kind says how many (``server_elsewhere_rows``).

Each is read here from the parse, and from the OUTPUT of the plan path
the API uses onto every public codec.  The rows are typed by hand.
"""

from __future__ import annotations

import functools

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs._helpers import server_elsewhere_rows, vrf_named
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()


def _xe(*lines: str) -> str:
    return (
        "hostname r1\n!\n"
        "interface GigabitEthernet1\n ip address 192.0.2.1 255.255.255.0\n!\n"
        + "\n".join(lines) + "\n!\nend\n"
    )


def _eos(*lines: str) -> str:
    return (
        "hostname a1\n!\n"
        "interface Ethernet1\n   no switchport\n   ip address 192.0.2.1/24\n!\n"
        + "\n".join(lines) + "\n!\nend\n"
    )


def _nx(*lines: str) -> str:
    return (
        "hostname n1\n"
        "interface Ethernet1/1\n  no switchport\n  ip address 192.0.2.1/24\n"
        + "\n".join(lines) + "\n"
    )


def _xr(*lines: str) -> str:
    """A line that begins with a space goes in the ``ntp`` block."""
    block = [line for line in lines if line.startswith(" ")]
    top = [line for line in lines if not line.startswith(" ")]
    ntp = "ntp\n" + "\n".join(block) + "\n!\n" if block else ""
    return (
        "hostname x1\n"
        "interface GigabitEthernet0/0/0/0\n ipv4 address 192.0.2.1 255.255.255.0\n!\n"
        + ntp + "".join(line + "\n" for line in top) + "end\n"
    )


def _junos(*lines: str) -> str:
    return (
        "set system host-name j1\n"
        "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24\n"
        + "".join(line + "\n" for line in lines)
    )


_BUILD = {
    "cisco_iosxe_cli": _xe, "arista_eos": _eos, "cisco_nxos": _nx,
    "cisco_iosxr": _xr, "juniper_junos": _junos,
}

#: The head and the form of each codec's row, by kind of server.
_HEAD_FORM = {
    "cisco_iosxe_cli": {
        "dns": ("ip name-server", "ip name-server vrf <name> <address> ..."),
        "ntp": ("ntp server", "ntp server vrf <name> <host>"),
        "syslog": ("logging host", "logging host <address> vrf <name>"),
    },
    "arista_eos": {
        "dns": ("ip name-server", "ip name-server vrf <name> <address>"),
        "ntp": ("ntp server", "ntp server vrf <name> <host>"),
        "syslog": ("logging host", "logging vrf <name> host <address>"),
    },
    "cisco_nxos": {
        "dns": ("ip name-server", "ip name-server <address> ... use-vrf <name>"),
        "ntp": ("ntp server", "ntp server <host> use-vrf <name>"),
        "syslog": ("logging server", "logging server <address> use-vrf <name>"),
    },
    "cisco_iosxr": {
        "ntp": ("ntp", "server vrf <name> <address>"),
        "syslog": ("logging", "logging <address> vrf <name>"),
    },
    "juniper_junos": {
        "dns": ("system name-server", "routing-instance <name>"),
        "ntp": ("system ntp server", "routing-instance <name>"),
        "syslog": ("system syslog host", "routing-instance <name>, of the host or of syslog"),
    },
    "mikrotik_routeros": {
        "dns": ("/ip dns", "servers=<address>@<vrf>"),
        "ntp": ("/system ntp client", "<address>@<vrf>, or vrf=<name> other than main"),
    },
}

_KINDS = ("dns", "ntp", "syslog")


def _row(codec: str, kind: str, count: int) -> str:
    head, form = _HEAD_FORM[codec][kind]
    return (
        f"{head}: {count} server(s) reached in a VRF other than the global "
        f"table ({form}): the tree has no form for a server's VRF; not translated"
    )


def _read(codec: str, *lines: str):
    """The (kind, address) of each server the parser keeps, and its rows."""
    tree = get_codec(codec).parse(_BUILD[codec](*lines))
    kept = [
        *(("dns", s) for s in tree.dns_servers),
        *(("ntp", s) for s in tree.ntp_servers),
        *(("syslog", s) for s in tree.syslog_servers),
    ]
    return kept, tree.dropped_tier3_sections


#: Lines whose servers are reached in another VRF: (codec, kind, line,
#: how many servers).  No two lines of a codec name one address, so
#: that the lines of a codec together count each.
_ELSEWHERE = [
    ("cisco_iosxe_cli", "dns", "ip name-server vrf Mgmt-vrf 198.51.100.1", 1),
    ("cisco_iosxe_cli", "dns", "ip name-server vrf Mgmt-vrf 198.51.100.2 198.51.100.3", 2),
    ("cisco_iosxe_cli", "ntp", "ntp server vrf Mgmt-vrf 198.51.100.4", 1),
    ("cisco_iosxe_cli", "ntp", "ntp server vrf Mgmt-vrf 198.51.100.5 prefer", 1),
    ("cisco_iosxe_cli", "syslog", "logging host 198.51.100.6 vrf Mgmt-vrf", 1),
    ("cisco_iosxe_cli", "syslog",
     "logging host 198.51.100.7 vrf Mgmt-vrf transport udp port 514", 1),
    ("cisco_iosxe_cli", "syslog", "logging vrf Mgmt-vrf host 198.51.100.8", 1),
    ("arista_eos", "dns", "ip name-server vrf MGMT 198.51.100.1", 1),
    ("arista_eos", "ntp", "ntp server vrf MGMT 198.51.100.2", 1),
    ("arista_eos", "ntp", "ntp server vrf MGMT 198.51.100.3 prefer iburst", 1),
    ("arista_eos", "syslog", "logging vrf MGMT host 198.51.100.4", 1),
    ("arista_eos", "syslog", "logging vrf MGMT host 198.51.100.5 514", 1),
    ("cisco_nxos", "dns", "ip name-server 198.51.100.1 use-vrf management", 1),
    ("cisco_nxos", "dns", "ip name-server 198.51.100.2 198.51.100.3 use-vrf management", 2),
    ("cisco_nxos", "ntp", "ntp server 198.51.100.4 use-vrf management", 1),
    ("cisco_nxos", "ntp", "ntp server 198.51.100.5 prefer use-vrf management", 1),
    ("cisco_nxos", "syslog", "logging server 198.51.100.6 6 use-vrf management", 1),
    ("cisco_nxos", "syslog",
     "logging server 198.51.100.7 5 use-vrf management facility local7", 1),
    ("cisco_iosxr", "ntp", " server vrf MGMT 198.51.100.1", 1),
    ("cisco_iosxr", "ntp", " server vrf MGMT 198.51.100.2 prefer", 1),
    ("cisco_iosxr", "syslog", "logging 198.51.100.3 vrf MGMT", 1),
    ("cisco_iosxr", "syslog", "logging 198.51.100.4 vrf MGMT severity info port 514", 1),
    ("juniper_junos", "dns", "set system name-server 198.51.100.1 routing-instance mgmt_junos", 1),
    ("juniper_junos", "ntp",
     "set system ntp server 198.51.100.2 routing-instance mgmt_junos", 1),
    # One server, stated on two lines, is in the instance.
    ("juniper_junos", "ntp",
     "set system ntp server 198.51.100.3 prefer\n"
     "set system ntp server 198.51.100.3 routing-instance mgmt_junos", 1),
    ("juniper_junos", "syslog",
     "set system syslog host 198.51.100.4 routing-instance mgmt_junos", 1),
]

#: Lines whose servers are of the global table: (codec, line, what is
#: read).
_OWN = [
    ("cisco_iosxe_cli", "ip name-server 203.0.113.1 203.0.113.2",
     [("dns", "203.0.113.1"), ("dns", "203.0.113.2")]),
    ("cisco_iosxe_cli", "ntp server 203.0.113.3 prefer", [("ntp", "203.0.113.3")]),
    ("cisco_iosxe_cli", "logging host 203.0.113.4 transport udp port 514",
     [("syslog", "203.0.113.4")]),
    ("cisco_iosxe_cli", "logging 203.0.113.5", [("syslog", "203.0.113.5")]),
    ("arista_eos", "ip name-server vrf default 203.0.113.1", [("dns", "203.0.113.1")]),
    ("arista_eos", "ip name-server 203.0.113.2", [("dns", "203.0.113.2")]),
    ("arista_eos", "ntp server vrf default 203.0.113.3", [("ntp", "203.0.113.3")]),
    ("arista_eos", "ntp server 203.0.113.4 prefer", [("ntp", "203.0.113.4")]),
    ("arista_eos", "logging vrf default host 203.0.113.5", [("syslog", "203.0.113.5")]),
    ("arista_eos", "logging host 203.0.113.6", [("syslog", "203.0.113.6")]),
    ("cisco_nxos", "ip name-server 203.0.113.1 use-vrf default", [("dns", "203.0.113.1")]),
    ("cisco_nxos", "ip name-server 203.0.113.2", [("dns", "203.0.113.2")]),
    ("cisco_nxos", "ntp server 203.0.113.3 prefer use-vrf default", [("ntp", "203.0.113.3")]),
    ("cisco_nxos", "ntp server 203.0.113.4", [("ntp", "203.0.113.4")]),
    ("cisco_nxos", "logging server 203.0.113.5 6 use-vrf default facility local0",
     [("syslog", "203.0.113.5")]),
    # The VRF of a bare ``logging server`` is not established: read as before.
    ("cisco_nxos", "logging server 203.0.113.6", [("syslog", "203.0.113.6")]),
    ("cisco_iosxr", "domain name-server 203.0.113.1", [("dns", "203.0.113.1")]),
    ("cisco_iosxr", " server 203.0.113.2", [("ntp", "203.0.113.2")]),
    ("cisco_iosxr", " server vrf default 203.0.113.3 prefer", [("ntp", "203.0.113.3")]),
    ("cisco_iosxr", "logging 203.0.113.4 vrf default severity info",
     [("syslog", "203.0.113.4")]),
    ("cisco_iosxr", "logging 203.0.113.5", [("syslog", "203.0.113.5")]),
    ("juniper_junos", "set system name-server 203.0.113.1", [("dns", "203.0.113.1")]),
    ("juniper_junos", "set system ntp server 203.0.113.2 prefer", [("ntp", "203.0.113.2")]),
    ("juniper_junos", "set system syslog host 203.0.113.3 any any",
     [("syslog", "203.0.113.3")]),
]

#: The row a Junos server's ``prefer`` has: no parser keeps it, and the
#: Junos one says so, whichever table the server is reached in.
_PREFER = "set system ntp server <address> prefer"


def _preferred(codec: str, *lines: str) -> list[str]:
    said = codec == "juniper_junos" and any("ntp server" in line and "prefer" in line for line in lines)
    return [_PREFER] if said else []


class TestTheParse:
    @pytest.mark.parametrize(("codec", "kind", "line", "count"), _ELSEWHERE)
    def test_it_is_left_out_and_counted(
        self, codec: str, kind: str, line: str, count: int,
    ) -> None:
        kept, rows = _read(codec, line)
        assert kept == []
        assert rows == [_row(codec, kind, count), *_preferred(codec, line)]

    @pytest.mark.parametrize(("codec", "line", "read"), _OWN)
    def test_the_global_table_is_read(self, codec: str, line: str, read: list) -> None:
        kept, rows = _read(codec, line)
        assert kept == read
        assert rows == _preferred(codec, line)

    @pytest.mark.parametrize("codec", sorted(_BUILD))
    def test_one_row_a_kind_counts_them_all(self, codec: str) -> None:
        lines = [line for c, _k, line, _n in _ELSEWHERE if c == codec]
        own = [line for c, line, _r in _OWN if c == codec]
        kept, rows = _read(codec, *lines, *own)
        assert sorted(kept) == sorted(r for c, _l, read in _OWN if c == codec for r in read)
        counts = dict.fromkeys(_KINDS, 0)
        for c, kind, _line, count in _ELSEWHERE:
            if c == codec:
                counts[kind] += count
        assert rows == [
            *(_row(codec, kind, counts[kind]) for kind in _KINDS if counts[kind]),
            *_preferred(codec, *lines, *own),
        ]

    @pytest.mark.parametrize(("codec", "line"), [
        ("cisco_iosxe_cli", "logging host 198.51.100.9 vrf Mgmt-vrf"),
        ("arista_eos", "ntp server vrf MGMT 198.51.100.9"),
        ("cisco_nxos", "ntp server 198.51.100.9 use-vrf management"),
        ("cisco_iosxr", "logging 198.51.100.9 vrf MGMT"),
        ("juniper_junos", "set system syslog host 198.51.100.9 routing-instance mgmt_junos"),
    ])
    def test_a_server_said_twice_is_counted_once(self, codec: str, line: str) -> None:
        kept, rows = _read(codec, line, line)
        assert kept == []
        assert len(rows) == 1 and ": 1 server(s)" in rows[0]

    def test_the_syslog_level_puts_every_host_that_names_none_in_its_instance(self) -> None:
        kept, rows = _read(
            "juniper_junos",
            "set system syslog host 198.51.100.1 any any",
            "set system syslog host 198.51.100.2 routing-instance other",
            "set system syslog routing-instance mgmt_junos",
            "set system name-server 203.0.113.1",
        )
        assert kept == [("dns", "203.0.113.1")]
        assert rows == [_row("juniper_junos", "syslog", 2)]

    def test_the_row_is_a_section(self) -> None:
        """The server is in force on the source: its row is not one of
        a statement left out."""
        assert not is_left_out_row(_row("cisco_nxos", "ntp", 2))

    def test_the_helper_writes_the_row_typed_here(self) -> None:
        head, form = _HEAD_FORM["arista_eos"]["syslog"]
        assert server_elsewhere_rows(head, 3, form) == [_row("arista_eos", "syslog", 3)]
        assert server_elsewhere_rows(head, 0, form) == []

    @pytest.mark.parametrize(("words", "found"), [
        (["logging", "host", "192.0.2.1", "vrf", "A"], "A"),
        (["logging", "host", "192.0.2.1", "VRF", "A"], "A"),
        (["logging", "host", "192.0.2.1", "vrf"], ""),
        (["logging", "host", "192.0.2.1"], None),
        (["ntp", "server", "192.0.2.1", "use-vrf", "B", "vrf", "A"], "B"),
    ])
    def test_vrf_named(self, words: list[str], found: str | None) -> None:
        assert vrf_named(words, frozenset({"vrf", "use-vrf"})) == found


@functools.cache
def _job(source: str, text: str, target: str) -> MigrationJob:
    """*text* onto *target*, as the plan endpoints run it."""
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, f"{source} -> {target}: {job.error}"
    return job


def _pair(codec: str) -> str:
    """One server of each kind reached in another VRF (198.51.100.0/24)
    and one of each of the global table (203.0.113.0/24)."""
    elsewhere = {}
    for c, kind, line, count in _ELSEWHERE:
        if c == codec and count == 1 and "\n" not in line:
            elsewhere.setdefault(kind, line)
    own = [line for c, line, _r in _OWN if c == codec]
    return _BUILD[codec](*elsewhere.values(), *own)


class TestTheOutput:
    @pytest.mark.parametrize("target", PUBLIC)
    @pytest.mark.parametrize("source", sorted(_BUILD))
    def test_no_output_has_it(self, source: str, target: str) -> None:
        job = _job(source, _pair(source), target)
        assert "198.51.100." not in job.rendered, target
        for kind in _HEAD_FORM[source]:
            assert _row(source, kind, 1) in job.dropped_tier3_sections, (target, kind)

    @pytest.mark.parametrize("source", sorted(_BUILD))
    def test_the_servers_of_the_global_table_are_written(self, source: str) -> None:
        """Onto its own codec, every server of the global table is in
        the output."""
        rendered = _job(source, _pair(source), source).rendered
        for _c, _line, read in (o for o in _OWN if o[0] == source):
            for _kind, address in read:
                assert address in rendered, address


def _ros(*sections: str) -> str:
    return (
        "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n"
        "/system identity\nset name=m1\n"
        "/ip address\nadd address=192.0.2.1/24 interface=ether1\n"
        + "".join(section + "\n" for section in sections)
    )


#: RouterOS texts: (the sections, what is read, the count of each
#: kind's row).  On RouterOS a later ``set servers=`` is the whole
#: list, and the client's ``vrf=`` is for every server of the client,
#: so the forms are whole texts, not lines a test may join.
_ROUTEROS = [
    pytest.param(
        ["/ip dns", "set servers=198.51.100.1@mgmt,203.0.113.1,203.0.113.2@main"],
        [("dns", "203.0.113.1"), ("dns", "203.0.113.2")], {"dns": 1},
        id="dns-a-vrf-and-main",
    ),
    pytest.param(
        ["/ip dns", "set servers=2001:db8::1@mgmt"], [], {"dns": 1},
        id="dns-ipv6-in-a-vrf",
    ),
    pytest.param(
        ["/ip dns", "set servers=198.51.100.1@mgmt", "set servers=203.0.113.1"],
        [("dns", "203.0.113.1")], {},
        id="dns-a-later-set-is-the-list",
    ),
    pytest.param(
        ["/ip dns", "set allow-remote-requests=yes vrf=mgmt servers=203.0.113.1"],
        [("dns", "203.0.113.1")], {},
        id="dns-the-resolvers-vrf-is-where-it-answers",
    ),
    pytest.param(
        ["/system ntp client", "set enabled=yes servers=198.51.100.2@mgmt,203.0.113.3"],
        [("ntp", "203.0.113.3")], {"ntp": 1},
        id="ntp-a-server-in-a-vrf",
    ),
    pytest.param(
        ["/system ntp client", "set enabled=yes vrf=mgmt",
         "/system ntp client servers", "add address=198.51.100.3",
         "add address=198.51.100.4@main"],
        [], {"ntp": 2},
        id="ntp-the-clients-vrf-is-every-servers",
    ),
    pytest.param(
        ["/system ntp client servers", "add address=198.51.100.5",
         "/system ntp client", "set enabled=yes vrf=mgmt"],
        [], {"ntp": 1},
        id="ntp-the-clients-vrf-stated-after-its-servers",
    ),
    pytest.param(
        ["/system ntp client", "set enabled=yes vrf=main servers=203.0.113.4@main"],
        [("ntp", "203.0.113.4")], {},
        id="ntp-main-is-the-global-table",
    ),
    pytest.param(
        ["/system ntp client", "set enabled=yes servers=198.51.100.6@mgmt",
         "/system ntp client servers", "add address=198.51.100.6@mgmt"],
        [], {"ntp": 1},
        id="ntp-a-server-said-twice-is-counted-once",
    ),
    pytest.param(
        ["/system ntp client", "set enabled=yes primary-ntp=198.51.100.7@mgmt"],
        [], {"ntp": 1},
        id="ntp-routeros-6-slot",
    ),
]


class TestRouterOS:
    @pytest.mark.parametrize(("sections", "read", "counts"), _ROUTEROS)
    def test_the_parse(self, sections: list[str], read: list, counts: dict) -> None:
        tree = get_codec("mikrotik_routeros").parse(_ros(*sections))
        kept = [
            *(("dns", s) for s in tree.dns_servers),
            *(("ntp", s) for s in tree.ntp_servers),
        ]
        assert kept == read
        assert tree.dropped_tier3_sections == [
            _row("mikrotik_routeros", kind, counts[kind]) for kind in ("dns", "ntp")
            if kind in counts
        ]

    _TEXT = _ros(
        "/ip dns", "set servers=198.51.100.1@mgmt,203.0.113.1",
        "/system ntp client", "set enabled=yes servers=198.51.100.2@mgmt,203.0.113.2",
    )

    @pytest.mark.parametrize("target", PUBLIC)
    def test_no_output_has_it(self, target: str) -> None:
        job = _job("mikrotik_routeros", self._TEXT, target)
        assert "198.51.100." not in job.rendered, target
        for kind in ("dns", "ntp"):
            assert _row("mikrotik_routeros", kind, 1) in job.dropped_tier3_sections, kind

    def test_the_servers_of_the_global_table_are_written(self) -> None:
        rendered = _job("mikrotik_routeros", self._TEXT, "mikrotik_routeros").rendered
        assert "set servers=203.0.113.1" in rendered.splitlines()
        assert "set enabled=yes servers=203.0.113.2" in rendered.splitlines()


def _vyos(*lines: str) -> str:
    return (
        "set system host-name v1\n"
        "set interfaces ethernet eth0 address '192.0.2.1/24'\n"
        + "".join(line + "\n" for line in lines)
    )


_VYOS_BLOCK = """system {
    host-name v1
}
interfaces {
    ethernet eth0 {
        address 192.0.2.1/24
    }
}
service {
    ntp {
        server 198.51.100.5 {
        }
        vrf mgmt
    }
}
"""


def _vyos_row(root: str, count: int) -> str:
    return (
        f"{root} ntp: {count} server(s) reached in a VRF other than the global "
        "table (vrf <name>): the tree has no form for a server's VRF; not translated"
    )


#: VyOS texts: (the text, what is read, the count of each root's row).
#: The ``vrf`` of a service is for every server of it, so the forms are
#: whole texts.
_VYOS = [
    pytest.param(
        _vyos("set service ntp server 198.51.100.1", "set service ntp server 198.51.100.2",
              "set service ntp vrf mgmt"),
        [], {"service": 2}, id="service-ntp-vrf",
    ),
    pytest.param(
        _vyos("set service ntp vrf mgmt", "set service ntp server 198.51.100.3"),
        [], {"service": 1}, id="the-vrf-stated-before-the-servers",
    ),
    pytest.param(
        _vyos("set system ntp server 198.51.100.4", "set system ntp vrf mgmt"),
        [], {"system": 1}, id="system-ntp-vrf-of-1.3",
    ),
    pytest.param(_VYOS_BLOCK, [], {"service": 1}, id="block-form"),
    pytest.param(
        _vyos("set service ntp server 203.0.113.1", "set service ntp vrf default"),
        [("ntp", "203.0.113.1")], {}, id="default-is-the-global-table",
    ),
    pytest.param(
        _vyos("set service ntp server 203.0.113.2"), [("ntp", "203.0.113.2")], {},
        id="no-vrf",
    ),
]


class TestVyOS:
    @pytest.mark.parametrize(("text", "read", "counts"), _VYOS)
    def test_the_parse(self, text: str, read: list, counts: dict) -> None:
        tree = get_codec("vyos").parse(text)
        kept = [
            *(("dns", s) for s in tree.dns_servers),
            *(("ntp", s) for s in tree.ntp_servers),
        ]
        assert kept == read
        assert tree.dropped_tier3_sections == [
            _vyos_row(root, counts[root]) for root in ("system", "service")
            if root in counts
        ]

    _TEXT = _vyos("set service ntp server 198.51.100.1", "set service ntp vrf mgmt")

    @pytest.mark.parametrize("target", PUBLIC)
    def test_no_output_has_it(self, target: str) -> None:
        job = _job("vyos", self._TEXT, target)
        assert "198.51.100." not in job.rendered, target
        assert _vyos_row("service", 1) in job.dropped_tier3_sections

    def test_the_servers_of_the_global_table_are_written(self) -> None:
        text = _vyos("set service ntp server 203.0.113.1", "set service ntp vrf default")
        assert "203.0.113.1" in _job("vyos", text, "vyos").rendered
