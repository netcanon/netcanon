"""A RouterOS interface in a VRF is not written into the global table of
the output: what it routes is left out and said, and the job is
``partial``.

``/ip vrf add interfaces=ether2 name=red`` puts ether2 in a VRF, whose
table holds its connected routes, and "the matching is done starting
from the top entry" (MikroTik, "Virtual Routing and Forwarding (VRF)",
https://manual.mikrotik.com/docs/7.25/user-guides/routing-and-networking-protocols/vrf/).

The parser reads no VRF and the output puts nothing in one, so up to
0.8.2 such an interface was written with its addresses, its VRRP groups
and the DHCP pool on it into the one table of the output, beside every
other interface, with a row that said ``/ip vrf`` and no more, in jobs
that said ``completed``.

The output is read against an output of the same config written without
those forms, on every public codec: the two are the same text.  That
reading asks nothing of the parser it checks.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import holds_the_job, is_left_out_row
from netcanon.migration.codecs.mikrotik_routeros import parse as ros_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_HEAD = "# 2026-01-02 03:04:05 by RouterOS 7.18.2\n"

_PORTS = """\
/interface ethernet
set [ find default-name=ether1 ] name=ether1
set [ find default-name=ether2 ] comment="red side" name=ether2
set [ find default-name=ether3 ] name=ether3
"""

_VLAN = """\
/interface vlan
add interface=ether1 name=vlan50 vlan-id=50
"""

_VRRP = """\
/interface vrrp
add interface=ether2 name=vrrp7 vrid=7
"""

_VRF = """\
/ip vrf
add interfaces=ether2,vlan50 name=red
add interfaces=ether3 name=blue
"""

_KEPT = """\
/ip address
add address=192.0.2.1/24 interface=ether1
"""

_IN_THE_VRF = """\
add address=198.51.100.1/24 interface=ether2
add address=198.51.101.1/24 interface=ether2
add address=198.51.100.254 interface=vrrp7
add address=203.0.113.1/24 interface=vlan50
/ipv6 address
add address=2001:db8:5::1/64 interface=ether2
/ip dhcp-client
add interface=ether3
/ip pool
add name=pool1 ranges=198.51.100.10-198.51.100.20
/ip dhcp-server
add address-pool=pool1 interface=ether2 name=dhcp1
/ip dhcp-server network
add address=198.51.100.0/24 gateway=198.51.100.1
"""

_ROUTE_KEPT = """\
/ip route
add dst-address=0.0.0.0/0 gateway=192.0.2.9
"""

_ROUTES_OUT = """\
add dst-address=10.5.0.0/16 gateway=ether2
add dst-address=10.7.0.0/16 gateway=203.0.113.9%vlan50
"""

_WITH_THE_FORMS = (
    _HEAD + _PORTS + _VLAN + _VRRP + _VRF + _KEPT + _IN_THE_VRF + _ROUTE_KEPT + _ROUTES_OUT
)
_WITHOUT_THEM = _HEAD + _PORTS + _VLAN + _KEPT + _ROUTE_KEPT


def _job(text: str, target: str = "cisco_iosxe_cli", source: str = "mikrotik_routeros"):
    return run_plan_with_checked_names(get_codec(source), get_codec(target), text, {})


def _tree(text: str):
    return get_codec("mikrotik_routeros").parse(text)


def _addresses(text: str) -> dict[str, list[str]]:
    return {
        iface.name: [a.ip for a in [*iface.ipv4_addresses, *iface.ipv6_addresses]]
        for iface in _tree(text).interfaces
    }


def _held(text: str) -> list[str]:
    return [row for row in _tree(text).dropped_tier3_sections if holds_the_job(row)]


class TestTheOutput:
    @pytest.mark.parametrize("target", list_public_codecs())
    def test_is_the_output_of_the_config_without_the_forms(self, target: str) -> None:
        assert _job(_WITH_THE_FORMS, target).rendered == _job(_WITHOUT_THEM, target).rendered

    @pytest.mark.parametrize("target", list_public_codecs())
    def test_the_job_is_partial_and_says_why(self, target: str) -> None:
        job = _job(_WITH_THE_FORMS, target)
        assert job.status.value == "partial"
        said = "does not hold every interface, every interface's addresses or every static route as the source"
        assert said in (job.error or "")
        assert "does not hold every" not in (_job(_WITHOUT_THEM, target).error or "")

    def test_the_reading_can_fail(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A parser that reads no VRF writes the addresses, and the two
        outputs differ."""
        monkeypatch.setattr(ros_parse._VRFMembers, "read", lambda self, sections: None)
        assert "198.51.100.1" in (_job(_WITH_THE_FORMS).rendered or "")

    def test_the_reading_reads_the_interfaces(self) -> None:
        """The compared outputs hold what stays: a comparison of two
        empty outputs would pass whatever the parser did."""
        out = _job(_WITHOUT_THEM).rendered or ""
        assert "description red side" in out
        assert "ip address 192.0.2.1 255.255.255.0" in out
        assert "encapsulation dot1Q 50" in out
        assert "ip route 0.0.0.0 0.0.0.0 192.0.2.9" in out


