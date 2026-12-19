"""A trap host sent in another VRF, or to another port, is not written as one sent in the global table to port 162.

IOS-XE, EOS, NX-OS and OS10 write a host's VRF and UDP port on its
``snmp-server host`` line (IOS-XE: ``snmp-server host <address> [vrf
<name>] ... <community> [udp-port <port>]``, "The default is 162";
NX-OS prints ``use-vrf <name>`` and ``filter-vrf <name>`` on lines of
their own).  The tree holds neither: every renderer writes a host in
the target's global table, to port 162.  The shared reader of the four
(``host_line_trap_host``) passed over ``vrf <name>`` and stopped at the
community, so a host in a management VRF, or one listening on another
port, was written onto every target where its traps reach nothing, in a
job that said nothing.  Such a line is now not read: it is a row of the
parse, as on AOS-CX, whose parser reads only a host line that names no
port and no VRF.  On NX-OS a ``use-vrf`` line other than ``default``,
or a ``filter-vrf`` line, sends the host its other line states, and that
line is not read either.

What is the global table on such a line is the platform's to say: EOS
and NX-OS call it ``default``.  IOS-XE gives it no name there, and no
Dell page read names it on an OS10 host line, so on those two every VRF
a line names is another.

The forms are typed by hand from each grammar, with what each states.
An IOS-XE config with a host in a VRF is sent onto every public codec,
and the host's address is looked for in the OUTPUT as text: it is in no
line, and the host beside it, in the global table, is.  The check is
handed the reader with the rule taken out, and fails.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs import _helpers
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

HERE = "192.0.2.51"
THERE = "192.0.2.52"

#: Host lines of each grammar after ``snmp-server host <address>``, and
#: the community each is read with, or ``None`` for a line that is not
#: read (a row).  Typed by hand.
FORMS: dict[str, list[tuple[str, str | None]]] = {
    "cisco_iosxe_cli": [
        ("version 2c fakeComm", "fakeComm"),
        ("traps version 2c fakeComm udp-port 162 config", "fakeComm"),
        # A host sent informs is no host (the tree holds no host's kind
        # of notification).
        ("informs version 2c fakeComm udp-port 162", None),
        ("vrf Mgmt-intf version 2c fakeComm", None),
        ("VRF Mgmt-intf version 2c fakeComm", None),
        # IOS-XE gives the global table no name on a host line.
        ("vrf default version 2c fakeComm", None),
        ("version 2c fakeComm udp-port 1162", None),
        ("fakeComm udp-port 1162 config", None),
        # A port keyword with no port says another port, not which.
        ("version 2c fakeComm udp-port", None),
        # The form a committed input prints (an NX-OS line in an IOS-XE text).
        ("use-vrf management", None),
        ("vrf mgmt", None),
    ],
    "arista_eos": [
        ("version 2c fakeComm", "fakeComm"),
        ("vrf default version 2c fakeComm", "fakeComm"),
        ("vrf DEFAULT traps version 2c fakeComm", "fakeComm"),
        ("vrf DEFAULT informs version 2c fakeComm", None),
        ("version 2c fakeComm udp-port 162", "fakeComm"),
        ("vrf MGMT version 2c fakeComm", None),
        ("vrf MGMT informs version 3 auth fakeV3User", None),
        ("version 2c fakeComm udp-port 1162", None),
    ],
    "cisco_nxos": [
        ("traps version 2c fakeComm", "fakeComm"),
        ("traps version 2c fakeComm udp-port 162", "fakeComm"),
        ("traps version 2c fakeComm udp-port 1162", None),
        ("informs version 3 priv fakeV3User udp-port 1162", None),
        ("use-vrf management", None),
        ("use-vrf default", None),
        ("filter-vrf management", None),
    ],
    "dell_os10": [
        ("traps version 2c fakeComm", "fakeComm"),
        ("traps version 2c fakeComm udp-port 162", "fakeComm"),
        ("traps version 2c fakeComm udp-port 1162", None),
        ("traps version 3 priv fakeV3User udp-port 1162", None),
        ("traps version 2c fakeComm vrf management", None),
        ("traps version 2c fakeComm vrf default", None),
    ],
}

_CASES = [
    pytest.param(codec, rest, want, id=f"{codec}-{rest}")
    for codec, forms in FORMS.items()
    for rest, want in forms
]


@pytest.mark.parametrize(("codec", "rest", "want"), _CASES)
def test_each_grammar_reads_only_a_host_in_the_global_table(
    codec: str, rest: str, want: str | None,
) -> None:
    tree = get_codec(codec).parse(f"hostname r1\nsnmp-server host {HERE} {rest}\n")
    hosts = tree.snmp.trap_hosts if tree.snmp else []
    if want is None:
        assert hosts == []
        assert "snmp-server host" in tree.dropped_tier3_sections
        return
    assert [(h.address, h.community) for h in hosts] == [(HERE, want)]
    assert "snmp-server host" not in tree.dropped_tier3_sections


#: NX-OS prints a host's VRF on a line of its own, beside the line that
#: says what the host is sent: the lines after ``snmp-server host
#: <address>``, in the order given, and the community the host is read
#: with, or ``None`` where it is not read.  A ``use-vrf`` line for the
#: host on another port leaves the host on 162 where it is.  Typed by
#: hand.
NXOS_LINES: list[tuple[list[str], str | None]] = [
    (["traps version 2c fakeComm", "use-vrf management"], None),
    (["use-vrf management", "traps version 2c fakeComm"], None),
    (["traps version 2c fakeComm", "filter-vrf management"], None),
    (["traps version 2c fakeComm", "use-vrf management udp-port 162"], None),
    (["traps version 2c fakeComm", "use-vrf default"], "fakeComm"),
    (["traps version 2c fakeComm", "use-vrf management udp-port 1162"], "fakeComm"),
]


def _nxos_hosts(lines: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    text = "hostname r1\n" + "".join(f"snmp-server host {HERE} {rest}\n" for rest in lines)
    tree = get_codec("cisco_nxos").parse(text)
    hosts = tree.snmp.trap_hosts if tree.snmp else []
    return [(h.address, h.community) for h in hosts], tree.dropped_tier3_sections


@pytest.mark.parametrize(("lines", "want"), NXOS_LINES, ids=[" + ".join(x[0]) for x in NXOS_LINES])
def test_an_nxos_host_goes_where_its_vrf_line_sends_it(lines: list[str], want: str | None) -> None:
    hosts, rows = _nxos_hosts(lines)
    assert hosts == ([] if want is None else [(HERE, want)])
    # The VRF line is a row either way; the host's own line is one where
    # the host is not read.
    assert "snmp-server host" in rows


def test_the_nxos_check_fails_without_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    from netcanon.migration.codecs.cisco_nxos import parse as nx_parse
    monkeypatch.setattr(nx_parse, "_hosts_sent_elsewhere", lambda raw: frozenset())
    assert _nxos_hosts(NXOS_LINES[0][0])[0] == [(HERE, "fakeComm")]


def test_the_four_grammars_are_the_reader_s_callers() -> None:
    """Every parser that reads a host through the shared reader has
    forms here: a fifth would read a VRF by the default it is given."""
    root = Path(_helpers.__file__).parent
    callers = {
        path.parent.name for path in root.glob("*/parse.py")
        if "host_line_trap_host(" in path.read_text(encoding="utf-8")
    }
    assert callers == set(FORMS)


# --- onto every public codec ----------------------------------------------

SOURCE = (
    "hostname r1\n"
    "!\n"
    "snmp-server community fakeComm RO\n"
    f"snmp-server host {HERE} version 2c fakeComm\n"
    f"snmp-server host {THERE} vrf Mgmt-intf version 2c fakeComm\n"
    "!\n"
    "end\n"
)

PUBLIC = sorted(list_public_codecs())

#: The targets that write no trap host at all: the host in the global
#: table is in no line of theirs either.
WRITE_NO_HOST = frozenset({"cisco_iosxe"})


def _naming(out: str, address: str) -> list[str]:
    pattern = re.compile(rf"(?<![\d.]){re.escape(address)}(?![\d.])")
    return [ln for ln in out.splitlines() if pattern.search(ln)]


def _problems(target: str, rendered: str) -> list[str]:
    problems = []
    if _naming(rendered, THERE):
        problems.append(f"{THERE} is in the output")
    if target not in WRITE_NO_HOST and not _naming(rendered, HERE):
        problems.append(f"{HERE} is not in the output")
    return problems


@pytest.mark.parametrize("target", PUBLIC)
def test_a_host_in_another_vrf_is_in_no_output(target: str) -> None:
    job = run_plan(get_codec("cisco_iosxe_cli"), get_codec(target), SOURCE)
    assert job.rendered is not None, job.error
    assert _problems(target, job.rendered) == []
    assert "snmp-server host" in job.dropped_tier3_sections


def test_the_check_fails_on_the_reader_as_it_was(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_helpers, "_sent_elsewhere", lambda words, default_vrf: False)
    job = run_plan(get_codec("cisco_iosxe_cli"), get_codec("arista_eos"), SOURCE)
    assert job.rendered is not None, job.error
    assert _problems("arista_eos", job.rendered) == [f"{THERE} is in the output"]
