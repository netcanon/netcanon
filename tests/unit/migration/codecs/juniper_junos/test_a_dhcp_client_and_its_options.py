"""A unit that is a DHCP client is one whatever options its client has.

``display set`` prints a block by its leaves: a client with an option has
no ``family inet dhcp`` line of its own, and each option's line states
it.  Up to 0.8.1 the bare line alone was read, so a port whose client had
an option, or was spelled ``dhcp-client`` as on an SRX before 17.3R1, had
no address on any target, and no row said so -- the management port of a
committed config among them.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_JUNOS = get_codec("juniper_junos")
_REAL = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "real"
_HOST = "set system host-name r1\n"

#: What may stand after the client's own word, on one line or several.
_OPTIONS = [
    [""],
    ["vendor-id ABC"],
    ["client-identifier use-interface-description device"],
    ["update-server"],
    ["lease-time 3600", "server-address 192.0.2.1", "vendor-id ABC"],
    ["vendor-id ABC", "", "retransmission-attempt 6"],
]
_NAMED = [option for option in _OPTIONS if option != [""]]


def _clients(tree: CanonicalIntent) -> dict[str, tuple[bool, str]]:
    return {
        i.name: (i.dhcp_client, i.dhcp_client_v6)
        for i in tree.interfaces if i.dhcp_client or i.dhcp_client_v6
    }


def _rows(tree: CanonicalIntent) -> list[str]:
    return [row for row in tree.dropped_tier3_sections if "DHCP client" in row]


def _lines(at: str, options: list[str]) -> str:
    return _HOST + "".join(f"set interfaces {at} {option}".rstrip() + "\n" for option in options)


class TestTheClientIsRead:
    @pytest.mark.parametrize("options", _OPTIONS, ids=" + ".join)
    @pytest.mark.parametrize("word", ["dhcp", "dhcp-client"])
    @pytest.mark.parametrize(
        ("at", "name"),
        [
            ("ge-0/0/0 unit 0", "ge-0/0/0"),
            ("ge-0/0/0.0", "ge-0/0/0"),
            ("ge-0/0/0 unit 54", "ge-0/0/0.54"),
            ("ge-0/0/0.54", "ge-0/0/0.54"),
            ("fxp0 unit 0", "fxp0"),
        ],
    )
    def test_in_set_form(self, at: str, name: str, word: str, options: list[str]) -> None:
        tree = _JUNOS.parse(_lines(f"{at} family inet {word}", options))
        assert _clients(tree) == {name: (True, "")}
        reversed_tree = _JUNOS.parse(_lines(f"{at} family inet {word}", options[::-1]))
        assert _clients(reversed_tree) == {name: (True, "")}
        assert _rows(reversed_tree) == _rows(tree)

    @pytest.mark.parametrize("word", ["dhcp", "dhcp-client"])
    @pytest.mark.parametrize(
        "body",
        [
            ";",
            " {\n vendor-id ABC;\n }",
            " {\n client-identifier {\n user-id ascii x;\n }\n update-server;\n }",
        ],
        ids=["bare", "one", "two"],
    )
    @pytest.mark.parametrize(("unit", "name"), [(0, "ge-0/0/0"), (54, "ge-0/0/0.54")])
    def test_as_the_device_prints_it(self, unit: int, name: str, word: str, body: str) -> None:
        tree = _JUNOS.parse(
            "system {\n host-name r1;\n}\ninterfaces {\n ge-0/0/0 {\n"
            f" unit {unit} {{\n family inet {{\n {word}{body}\n }}\n }}\n }}\n}}\n"
        )
        assert _clients(tree) == {name: (True, "")}

    @pytest.mark.parametrize("options", _OPTIONS, ids=" + ".join)
    def test_from_a_group(self, options: list[str]) -> None:
        at = "ge-0/0/0 unit 0 family inet dhcp"
        given = _lines(at, options).replace("set interfaces", "set groups G interfaces")
        tree = _JUNOS.parse(given + "set apply-groups G\n")
        assert _clients(tree) == {"ge-0/0/0": (True, "")}

    @pytest.mark.parametrize(
        ("statement", "read"),
        [
            ("family inet dhcp", (True, "")),
            ("family inet dhcp vendor-id ABC", (True, "")),
            ("family inet dhcp-client update-server", (True, "")),
            ("family inet6 dhcpv6-client client-type stateful", (False, "dhcp6")),
            ("family inet6 dhcpv6-client client-type autoconfig", (False, "slaac")),
        ],
    )
    def test_from_an_interface_range(self, statement: str, read: tuple[bool, str]) -> None:
        text = _HOST + (
            "set interfaces interface-range R member ge-0/0/0\n"
            "set interfaces interface-range R member ge-0/0/1\n"
            f"set interfaces interface-range R unit 0 {statement}\n"
        )
        assert _clients(_JUNOS.parse(text)) == {"ge-0/0/0": read, "ge-0/0/1": read}
        # A member that turns its own unit off takes nothing of it.
        off = text + "deactivate interfaces ge-0/0/1 unit 0 family\n"
        assert _clients(_JUNOS.parse(off)) == {"ge-0/0/0": read}
        # A unit above 0 of a range is not read, as its address is not.
        assert _clients(_JUNOS.parse(text.replace("unit 0", "unit 5"))) == {}

    @pytest.mark.parametrize("gives", ["dhcp", "dhcp-client"])
    @pytest.mark.parametrize("off", ["dhcp", "dhcp-client"])
    def test_a_client_a_member_turns_off_in_either_spelling(self, gives: str, off: str) -> None:
        """What the operator turned off is not turned on by the range."""
        own = f"interfaces ge-0/0/1 unit 0 family inet {off}"
        tree = _JUNOS.parse(
            f"{_HOST}set interfaces interface-range R member ge-0/0/0\n"
            "set interfaces interface-range R member ge-0/0/1\n"
            f"set interfaces interface-range R unit 0 family inet {gives}\n"
            f"set {own}\ndeactivate {own}\n"
        )
        assert _clients(tree) == {"ge-0/0/0": (True, "")}

    def test_a_members_own_ipv6_client_wins(self) -> None:
        client = "unit 0 family inet6 dhcpv6-client client-type"
        tree = _JUNOS.parse(
            f"{_HOST}set interfaces interface-range R member ge-0/0/0\n"
            f"set interfaces interface-range R {client} stateful\n"
            f"set interfaces ge-0/0/0 {client} autoconfig\n"
        )
        assert _clients(tree) == {"ge-0/0/0": (False, "slaac")}

    @pytest.mark.parametrize("kind", ["stateful", "autoconfig"])
    def test_the_ipv6_client_in_the_dotted_form(self, kind: str) -> None:
        way = {"stateful": "dhcp6", "autoconfig": "slaac"}[kind]
        for at, name in (("ge-0/0/0.0", "ge-0/0/0"), ("ge-0/0/0.7", "ge-0/0/0.7")):
            tree = _JUNOS.parse(_lines(f"{at} family inet6 dhcpv6-client", [
                "vendor-id ABC", f"client-type {kind}", "client-ia-type ia-na",
            ]))
            assert _clients(tree) == {name: (False, way)}

    @pytest.mark.parametrize(
        "statement",
        [
            "family inet dhcp-relay x", "family inet dhcpv6-client", "family inet6 dhcp",
            "family inet filter input dhcp", "family mpls dhcp", "description dhcp",
        ],
    )
    def test_another_statement_is_no_client(self, statement: str) -> None:
        for at in ("ge-0/0/0 unit 0", "ge-0/0/0.0"):
            tree = _JUNOS.parse(f"{_HOST}set interfaces {at} {statement}\n")
            assert _clients(tree) == {} and _rows(tree) == []


class TestWhatIsDeactivated:
    @pytest.mark.parametrize("word", ["dhcp", "dhcp-client"])
    @pytest.mark.parametrize("at", ["ge-0/0/0 unit 0", "ge-0/0/0.0", "interface-range R unit 0"])
    @pytest.mark.parametrize("group", ["", "groups G "])
    def test_an_option_out_of_force_leaves_the_client(self, group: str, at: str, word: str) -> None:
        line = f"{group}interfaces {at} family inet {word}"
        text = (
            f"{_HOST}set interfaces interface-range R member ge-0/0/0\n"
            f"set {line} vendor-id ABC\ndeactivate {line} vendor-id\nset apply-groups G\n"
        )
        tree = _JUNOS.parse(text)
        assert _clients(tree) == {"ge-0/0/0": (True, "")}
        assert _rows(tree) == []
        assert any("vendor-id (deactivated" in row for row in tree.dropped_tier3_sections)

    @pytest.mark.parametrize(
        "path", ["family inet dhcp", "family inet", "family", ""],
    )
    def test_a_client_out_of_force_is_none(self, path: str) -> None:
        unit = "interfaces ge-0/0/0 unit 0"
        tree = _JUNOS.parse(
            f"{_HOST}set {unit} family inet dhcp vendor-id ABC\n"
            f"deactivate {unit} {path}".rstrip() + "\n"
        )
        assert _clients(tree) == {} and _rows(tree) == []

    def test_as_the_device_prints_it(self) -> None:
        text = (
            "system {\n host-name r1;\n}\ninterfaces {\n ge-0/0/0 {\n unit 0 {\n"
            " family inet {\n dhcp {\n inactive: vendor-id ABC;\n }\n }\n }\n }\n}\n"
        )
        assert _clients(_JUNOS.parse(text)) == {"ge-0/0/0": (True, "")}
        off = text.replace("dhcp {", "inactive: dhcp {").replace("inactive: vendor", "vendor")
        assert _clients(_JUNOS.parse(off)) == {}


class TestWhatIsSaid:
    @pytest.mark.parametrize("options", _NAMED, ids=" + ".join)
    def test_each_option_by_name_and_no_value(self, options: list[str]) -> None:
        tree = _JUNOS.parse(_lines("ge-0/0/0 unit 54 family inet dhcp", options))
        names = ", ".join(sorted(option.split()[0] for option in options if option))
        assert _rows(tree) == [
            f"interfaces ge-0/0/0.54: family inet DHCP client options ({names}) -- "
            "the tree has no form for them, so the client is translated without them"
        ]

    def test_a_client_with_no_option_is_not_said(self) -> None:
        assert _rows(_JUNOS.parse(_lines("ge-0/0/0 unit 0 family inet dhcp", [""]))) == []

    def test_a_word_of_the_text_is_not_shown(self) -> None:
        tree = _JUNOS.parse(_lines("ge-0/0/0 unit 0 family inet dhcp", ["hunter2 swordfish"]))
        assert _clients(tree) == {"ge-0/0/0": (True, "")}
        (row,) = _rows(tree)
        assert "options (another) --" in row
        assert "hunter2" not in str(tree.dropped_tier3_sections)
        assert "swordfish" not in str(tree.dropped_tier3_sections)

    def test_the_three_statements_of_an_ipv6_client_are_not_said(self) -> None:
        """Each has to be there, and each platform makes its own."""
        three = ["client-type stateful", "client-ia-type ia-na", "client-identifier duid-type duid-ll"]
        at = "ge-0/0/0 unit 0 family inet6 dhcpv6-client"
        assert _rows(_JUNOS.parse(_lines(at, three))) == []
        (row,) = _rows(_JUNOS.parse(_lines(at, [*three, "rapid-commit", "client-ia-type ia-pd"])))
        assert "family inet6 DHCP client options (client-ia-type ia-pd, rapid-commit)" in row

    def test_a_row_a_family_whatever_the_count(self) -> None:
        text = _HOST + "".join(
            f"set interfaces ge-0/0/{n} unit 0 family {client}\n"
            for n in range(300) for client in ("inet dhcp vendor-id A", "inet6 dhcpv6-client rapid-commit")
        )
        tree = _JUNOS.parse(text)
        assert len(_clients(tree)) == 300
        four, six = _rows(tree)
        assert "family inet DHCP" in four and "family inet6 DHCP" in six
        assert " more: " in four and len(four) < 300 and len(six) < 300

    def test_a_range_is_named_and_not_each_member(self) -> None:
        tree = _JUNOS.parse(
            f"{_HOST}set interfaces interface-range R member ge-0/0/0\n"
            "set interfaces interface-range R unit 0 family inet dhcp vendor-id ABC\n"
        )
        (row,) = _rows(tree)
        assert row.startswith("interfaces interface-range R: family inet DHCP client options (vendor-id)")


class TestTheCommittedConfig:
    @pytest.mark.parametrize(
        ("target", "line"),
        [
            ("juniper_junos", "set interfaces fxp0 unit 0 family inet dhcp"),
            ("arista_eos", "   ip address dhcp"),
            ("aruba_aoscx", "    ip dhcp"),
            ("aruba_aoss", "   ip address dhcp-bootp"),
            ("cisco_nxos", "  ip address dhcp"),
            ("dell_os10", " ip address dhcp"),
            ("fortigate_cli", "        set mode dhcp"),
            ("opnsense", "      <ipaddr>dhcp</ipaddr>"),
        ],
    )
    def test_its_management_port_is_a_client(self, target: str, line: str) -> None:
        """The other targets have no name for the port, and say so."""
        text = (_REAL / "junos" / "tsg8139_evpn_leaf_dhcpv6_junos232.set").read_text(encoding="utf-8")
        assert "set interfaces fxp0 unit 0 family inet dhcp\n" not in text
        assert "set interfaces fxp0 unit 0 family inet dhcp vendor-id" in text
        job = run_plan_with_checked_names(_JUNOS, get_codec(target), text, port_rename_map={})
        assert job.rendered.splitlines().count(line) == 1
        assert len([row for row in job.dropped_tier3_sections if "DHCP client options (vendor-id)" in row]) == 2