class TestTheTree:
    def test_the_interface_is_kept_without_what_it_routes(self) -> None:
        by_name = {iface.name: iface for iface in _tree(_WITH_THE_FORMS).interfaces}
        assert by_name["ether2"].description == "red side"
        assert by_name["ether2"].ipv4_addresses == []
        assert by_name["ether2"].ipv6_addresses == []
        assert by_name["ether2"].vrrp_groups == []
        assert by_name["ether3"].dhcp_client is False
        assert by_name["vlan50"].dot1q_vlan == 50
        assert by_name["vlan50"].ipv4_addresses == []
        assert [a.ip for a in by_name["ether1"].ipv4_addresses] == ["192.0.2.1"]

    def test_no_pool_and_no_route_out_it(self) -> None:
        tree = _tree(_WITH_THE_FORMS)
        assert tree.dhcp_servers == []
        assert [r.destination for r in tree.static_routes] == ["0.0.0.0/0"]

    def test_the_vrf_may_come_last(self) -> None:
        text = _HEAD + _PORTS + _VLAN + _VRRP + _KEPT + _IN_THE_VRF + _ROUTES_AFTER + _VRF
        tree = _tree(text)
        assert [r.destination for r in tree.static_routes] == ["0.0.0.0/0"]
        assert tree.dhcp_servers == []
        assert _addresses(text)["ether2"] == []


_ROUTES_AFTER = _ROUTE_KEPT + _ROUTES_OUT

#: Two ports with an address each, and a VLAN interface on the second.
_TWO = _HEAD + _PORTS + """\
/interface vlan
add interface=ether2 name=vlan20 vlan-id=20
/interface list
add name=CUST
/interface list member
add interface=ether2 list=CUST
add interface=ether3 list=CUST
/ip address
add address=192.0.2.1/24 interface=ether1
add address=198.51.100.1/24 interface=ether2
add address=203.0.113.1/24 interface=ether3
add address=203.0.113.129/25 interface=vlan20
"""


