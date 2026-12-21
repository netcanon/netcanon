"""An interface that takes its IPv4 address from a DHCP server is an
``add`` of ``/ip dhcp-client``.

The codec neither read nor wrote that menu: a router's WAN port came out
with no address on every target, and the DHCP client of another vendor
was in no RouterOS output.  Whether a client is in force is read from
its line and from the release: before RouterOS 7 a line that states no
``disabled=`` is one that is off (see ``_DHCPClients`` in
``mikrotik_routeros/parse.py`` for what says so).

Held here: the clients of each form, by release, typed by hand; what a
line states that the tree has no place for, by key and never by value;
every committed RouterOS input, read by a reader of its own; a client of
each grammar that has one onto RouterOS, and a RouterOS one onto every
public codec, where it comes back or the job says it.  The checks are
handed the parser and the output with the menu taken out, and fail.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs.mikrotik_routeros import MikroTikRouterOSCodec
from netcanon.migration.codecs.mikrotik_routeros import parse as ros_parse
from netcanon.migration.codecs.mikrotik_routeros import render as ros_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan, run_plan_with_checked_names

pytestmark = pytest.mark.unit

_MENU = "/ip dhcp-client"
_PATH = "/interfaces/interface/dhcp-client"
_SEVEN = "# 2026-01-01 00:00:00 by RouterOS 7.14"
_SIX = "# jan/01/2021 00:00:00 by RouterOS 6.48.1"


def _parsed(*lines: str, header: str = _SEVEN, before: str = "") -> CanonicalIntent:
    text = "\n".join(line for line in (header, before, _MENU, *lines) if line) + "\n"
    return MikroTikRouterOSCodec().parse(text)


def _clients(tree: CanonicalIntent) -> list[str]:
    return [i.name for i in tree.interfaces if i.dhcp_client]


def _rows(tree: CanonicalIntent) -> list[str]:
    return [row for row in tree.dropped_tier3_sections if "dhcp-client" in row]


def _off(name: str) -> str:
    return (
        f"disabled: ip dhcp-client {name} (a DHCP client the source holds disabled "
        "(before RouterOS 7, one whose line states no `disabled=` as well), so it "
        "asks for no address; not translated)"
    )


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


class TestWhetherAClientIsInForce:

    @pytest.mark.parametrize("header", [
        _SEVEN,
        "# 2025-03-16 18:43:23 by RouterOS 7.18.2",
        "# may/01/2022 00:00:00 by RouterOS 7.1",
    ])
    def test_on_routeros_7_a_line_that_does_not_say_is_in_force(self, header: str) -> None:
        tree = _parsed("add interface=ether1", header=header)
        assert _clients(tree) == ["ether1"]
        assert _rows(tree) == []

    @pytest.mark.parametrize("release", ["6.48.1", "6.42.7", "5.26", "4.17", "3.30", "2.9.27"])
    def test_before_routeros_7_it_is_off_and_said(self, release: str) -> None:
        tree = _parsed("add interface=ether1", header=f"# jan/01/2021 00:00:00 by RouterOS {release}")
        assert _clients(tree) == []
        assert _rows(tree) == [_off("ether1")]
        assert is_left_out_row(_rows(tree)[0])

    @pytest.mark.parametrize("header", [_SEVEN, _SIX, "# by RouterOS 5.26", ""])
    @pytest.mark.parametrize(("state", "clients"), [("no", ["ether1"]), ("yes", [])])
    def test_what_a_line_says_holds_on_every_release(
        self, header: str, state: str, clients: list[str],
    ) -> None:
        tree = _parsed(f"add disabled={state} interface=ether1", header=header)
        assert _clients(tree) == clients
        assert _rows(tree) == ([] if clients else [_off("ether1")])

    def test_a_text_of_no_release_is_read_as_routeros_7s_and_a_row_says_so(self) -> None:
        tree = _parsed("add interface=ether1", "add interface=ether2", "add disabled=no interface=ether3", header="")
        assert _clients(tree) == ["ether1", "ether2", "ether3"]
        (row,) = _rows(tree)
        assert "ether1" in row and "ether2" in row and "ether3" not in row
        assert "the text names no release" in row
        assert not is_left_out_row(row)


class TestTheInterface:

    def test_a_wan_port_named_nowhere_else_has_a_record(self) -> None:
        tree = _parsed("add comment=defconf interface=ether1")
        assert [(i.name, i.interface_type, i.dhcp_client) for i in tree.interfaces] == [
            ("ether1", "ianaift:ethernetCsmacd", True),
        ]

    def test_one_that_is_off_makes_none(self) -> None:
        assert _parsed("add disabled=yes interface=ether1").interfaces == []

    def test_a_port_that_has_a_record_keeps_what_it_states(self) -> None:
        tree = _parsed(
            "add interface=ether1",
            before=(
                "/interface ethernet\nset [ find default-name=ether1 ] comment=uplink\n"
                "/ip address\nadd address=192.0.2.2/24 interface=ether1"
            ),
        )
        (port,) = tree.interfaces
        assert (port.name, port.description, port.dhcp_client) == ("ether1", "uplink", True)
        assert [a.ip for a in port.ipv4_addresses] == ["192.0.2.2"]

    def test_a_quoted_name_is_read_whole(self) -> None:
        assert _clients(_parsed('add interface="my port"')) == ["my port"]

    def test_a_client_on_a_vrrp_instance_is_said(self) -> None:
        """The instance is a group of its parent, and no interface."""
        tree = _parsed(
            "add interface=vrrp1",
            before="/interface vrrp\nadd interface=ether2 name=vrrp1 vrid=5",
        )
        assert _clients(tree) == []
        assert "vrrp1" not in [i.name for i in tree.interfaces]
        assert _rows(tree) == [
            "/ip dhcp-client: 1 line that add no client to an interface; not translated",
        ]

    def test_a_line_that_names_no_interface_is_counted(self) -> None:
        tree = _parsed("add disabled=no", "set 0 use-peer-dns=no", "add interface=ether1")
        assert _clients(tree) == ["ether1"]
        assert _rows(tree) == [
            "/ip dhcp-client: 2 lines that add no client to an interface; not translated",
        ]


class TestWhatTheTreeHasNoPlaceFor:

    def test_a_key_at_its_default_says_nothing(self) -> None:
        tree = _parsed(
            "add add-default-route=yes allow-reconfigure=no check-gateway=none comment=defconf "
            "default-route-distance=1 default-route-tables=default dhcp-options=hostname,clientid "
            "disabled=no interface=ether1 name=client1 use-peer-dns=yes use-peer-ntp=yes",
        )
        assert _clients(tree) == ["ether1"]
        assert _rows(tree) == []

    def test_a_key_that_is_not_is_a_row_with_no_value(self) -> None:
        tree = _parsed(
            "add default-route-distance=7 interface=ether1 script=\":log info zzscript\"",
            "add interface=ether2 use-peer-dns=no",
        )
        assert _rows(tree) == [
            "/ip dhcp-client ether1: default-route-distance= a setting the tree has no "
            "place for; not translated",
            "/ip dhcp-client ether1: script= a setting the tree has no place for; not translated",
            "/ip dhcp-client ether2: use-peer-dns= a setting the tree has no place for; "
            "not translated",
        ]
        assert "zzscript" not in "\n".join(_rows(tree))

    def test_the_settings_of_a_client_that_is_off_are_not_said(self) -> None:
        tree = _parsed("add disabled=yes interface=ether1 use-peer-dns=no")
        assert _rows(tree) == [_off("ether1")]

    def test_a_release_other_than_7_has_the_defaults_in_one_row(self) -> None:
        tree = _parsed(
            "add disabled=no interface=ether1 use-peer-dns=yes use-peer-ntp=yes", header=_SIX,
        )
        (row,) = _rows(tree)
        assert "use-peer-dns=" in row and "use-peer-ntp=" in row
        assert "RouterOS 7's default" in row


# ---------------------------------------------------------------------------
# The committed inputs, by a reader of its own
# ---------------------------------------------------------------------------

_REAL = Path(__file__).parents[5] / "tests" / "fixtures" / "real" / "mikrotik"


def _in_force(text: str) -> set[str]:
    """The interfaces a RouterOS export makes a DHCP client, read a line
    at a time: the words of each ``add`` of the menu."""
    release = re.search(r"by RouterOS (\d+)", text)
    old = release is not None and int(release.group(1)) < 7
    found, menu = set(), ""
    for line in re.sub(r"\\\r?\n\s*", "", text).splitlines():
        if line.startswith("/"):
            menu = line.strip()
        elif menu == _MENU and line.startswith("add "):
            words = dict(word.partition("=")[::2] for word in line.split()[1:])
            if words.get("disabled", "yes" if old else "no") == "no":
                found.add(words["interface"])
    return found


def _check_the_inputs() -> int:
    asked = 0
    for path in sorted(_REAL.glob("*.rsc")):
        text = path.read_text(encoding="utf-8", errors="replace")
        wanted = _in_force(text)
        assert set(_clients(MikroTikRouterOSCodec().parse(text))) == wanted, path.name
        asked += len(wanted)
    return asked


def test_the_committed_inputs() -> None:
    assert _check_the_inputs() == 1


def test_the_check_of_the_inputs_fails_without_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ros_parse._DHCPClients, "read", lambda self, *given: None)
    with pytest.raises(AssertionError):
        _check_the_inputs()


# ---------------------------------------------------------------------------
# The render
# ---------------------------------------------------------------------------


def _section(text: str) -> list[str]:
    """The lines of the output's ``/ip dhcp-client``, a reader of the
    text of its own; the menu is there once at most."""
    lines = text.splitlines()
    assert lines.count(_MENU) <= 1
    if _MENU not in lines:
        return []
    after = lines[lines.index(_MENU) + 1:]
    return after[:next((n for n, line in enumerate(after) if not line or line.startswith("/")), len(after))]


#: A routed port that is a DHCP client, in each grammar, and its name there.
_SOURCES = {
    "arista_eos": (
        "hostname sw\n!\ninterface Ethernet1\n   no switchport\n   ip address dhcp\n!\nend\n",
        "Ethernet1",
    ),
    "cisco_iosxe_cli": (
        "hostname sw\n!\ninterface GigabitEthernet0/0/1\n ip address dhcp\n!\nend\n",
        "GigabitEthernet0/0/1",
    ),
    "fortigate_cli": (
        'config system interface\n    edit "port1"\n        set mode dhcp\n    next\nend\n',
        "port1",
    ),
    "juniper_junos": ("set interfaces ge-0/0/1 unit 0 family inet dhcp\n", "ge-0/0/1"),
    "vyos": ("interfaces {\n    ethernet eth1 {\n        address dhcp\n    }\n}\n", "eth1"),
}


def _check_written(source: str) -> None:
    text, name = _SOURCES[source]
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("mikrotik_routeros"), text, port_rename_map={name: "ether3"},
    )
    assert _section(job.rendered) == ["add disabled=no interface=ether3"], (source, job.rendered)
    assert _clients(MikroTikRouterOSCodec().parse(job.rendered)) == ["ether3"], source
    assert _PATH in job.validation.supported_paths, source


def test_the_path_is_declared_supported() -> None:
    """A path in no list counts as supported as well."""
    assert _PATH in MikroTikRouterOSCodec().capabilities.supported


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_a_client_of_another_vendor_is_written(source: str) -> None:
    _check_written(source)


def test_the_check_fails_without_the_section(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ros_render, "_dhcp_client_section", lambda tree: [])
    for source in _SOURCES:
        with pytest.raises(AssertionError):
            _check_written(source)


class _Gives:
    """A source that gives *tree* for any text."""

    def __init__(self, tree: CanonicalIntent) -> None:
        self._codec = get_codec("cisco_iosxe_cli")
        self._tree = tree

    def __getattr__(self, name: str):
        return getattr(self._codec, name)

    def parse(self, text: str) -> CanonicalIntent:
        return self._tree.model_copy(deep=True)


def _of(*interfaces: CanonicalInterface):
    tree = CanonicalIntent(hostname="r1", interfaces=list(interfaces))
    return run_plan(_Gives(tree), MikroTikRouterOSCodec(), "x\n")


class TestTheSection:

    def test_none_for_a_tree_with_no_client(self) -> None:
        assert _MENU not in _of(CanonicalInterface(name="ether1")).rendered

    def test_beside_a_static_address_both_are_written(self) -> None:
        job = _of(CanonicalInterface(
            name="ether1", dhcp_client=True,
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
        ))
        assert _section(job.rendered) == ["add disabled=no interface=ether1"]
        assert "add address=192.0.2.2/24 interface=ether1" in job.rendered.splitlines()
        assert "review:" not in job.rendered
        assert job.status.value == "completed"

    def test_a_name_with_a_space_is_quoted(self) -> None:
        job = _of(CanonicalInterface(name="my port", dhcp_client=True))
        assert _section(job.rendered) == ['add disabled=no interface="my port"']
        assert _clients(MikroTikRouterOSCodec().parse(job.rendered)) == ["my port"]

    @pytest.mark.parametrize("kind", ["gre", "ipip", ""])
    def test_a_tunnel_takes_none_and_the_job_says_so(self, kind: str) -> None:
        job = _of(
            CanonicalInterface(
                name="tun1", interface_type="ianaift:tunnel", tunnel_type=kind, dhcp_client=True,
            ),
            CanonicalInterface(name="ether1", dhcp_client=True),
        )
        said, written = _section(job.rendered)
        assert said.startswith("# review: ") and "DHCP server" in said
        assert written == "add disabled=no interface=ether1"
        assert [w for w in job.warnings if "tun1" in w and "DHCP server" in w]
        assert job.status.value == "partial"

    def test_an_eoip_tunnel_takes_one(self) -> None:
        job = _of(CanonicalInterface(
            name="tun1", interface_type="ianaift:tunnel", tunnel_type="eoip", dhcp_client=True,
        ))
        assert _section(job.rendered) == ["add disabled=no interface=tun1"]

    def test_the_systems_lo_held_down_takes_none(self) -> None:
        """No line disables RouterOS's own ``lo``, so nothing is put on
        one the source holds disabled."""
        lo = {"name": "lo", "interface_type": "ianaift:softwareLoopback", "dhcp_client": True}
        assert _section(_of(CanonicalInterface(**lo, enabled=False)).rendered) == []
        assert _section(_of(CanonicalInterface(**lo)).rendered) == ["add disabled=no interface=lo"]


# ---------------------------------------------------------------------------
# From RouterOS, onto every public codec
# ---------------------------------------------------------------------------

_ROUTER = (
    f"{_SEVEN}\n/interface ethernet\nset [ find default-name=ether1 ] comment=uplink\n"
    f"{_MENU}\nadd comment=defconf interface=ether1\n"
)


def _check_onto(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target), _ROUTER, port_rename_map={},
    )
    back = any(i.dhcp_client for i in get_codec(target).parse(job.rendered).interfaces)
    report = job.validation
    listed = any(p.path == _PATH for p in [*report.lossy_paths, *report.unsupported_paths])
    held = any(w.startswith("Review: ") and "DHCP" in w for w in job.warnings)
    assert back or listed or held, (target, job.rendered, job.warnings)


@pytest.mark.parametrize("target", list_public_codecs())
def test_onto_every_codec_it_comes_back_or_is_said(target: str) -> None:
    _check_onto(target)


def test_it_comes_back_on_most() -> None:
    """The clients that come back, by name, so that one that stops is a
    failure though the job says it."""
    back = set()
    for target in list_public_codecs():
        job = run_plan_with_checked_names(
            get_codec("mikrotik_routeros"), get_codec(target), _ROUTER, port_rename_map={},
        )
        if any(i.dhcp_client for i in get_codec(target).parse(job.rendered).interfaces):
            back.add(target)
    assert back >= {
        "arista_eos", "cisco_iosxe_cli", "cisco_nxos", "dell_os10", "fortigate_cli",
        "juniper_junos", "mikrotik_routeros", "opnsense", "vyos",
    }


def test_routeros_to_routeros_is_the_same_menu() -> None:
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec("mikrotik_routeros"), _ROUTER, port_rename_map={},
    )
    assert _section(job.rendered) == ["add disabled=no interface=ether1"]
    assert job.status.value == "completed"
