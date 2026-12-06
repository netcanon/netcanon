"""A DHCP client is read on AOS-S, NX-OS and OS10.

An interface that takes its IPv4 address from a DHCP server is
``ip address dhcp`` on NX-OS and OS10, and ``ip address dhcp-bootp`` in
a ``vlan`` stanza on AOS-S (a switch's factory configuration has it in
VLAN 1).  None of the three parsers read it: the interface came out
with no address -- from AOS-S no interface was made at all -- in jobs
that said ``completed`` and nothing more, onto the platform itself
included.

Held here: the tree of each form, typed by hand; every public codec as
a target, where the client comes back, or the job lists the path as
lost, or the job is not ``completed``; and every committed input of the
three, read by a reader of its own.  Each check is handed the parser
with the read taken out, and fails.  (NX-OS writes no DHCP client, and
its matrix declares the path: that half is a limitation the job
states.  AOS-S and OS10 write one: ``test_a_dhcp_client_is_written.py``.)
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs.aruba_aoss import parse as aoss_parse
from netcanon.migration.codecs.cisco_nxos import parse as nxos_parse
from netcanon.migration.codecs.dell_os10 import parse as os10_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: An interface that is a DHCP client and one that has an address, in
#: each grammar.  The NX-OS client is typed on the management port:
#: that an NX-OS VLAN interface takes one is not established here.
TEXTS = {
    "aruba_aoss": (
        "hostname sw\n"
        "vlan 1\n   name DEFAULT_VLAN\n   untagged 1-3\n   no ip address\n   exit\n"
        "vlan 20\n   name V20\n   untagged 4\n   ip address dhcp-bootp\n   exit\n"
        "vlan 30\n   name V30\n   tagged 4\n   ip address 10.3.0.1 255.255.255.0\n   exit\n"
    ),
    "cisco_nxos": (
        "hostname sw\n"
        "interface mgmt0\n  vrf member management\n  ip address dhcp\n"
        "interface Ethernet1/1\n  no switchport\n  ip address 10.3.0.1/24\n  no shutdown\n"
    ),
    "dell_os10": (
        "hostname sw\ninterface vlan20\n no shutdown\n ip address dhcp\n!\n"
        "interface vlan30\n no shutdown\n ip address 10.3.0.1/24\n!\n"
    ),
}

#: The interfaces each text makes a DHCP client, typed by hand.
CLIENTS = {
    "aruba_aoss": {"Vlan20"},
    "cisco_nxos": {"mgmt0"},
    "dell_os10": {"vlan20"},
}

#: Where EOS writes each client, typed by hand.
ON_EOS = {
    "aruba_aoss": "Vlan20",
    "cisco_nxos": "Management1",
    "dell_os10": "Vlan20",
}

#: Each parser's read, taken out by a test.
_READ = {
    "aruba_aoss": (aoss_parse, "_IP_ADDR_DHCP_RE"),
    "cisco_nxos": (nxos_parse, "_IP_DHCP_RE"),
    "dell_os10": (os10_parse, "_IP_DHCP_RE"),
}

_PATH = "/interfaces/interface/dhcp-client"


def _take_the_read_out(monkeypatch, source: str) -> None:
    module, name = _READ[source]
    monkeypatch.setattr(module, name, re.compile(r"(?!)"))


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------


def _check_the_tree(source: str) -> None:
    tree = get_codec(source).parse(TEXTS[source])
    assert {i.name for i in tree.interfaces if i.dhcp_client} == CLIENTS[source], source
    # The VLAN with an address keeps it, and is no client.
    static = [
        i for i in tree.interfaces
        if [(a.ip, a.prefix_length) for a in i.ipv4_addresses] == [("10.3.0.1", 24)]
    ]
    assert len(static) == 1 and not static[0].dhcp_client, source
    # On AOS-S a VLAN with no address and no client is given no interface.
    assert "Vlan1" not in {i.name for i in tree.interfaces}, source


@pytest.mark.parametrize("source", sorted(TEXTS))
def test_the_tree(source: str) -> None:
    _check_the_tree(source)


def test_a_negated_line_is_no_client() -> None:
    """OS10 prints ``no ip address dhcp`` on a management port that has
    an address; it is not a client."""
    tree = get_codec("dell_os10").parse(
        "hostname sw\ninterface mgmt1/1/1\n no shutdown\n no ip address dhcp\n"
        " ip address 10.9.9.9/24\n!\n",
    )
    assert [(i.name, i.dhcp_client) for i in tree.interfaces] == [("mgmt1/1/1", False)]


def test_nxos_options_are_the_client() -> None:
    """Options after ``dhcp`` name nothing the tree holds; the interface
    is still a client."""
    tree = get_codec("cisco_nxos").parse(
        "hostname sw\ninterface mgmt0\n  ip address dhcp client-id mgmt0\n",
    )
    assert [(i.name, i.dhcp_client) for i in tree.interfaces] == [("mgmt0", True)]


@pytest.mark.parametrize("source", sorted(TEXTS))
def test_the_tree_check_fails_without_the_read(source: str, monkeypatch) -> None:
    _take_the_read_out(monkeypatch, source)
    with pytest.raises(AssertionError):
        _check_the_tree(source)


# ---------------------------------------------------------------------------
# Every public codec as a target
# ---------------------------------------------------------------------------


def _said(job) -> bool:
    report = job.validation
    return report is not None and any(
        entry.path == _PATH for entry in [*report.lossy_paths, *report.unsupported_paths]
    )


def _check_onto(source: str, target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), TEXTS[source], port_rename_map={},
    )
    back = bool(job.rendered) and any(
        i.dhcp_client for i in get_codec(target).parse(job.rendered).interfaces
    )
    if not back:
        assert job.status.value != "completed" or _said(job), (source, target)


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize("source", sorted(TEXTS))
def test_no_completed_job_hides_the_client(source: str, target: str) -> None:
    _check_onto(source, target)


@pytest.mark.parametrize("source", sorted(TEXTS))
def test_onto_eos_the_client_comes_back(source: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("arista_eos"), TEXTS[source], port_rename_map={},
    )
    name = ON_EOS[source]
    assert re.search(rf"^interface {name}\n(?:[ ]+.*\n)*?[ ]+ip address dhcp$", job.rendered, re.M)


@pytest.mark.parametrize("source", sorted(TEXTS))
def test_the_target_check_fails_without_the_read(source: str, monkeypatch) -> None:
    # EOS writes a DHCP client and declares nothing: a client the parser
    # did not read is lost in a job that says ``completed``.
    _take_the_read_out(monkeypatch, source)
    with pytest.raises(AssertionError):
        _check_onto(source, "arista_eos")


# ---------------------------------------------------------------------------
# The committed inputs, read by a reader of their own
# ---------------------------------------------------------------------------

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "real"
_SUFFIXES = {".txt", ".cfg", ".conf"}

#: The client's line in each grammar.
_FORM = {
    "aruba_aoss": re.compile(r"^[ \t]*ip address dhcp-bootp[ \t]*$"),
    "cisco_nxos": re.compile(r"^[ \t]+ip address dhcp(?:[ \t]|$)"),
    "dell_os10": re.compile(r"^[ \t]+ip address dhcp[ \t]*$"),
}


def _stated(source: str, text: str) -> tuple[set[str], int]:
    """The interfaces whose stanza states the client, by the header the
    line is under, lower-cased; and how many lines are in an AOS-S
    ``oobm`` stanza, which the parser reads none of and says in a row."""
    names: set[str] = set()
    in_oobm = 0
    header = ""
    for line in text.splitlines():
        if _FORM[source].match(line):
            if source == "aruba_aoss":
                m = re.fullmatch(r"vlan[ \t]+(\d+)", header)
                if header == "oobm":
                    in_oobm += 1
                    continue
                assert m, (source, header)
                names.add(f"vlan{m.group(1)}")
            else:
                m = re.fullmatch(r"interface[ \t]+(\S.*)", header)
                assert m, (source, header)
                names.add("".join(m.group(1).split()).lower())
            continue
        if line[:1] not in ("", " ", "\t"):
            header = line.strip()
    return names, in_oobm


def _check_committed(source: str) -> int:
    seen = 0
    for path in sorted((_FIXTURES / source).rglob("*")):
        if not path.is_file() or path.suffix not in _SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        names, in_oobm = _stated(source, text)
        if not names and not in_oobm:
            continue
        tree = get_codec(source).parse(text)
        got = {i.name.lower() for i in tree.interfaces if i.dhcp_client}
        assert got == names, (source, path.name)
        if in_oobm:
            assert "oobm" in [str(row) for row in tree.dropped_tier3_sections], path.name
        seen += len(names) + in_oobm
    return seen


def test_every_committed_input() -> None:
    seen = {source: _check_committed(source) for source in sorted(TEXTS)}
    # A reader that finds no line passes: the inputs that hold one.
    assert seen["aruba_aoss"] > 0 and seen["dell_os10"] > 0, seen


@pytest.mark.parametrize("source", ["aruba_aoss", "dell_os10"])
def test_the_committed_check_fails_without_the_read(source: str, monkeypatch) -> None:
    _take_the_read_out(monkeypatch, source)
    with pytest.raises(AssertionError):
        _check_committed(source)