class TestWhatIsInAVRF:
    @staticmethod
    def _left_with_none(entries: str, menu: str = "/ip vrf") -> set[str]:
        return {
            name for name, held in _addresses(f"{_TWO}{menu}\n{entries}").items() if not held
        }

    def test_a_list_of_names(self) -> None:
        assert self._left_with_none("add interfaces=ether2,ether3 name=red\n") == {
            "ether2", "ether3",
        }

    def test_all_keeps_every_address_and_holds_the_job(self) -> None:
        entries = "add interfaces=all name=red\n"
        assert self._left_with_none(entries) == set()
        row, = _held(f"{_TWO}/ip vrf\n{entries}")
        assert row.startswith("/ip vrf interfaces=all (red): every interface")
        assert _job(f"{_TWO}/ip vrf\n{entries}").status.value == "partial"

    def test_all_below_a_named_interface(self) -> None:
        """The first entry has its interface; the rest are together."""
        entries = "add interfaces=ether2 name=red\nadd interfaces=all name=blue\n"
        assert self._left_with_none(entries) == {"ether2"}
        rows = _held(f"{_TWO}/ip vrf\n{entries}")
        assert rows[0].startswith("/ip vrf ether2 (red): an interface in a VRF")
        assert rows[1].startswith("/ip vrf interfaces=all (blue): every interface")
        # vlan20 is on ether2, and is in blue: no row says it is in none.
        assert len(rows) == 2

    def test_all_above_a_named_interface(self) -> None:
        """Nothing is left for the second entry to match."""
        entries = "add interfaces=all name=blue\nadd interfaces=ether2 name=red\n"
        assert self._left_with_none(entries) == set()
        row, = _held(f"{_TWO}/ip vrf\n{entries}")
        assert "(blue)" in row and "red" not in row

    def test_the_first_of_two_entries_has_the_interface(self) -> None:
        rows = _held(
            f"{_TWO}/ip vrf\nadd interfaces=ether3 name=red\nadd interfaces=ether3 name=blue\n",
        )
        assert rows[0].startswith("/ip vrf ether3 (red): ")
        assert "blue" not in "".join(rows)

    @pytest.mark.parametrize("line", [
        "add interfaces=all name=main", "set [ find name=main ] interfaces=all",
        "add interfaces=ether2 name=main",
    ])
    def test_main_is_the_global_table(self, line: str) -> None:
        assert self._left_with_none(line + "\n") == set()
        assert _held(f"{_TWO}/ip vrf\n{line}\n") == []
        assert _job(f"{_TWO}/ip vrf\n{line}\n", "juniper_junos").status.value == "completed"

    def test_an_interface_list_is_its_members(self) -> None:
        entries = "add interfaces=CUST name=red\n"
        assert self._left_with_none(entries) == {"ether2", "ether3"}
        rows = _held(f"{_TWO}/ip vrf\n{entries}")
        assert rows[0].startswith("/ip vrf ether2 (red), ether3 (red): ")
        assert rows[1].startswith("/ip vrf CUST (red): the name of an interface list")

    def test_a_disabled_entry_is_not_in_force(self) -> None:
        entries = "add disabled=yes interfaces=ether2 name=red\n"
        assert self._left_with_none(entries) == set()
        row, = _held(f"{_TWO}/ip vrf\n{entries}")
        assert row.startswith("/ip vrf red: disabled=yes, read as a VRF that is not in force")

    def test_the_menu_of_routeros_6(self) -> None:
        entries = "add interfaces=ether2 route-distinguisher=1:1 routing-mark=red\n"
        assert self._left_with_none(entries, "/ip route vrf") == {"ether2"}
        rows = _held(f"{_TWO}/ip route vrf\n{entries}")
        assert rows[0].startswith("/ip route vrf ether2 (red): ")

    def test_a_vlan_interface_on_such_a_port_keeps_its_address_and_is_named(self) -> None:
        entries = "add interfaces=ether2 name=red\n"
        assert _addresses(f"{_TWO}/ip vrf\n{entries}")["vlan20"] == ["203.0.113.129"]
        row = _held(f"{_TWO}/ip vrf\n{entries}")[-1]
        assert row.startswith("/ip vrf ether2: every VLAN interface on an interface")
        assert "no VRF names (1); " in row

    def test_a_vlan_interface_a_vrf_names_is_not_named_twice(self) -> None:
        rows = _held(f"{_TWO}/ip vrf\nadd interfaces=ether2,vlan20 name=red\n")
        assert len(rows) == 1

    def test_a_vlan_interface_on_a_vlan_interface(self) -> None:
        text = _HEAD + _PORTS + (
            "/interface vlan\nadd interface=ether2 name=outer vlan-id=20\n"
            "add interface=outer name=inner vlan-id=30\n"
            "/ip address\nadd address=192.0.2.1/24 interface=inner\n"
            "/ip vrf\nadd interfaces=ether2 name=red\n"
        )
        row = _held(text)[-1]
        assert row.startswith("/ip vrf ether2: every VLAN") and "no VRF names (2); " in row
        assert _addresses(text)["inner"] == ["192.0.2.1"]

    @pytest.mark.parametrize("named", ["vrrp7", "ether2"])
    def test_a_vrrp_group_goes_with_its_interface_or_its_port(self, named: str) -> None:
        text = (
            _HEAD + _PORTS + _VRRP + "/ip address\nadd address=198.51.100.1/24 interface=ether2\n"
            "add address=198.51.100.254 interface=vrrp7\n"
            f"/ip vrf\nadd interfaces={named} name=red\n"
        )
        port = next(i for i in _tree(text).interfaces if i.name == "ether2")
        assert port.vrrp_groups == []
        assert bool(port.ipv4_addresses) is (named == "vrrp7")

    def test_a_name_no_line_sets_anything_on(self) -> None:
        rows = _held(f"{_TWO}/ip vrf\nadd interfaces=ether9 name=red\n")
        assert rows[1].startswith("/ip vrf ether9: named by a VRF, and no line")
        assert self._left_with_none("add interfaces=ether9 name=red\n") == set()

    def test_a_vrf_with_no_interface_has_the_row_of_its_menu(self) -> None:
        tree = _tree(f"{_TWO}/ip vrf\nadd name=red\n")
        assert "/ip vrf" in tree.dropped_tier3_sections
        assert _held(f"{_TWO}/ip vrf\nadd name=red\n") == []


    def test_which_to_check_is_said_however_many_there_are(self) -> None:
        text = _HEAD + _PORTS + "/interface vlan\n" + "".join(
            f"add interface=ether{2 + n % 2} name=v{n} vlan-id={n}\n" for n in range(100, 160)
        ) + "/ip vrf\nadd interfaces=ether2,ether3 name=red\n"
        row = _held(text)[-1]
        assert row.startswith("/ip vrf ether2, ether3: every VLAN interface")
        assert "no VRF names (60); " in row

    @pytest.mark.parametrize(("name", "lists"), [
        ("CUST", "/interface list\nadd include=LAN name=CUST\n"), ("static", ""),
    ])
    def test_a_list_whose_members_no_line_names(self, name: str, lists: str) -> None:
        text = (
            _HEAD + _PORTS + lists + "/ip address\nadd address=192.0.2.1/24 interface=ether1\n"
            f"/ip vrf\nadd interfaces={name} name=red\n"
        )
        (row,) = _held(text)
        assert row.startswith(f"/ip vrf {name} (red): an interface list whose interfaces are not all ")
        assert "not translated" not in row
        assert _addresses(text)["ether1"] == ["192.0.2.1"]

    def test_a_list_with_member_lines_and_an_include(self) -> None:
        text = (
            _HEAD + _PORTS + "/interface list\nadd include=LAN name=CUST\n"
            "/interface list member\nadd interface=ether2 list=CUST\n"
            "/ip address\nadd address=192.0.2.1/24 interface=ether1\n"
            "add address=198.51.100.1/24 interface=ether2\n"
            "/ip vrf\nadd interfaces=CUST name=red\n"
        )
        member, by_list, others = _held(text)
        assert member.startswith("/ip vrf ether2 (red): an interface in a VRF")
        assert by_list.startswith("/ip vrf CUST (red): the name of an interface list")
        assert others.startswith("/ip vrf CUST (red): an interface list whose interfaces are not all ")
        assert _addresses(text) == {"ether1": ["192.0.2.1"], "ether2": [], "ether3": []}

    def test_an_interface_with_the_name_of_such_a_list(self) -> None:
        text = (
            _HEAD + _PORTS.replace("name=ether3", "name=static")
            + "/ip address\nadd address=192.0.2.1/24 interface=static\n"
            "/ip vrf\nadd interfaces=static name=red\n"
        )
        (row,) = _held(text)
        assert row.startswith("/ip vrf static (red): an interface in a VRF")
        assert _addresses(text)["static"] == []


