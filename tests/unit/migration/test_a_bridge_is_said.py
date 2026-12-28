"""A bridge is named with its ports, and the job is ``partial``.

No output says which ports a RouterOS or VyOS bridge connects.  Up to
0.8.2 nothing said so, and a job could say ``completed``.
Each case is asked of the whole job, onto every public codec, and the
ports are first looked for in the tree, so that a case whose ports were
never read cannot pass.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, holds_the_job
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.codecs.test_xml_text import INPUTS
from tests.unit.migration.test_run_plan_checked_names import without_bridge_ports

_ROS, _VYOS = "mikrotik_routeros", "vyos"
_TARGETS = sorted(list_public_codecs())
_BY_HAND = "which is not translated: connect them on the target by hand, as the source does"
_ADDRESS = "is not translated: write it on the target by hand"
_HOLDS = "; the job is partial for this"

_ETHERNET = "/interface ethernet\n" + "".join(
    f"set [ find default-name=ether{n} ] comment=p{n}\n" for n in (1, 2, 3)
)


def _ros(ports: str, bridges: str = "add name=br-a\n", more: str = "") -> str:
    return (
        "/system identity\nset name=r1\n" + _ETHERNET
        + (f"/interface bridge\n{bridges}" if bridges else "")
        + (f"/interface bridge port\n{ports}" if ports else "") + more
    )


def _vyos(*lines: str) -> str:
    """A set-form text with two ports and *lines* of ``interfaces``."""
    return "".join(f"set interfaces {line}\n" for line in (
        "ethernet eth1 description p1", "ethernet eth2 description p2", *lines,
    ))


_VYOS_BRACES = """interfaces {
    bridge br0 {
        address 192.0.2.1/24
        member {
            interface eth1 {
            }
            interface eth2 { }
        }
        vif 10 {
            address 198.51.100.1/24
        }
    }
    ethernet eth1 {
    }
    ethernet eth2 {
    }
}
"""

#: By case: the source, the text, the ports to find in the tree, and the
#: rows, each without the words that hold the job.
_FORMS = {
    "routeros, one bridge": (
        _ROS, _ros("add bridge=br-a interface=ether1\nadd bridge=br-a interface=ether2\n"),
        ["ether1", "ether2"], [f"/interface bridge port br-a: it connects ether1, ether2, {_BY_HAND}"]),
    "routeros, two bridges": (
        _ROS, _ros("add bridge=br-a interface=ether1\nadd bridge=br-b interface=ether2\n",
                   "add name=br-a\nadd name=br-b\n"),
        ["ether1", "ether2"], [f"/interface bridge port br-a: it connects ether1, {_BY_HAND}",
                               f"/interface bridge port br-b: it connects ether2, {_BY_HAND}"]),
    "routeros, a bridge that is not in the text": (
        _ROS, _ros("add bridge=br-x interface=ether1\n", ""),
        ["ether1"], [f"/interface bridge port br-x: it connects ether1, {_BY_HAND}"]),
    "routeros, its VLAN table is on": (
        _ROS, _ros("add bridge=br-a interface=ether1 pvid=10\nadd bridge=br-a interface=ether2\n",
                   "add name=br-a vlan-filtering=yes\n",
                   "/interface bridge vlan\nadd bridge=br-a tagged=ether2 untagged=ether1 vlan-ids=10\n"),
        ["ether1", "ether2"], [f"/interface bridge port br-a: it connects ether1, ether2, {_BY_HAND}"]),
    "routeros, comments that look like settings": (
        _ROS, _ros('add bridge=br-a comment="to bridge=br-z \\"interface=ether9\\"" interface=ether1\n'
                   'add bridge=br-a comment="disabled=yes" interface=ether2\n'
                   "add bridge=br-a comment=a=b interface=ether3\n"),
        ["ether1", "ether2", "ether3"],
        [f"/interface bridge port br-a: it connects ether1, ether2, ether3, {_BY_HAND}"]),
    "vyos, set form": (
        _VYOS, _vyos("bridge br0 member interface eth1",
                     "bridge br0 member interface 'eth2' native-vlan '10'"),
        ["eth1", "eth2"], [f"interfaces bridge br0: it connects eth1, eth2, {_BY_HAND}"]),
    "vyos, braces, with addresses": (
        _VYOS, _VYOS_BRACES, ["eth1", "eth2"],
        [f"interfaces bridge br0: it connects eth1, eth2, {_BY_HAND}; "
         f"the address of br0, br0.10 {_ADDRESS}"]),
    "vyos, a port names its bridge": (
        _VYOS, _vyos("bridge br0", "ethernet eth1 bridge-group bridge br0",
                     "ethernet eth2 vif 10 bridge-group bridge 'br0'"),
        ["eth1", "eth2"], [f"interfaces bridge br0: it connects eth1, eth2.10, {_BY_HAND}"]),
    "vyos, the same in braces": (
        _VYOS, "interfaces {\n    bridge br0 {\n    }\n    ethernet eth1 {\n        bridge-group {\n"
               "            bridge br0\n        }\n    }\n}\n",
        ["eth1"], [f"interfaces bridge br0: it connects eth1, {_BY_HAND}"]),
}


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _rows(source: str, text: str) -> list[str]:
    """The rows of the parse that name a bridge, and not its section alone."""
    return [
        row for row in get_codec(source).parse(text).dropped_tier3_sections
        if re.match(r"(?:/interface bridge port|interfaces bridge) .", row)
    ]


@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("case", sorted(_FORMS))
def test_the_bridge_is_named_and_the_job_is_partial(case: str, target: str) -> None:
    source, text, ports, said = _FORMS[case]
    assert set(ports) <= {one.name for one in get_codec(source).parse(text).interfaces}
    assert _rows(source, text) == [row + _HOLDS for row in said]
    job = _job(source, target, text)
    assert set(_rows(source, text)) <= set(job.dropped_tier3_sections)
    assert job.status.value == "partial"


@pytest.mark.parametrize("source, text", [
    (_ROS, _ros("")),
    (_ROS, _ros("add bridge=br-a interface=ether1 disabled=yes\n")),
    (_ROS, _ros("add bridge=br-a interface=ether1\n", "add name=br-a disabled=yes\n")),
    (_ROS, _ros("add bridge=br-a interface=ether1\n", more="/interface bridge\nset br-a disabled=yes\n")),
    (_ROS, _ros("add bridge=br-a interface=ether1\nremove [ find interface=ether1 ]\n")),
    (_VYOS, _vyos("bridge br0")),
    (_VYOS, _vyos("bridge br0 member interface eth1", "bridge br0 address 192.0.2.1/24", "bridge br0 disable")),
], ids=["no port", "the port is off", "the bridge is off", "the bridge is shut later",
        "the port is taken out later", "vyos, empty", "vyos, off"])
def test_what_is_not_in_force_has_no_row_of_its_own(source: str, text: str) -> None:
    assert _rows(source, text) == []


def test_the_section_is_still_a_row() -> None:
    for source, text, _ports, _said in _FORMS.values():
        rows = get_codec(source).parse(text).dropped_tier3_sections
        assert ("/interface bridge port" if source == _ROS else "interfaces bridge") in rows


class TestAnAddressOfABridge:
    _TEXT = _ros("add bridge=br-a interface=ether1\n",
                 more="/ip address\nadd address=192.0.2.1/24 interface=br-a\n")

    def test_routeros_keeps_it_and_the_row_does_not_name_it(self) -> None:
        job = _job(_ROS, _ROS, self._TEXT)
        assert "address=192.0.2.1/24" in job.rendered
        (row,) = _rows(_ROS, self._TEXT)
        assert "address" not in row

    def test_onto_a_target_with_no_such_interface_the_job_names_the_bridge(self) -> None:
        """The target has no name for it, so the interface goes with its
        address: the job lists it among the ports it dropped."""
        job = _job(_ROS, "juniper_junos", self._TEXT)
        assert "192.0.2.1" not in job.rendered
        assert "br-a" in job.port_drops and job.status.value == "partial"

    @pytest.mark.parametrize("target", _TARGETS)
    @pytest.mark.parametrize("line, named", [
        ("bridge br0 address '192.0.2.1/24'", "br0"),
        ("bridge br0 address dhcp", "br0"),
        ("bridge br0 vif 10 address 192.0.2.1/24", "br0.10"),
        ("bridge br0 ipv6 address autoconf", "br0"),
        ("bridge br0 ipv6 address eui64 '2001:db8::/64'", "br0"),
        ("bridge br0 vif 10 ipv6 address autoconf", "br0.10"),
        ("bridge br0 vif 10 ipv6 address eui64 2001:db8::/64", "br0.10"),
    ])
    def test_vyos_loses_it_and_the_row_names_the_interface(
        self, line: str, named: str, target: str,
    ) -> None:
        text = _vyos(line)
        assert _rows(_VYOS, text) == [f"interfaces bridge br0: the address of {named} {_ADDRESS}{_HOLDS}"]
        job = _job(_VYOS, target, text)
        assert "192.0.2.1" not in job.rendered and "2001:db8" not in job.rendered.lower()
        assert job.status.value == "partial"

    @pytest.mark.parametrize("made", ["autoconf", "autoconf { }", "eui64 2001:db8::/64"])
    @pytest.mark.parametrize("vif", [False, True])
    def test_vyos_loses_one_it_makes_itself_in_braces(self, made: str, vif: bool) -> None:
        inner = f"ipv6 {{\naddress {{\n{made}\n}}\n}}\n"
        if vif:
            inner = f"vif 10 {{\n{inner}}}\n"
        text = f"interfaces {{\nbridge br0 {{\n{inner}}}\nethernet eth1 {{\n}}\n}}\n"
        named = "br0.10" if vif else "br0"
        assert _rows(_VYOS, text) == [f"interfaces bridge br0: the address of {named} {_ADDRESS}{_HOLDS}"]
        assert _job(_VYOS, _VYOS, text).status.value == "partial"

    @pytest.mark.parametrize("line", [
        "bridge br0 ipv6 address no-default-link-local",
        "bridge br0 vif 10 ipv6 address no-default-link-local",
        "bridge br0 ipv6 dup-addr-detect-transmits 2",
    ])
    def test_vyos_states_no_address_with(self, line: str) -> None:
        text = _vyos(line)
        assert _rows(_VYOS, text) == []
        assert _job(_VYOS, _VYOS, text).status.value == "completed"

    def test_one_on_a_vif_that_is_off_is_not_named(self) -> None:
        text = _vyos("bridge br0 member interface eth1", "bridge br0 vif 10 address 192.0.2.1/24",
                     "bridge br0 vif 10 disable")
        assert _rows(_VYOS, text) == [f"interfaces bridge br0: it connects eth1, {_BY_HAND}{_HOLDS}"]


def test_a_list_of_interfaces_is_said_to_be_one() -> None:
    text = _ros("add bridge=br-a interface=LAN\nadd bridge=br-a interface=all\nadd bridge=br-a interface=ether1\n",
                more="/interface list\nadd name=LAN\n")
    (row,) = _rows(_ROS, text)
    assert ": it connects interface list LAN, interface list all, ether1, " in row


def test_a_later_line_moves_a_port_and_one_that_cannot_be_told_moves_none() -> None:
    text = _ros("add bridge=br-a interface=ether1\nadd bridge=br-a interface=ether2\n"
                "set [ find interface=ether1 ] bridge=br-b\nremove 1\n")
    assert [row.partition(", which")[0] for row in _rows(_ROS, text)] == [
        "/interface bridge port br-b: it connects ether1", "/interface bridge port br-a: it connects ether2"]


def test_a_name_with_a_space_is_shown_and_one_that_is_no_name_is_not() -> None:
    text = _ros('add bridge="my bridge" interface="TV set"\nadd bridge="<b>x</b>" interface="a,b"\n', "")
    assert [row.partition(", which")[0] for row in _rows(_ROS, text)] == [
        "/interface bridge port my bridge: it connects TV set",
        "/interface bridge port (a name not shown): it connects (a name not shown)"]


@pytest.mark.parametrize("source", [_ROS, _VYOS])
def test_the_rows_are_bounded(source: str) -> None:
    many = LEFT_OUT_ROWS_SHOWN + 5
    text = _ros("".join(f"add bridge=br{n} interface=ether{n}\n" for n in range(many)), "") \
        if source == _ROS else _vyos(*(f"bridge br{n} member interface eth{n}" for n in range(many)))
    rows = _rows(source, text)
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1 and all(map(holds_the_job, rows))
    assert " ...: 5 more bridge(s) " in rows[-1]
    one = _ros("".join(f"add bridge=br-a interface=ether{n}\n" for n in range(many)))
    (row,) = _rows(_ROS, one)
    assert f" and {many - 3} more, which" in row and len(row) < 300


def test_the_bridges_of_the_committed_inputs() -> None:
    """Each bridge with a port in force has its row, by a reading of the
    text's own: the ``add`` lines of ``/interface bridge port``."""
    asked = 0
    for source, path in INPUTS:
        if source != _ROS:
            continue
        text = re.sub(r"\\\r?\n\s*", "", path.read_text(encoding="utf-8", errors="replace"))
        section = re.search(r"^/interface bridge port[ ]*\n((?:(?!/).*\n?)*)", text, re.MULTILINE)
        lines = section.group(1).splitlines() if section else []
        named = {
            found.group(1).strip('"') for line in lines
            if line.startswith("add") and "disabled=yes" not in line
            and (found := re.search(r'\bbridge=("[^"]*"|\S+)', line))
        }
        rows = _rows(source, text)
        assert {row.removeprefix("/interface bridge port ").partition(":")[0] for row in rows} == named, path.name
        asked += len(named)
    assert asked >= 6


@pytest.mark.parametrize("target", _TARGETS)
def test_the_ports_of_a_bridge_change_no_output(target: str) -> None:
    """The lines are said and not translated: the output is the one of
    the text without them, whatever the status."""
    asked = 0
    for source, path in INPUTS:
        text = path.read_text(encoding="utf-8", errors="replace")
        if source != _ROS or not _rows(source, text):
            continue
        cut = without_bridge_ports(text)
        assert _rows(source, cut) == []
        assert _job(source, target, text).rendered == _job(source, target, cut).rendered, path.name
        asked += 1
    assert asked >= 5