#: The usual layout of RouterOS 7: a bridge that filters VLANs, and a
#: VLAN interface on the bridge for each VLAN that is routed.
_BRIDGE = _HEAD + _PORTS + """\
/interface bridge
add name=bridge1 vlan-filtering=yes
/interface vlan
add interface=bridge1 name=vlan20 vlan-id=20
add interface=bridge1 name=vlan30 vlan-id=30
/interface bridge port
add bridge=bridge1 interface=ether2
/interface bridge vlan
add bridge=bridge1 tagged=bridge1,ether2 vlan-ids=20,30
/ip address
add address=192.0.2.1/24 interface=vlan20
add address=203.0.113.1/24 interface=vlan30
"""


class TestAVLANInterfaceOnABridge:
    @pytest.mark.parametrize("target", list_public_codecs())
    def test_a_vrf_that_names_it(self, target: str) -> None:
        job = _job(f"{_BRIDGE}/ip vrf\nadd interfaces=vlan20 name=red\n", target)
        assert "192.0.2.1" not in (job.rendered or "")
        assert "203.0.113.1" in (job.rendered or "")
        assert "192.0.2.1" in (_job(_BRIDGE, target).rendered or "")
        assert job.status.value == "partial"

    @pytest.mark.parametrize("target", list_public_codecs())
    def test_a_vrf_that_names_the_bridge(self, target: str) -> None:
        job = _job(f"{_BRIDGE}/ip vrf\nadd interfaces=bridge1 name=red\n", target)
        assert "192.0.2.1" in (job.rendered or "") and "203.0.113.1" in (job.rendered or "")
        assert job.status.value == "partial"
        assert [row for row in job.dropped_tier3_sections if holds_the_job(row)][-1].startswith(
            "/ip vrf bridge1: every VLAN interface on an interface that is in a VRF",
        )


class TestTheRows:
    def test_a_row_for_each_thing_left_out(self) -> None:
        rows = _tree(_WITH_THE_FORMS).dropped_tier3_sections
        assert not [row for row in rows if is_left_out_row(row)]
        assert "/ip vrf" not in rows
        assert [row for row in rows if holds_the_job(row)] == [
            "/ip route: 2 route(s) whose gateway is an interface in a VRF, and no VRF of a "
            "RouterOS config is read; not translated; the job is partial for this",
            "/ip vrf ether2 (red), vlan50 (red), ether3 (blue): an interface in a VRF, "
            "and no VRF of a RouterOS config is read; its addresses, DHCP client, DHCP "
            "pools and VRRP groups, and the routes out of it, are not translated; the "
            "job is partial for this",
        ]
        assert [row for row in rows if "dhcp1: interface= an interface in a VRF" in row]

    def test_a_config_with_no_vrf_has_none(self) -> None:
        assert _held(_WITHOUT_THEM) == []
        assert not [r for r in _tree(_WITHOUT_THEM).dropped_tier3_sections if "vrf" in r]

    def test_the_rows_are_bounded(self) -> None:
        names = [f"vlan{n}" for n in range(1000, 1060)]
        text = _HEAD + _PORTS + "/interface vlan\n" + "".join(
            f"add interface=ether1 name={name} vlan-id={name[4:]}\n" for name in names
        ) + f"/ip vrf\nadd interfaces={','.join(names)} name=red\n"
        row, = _held(text)
        assert "and 57 more" in row and "vlan1059" not in row
