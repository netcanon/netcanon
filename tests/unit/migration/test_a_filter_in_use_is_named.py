"""A filter a config has in use has a row that says where.

No output holds a packet filter, and every parser has a row for a
filter's rules.  Where the filter was in use -- on a port, on the vty
lines, on the control plane -- had no row on most platforms and one
without the place on others, so a job could say ``completed`` and tell
nobody that a port, or the way into the device, was no longer held to a
list.  ``netcanon/migration/_filters_in_use.py`` reads each platform's
own statement of a use.

Every row below is typed by hand from the config beside it, without the
words that say it holds the job, which every row a parser gives ends with
(``test_a_filter_in_force_holds_the_job.py``).  What this
module does not see: a use in a grammar that is not written here.

UNVERIFIED: NX-OS ``ip port access-group``, ``mac port access-group``
and ``ipv6 port traffic-filter``, and the ``mgmt`` and ``data`` words of
an OS10 ``control-plane`` list.  They were read on pages that are not
the vendor's; no committed input has them.  A device's own config with
such a line would settle the form.
"""

from __future__ import annotations

import pytest

from netcanon.migration._filters_in_use import (
    PLACES_SHOWN,
    USES_SHOWN,
    filters_in_use_cli,
    filters_in_use_junos,
)
from netcanon.migration._tier3_detection import holds_the_job, row_that_holds_the_job
from netcanon.migration.codecs._helpers import held_by
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_ROW = "filter in use: "

#: A source codec and a config of it, and every row for a use it has.
USES: dict[str, tuple[str, str, list[str]]] = {
    "ios-xe": (
        "cisco_iosxe_cli",
        "hostname r1\n"
        "!\n"
        "interface GigabitEthernet1/0/1\n"
        " ip address 192.0.2.1 255.255.255.0\n"
        " ip access-group BLOCK in\n"
        " ipv6 traffic-filter BLOCK6 out\n"
        "!\n"
        "interface GigabitEthernet1/0/2\n"
        " ip access-group BLOCK in\n"
        " mac access-group MACS in\n"
        "!\n"
        "line con 0\n"
        "line vty 0 4\n"
        " access-class 10 in vrf-also\n"
        " ipv6 access-class MGMT6 in\n"
        "line vty 5 15\n"
        " access-class 10 in vrf-also\n"
        "!\n"
        "end\n",
        [
            "access-class 10 in vrf-also, on line vty 0 4, vty 5 15",
            "ipv6 access-class MGMT6 in, on line vty 0 4",
            "ip access-group BLOCK in, on interface GigabitEthernet1/0/1, GigabitEthernet1/0/2",
            "ipv6 traffic-filter BLOCK6 out, on interface GigabitEthernet1/0/1",
            "mac access-group MACS in, on interface GigabitEthernet1/0/2",
        ],
    ),
    "eos": (
        "arista_eos",
        "hostname sw1\n"
        "!\n"
        "interface Ethernet1\n"
        "   no switchport\n"
        "   ip address 192.0.2.1/24\n"
        "   ip access-group BLOCK in\n"
        "!\n"
        "system control-plane\n"
        "   ip access-group CP vrf MGMT in\n"
        "!\n"
        "management ssh\n"
        "   ip access-group ADMINS in\n"
        "!\n"
        "management api http-commands\n"
        "   no shutdown\n"
        "   !\n"
        "   vrf MGMT\n"
        "      no shutdown\n"
        "      ip access-group API\n"
        "!\n"
        "end\n",
        [
            "ip access-group CP vrf MGMT in, on system control-plane",
            "ip access-group ADMINS in, on management ssh",
            "ip access-group API, on management api http-commands vrf MGMT",
            "ip access-group BLOCK in, on interface Ethernet1",
        ],
    ),
    "aos-s": (
        "aruba_aoss",
        "; J9727A Configuration Editor; Created on release #WB.16.10.0001\n"
        "hostname \"sw1\"\n"
        "interface 5\n"
        "   ip access-group \"BLOCK\" in\n"
        "   exit\n"
        "vlan 10\n"
        "   name \"users\"\n"
        "   untagged 1-10\n"
        "   ip access-group \"USERS OUT\" vlan-out\n"
        "   exit\n",
        [
            "ip access-group \"BLOCK\" in, on interface 5",
            "ip access-group \"USERS OUT\" vlan-out, on vlan 10",
        ],
    ),
    "aos-s with its indentation lost": (
        "aruba_aoss",
        "; J9727A Configuration Editor; Created on release #WB.16.10.0001\n"
        "hostname \"sw1\"\n"
        "vlan 10\n"
        "name \"users\"\n"
        "untagged 1-10\n"
        "ip access-group \"USERS\" in\n"
        "exit\n",
        ["ip access-group \"USERS\" in, on vlan 10"],
    ),
    "aos-cx": (
        "aruba_aoscx",
        "!Version ArubaOS-CX GL.10.10.1000\n"
        "hostname sw1\n"
        "vlan 1\n"
        "vlan 10\n"
        "    apply access-list ip USERS in\n"
        "interface 1/1/1\n"
        "    no shutdown\n"
        "    apply access-list ip BLOCK routed-in\n"
        "    apply access-list mac MACS out\n"
        "apply access-list ip ADMINS control-plane vrf mgmt\n"
        "apply access-list ip EVERYWHERE in\n",
        [
            "apply access-list ip ADMINS, on control-plane vrf mgmt",
            "apply access-list ip USERS in, on vlan 10",
            "apply access-list ip BLOCK routed-in, on interface 1/1/1",
            "apply access-list mac MACS out, on interface 1/1/1",
            "apply access-list ip EVERYWHERE in",
        ],
    ),
    "nx-os": (
        "cisco_nxos",
        "hostname sw1\n"
        "\n"
        "interface mgmt0\n"
        "  vrf member management\n"
        "  ip access-group ADMINS in\n"
        "\n"
        "interface Ethernet1/1\n"
        "  ip port access-group PORTS in\n"
        "  ipv6 traffic-filter BLOCK6 in\n"
        "  mac port access-group MACS\n"
        "line console\n"
        "line vty\n"
        "  access-class VTY in\n",
        [
            "ip access-group ADMINS in, on interface mgmt0",
            "access-class VTY in, on line vty",
            "ip port access-group PORTS in, on interface Ethernet1/1",
            "ipv6 traffic-filter BLOCK6 in, on interface Ethernet1/1",
            "mac port access-group MACS, on interface Ethernet1/1",
        ],
    ),
    "os10": (
        "dell_os10",
        "! Version 10.5.2.0\n"
        "hostname sw1\n"
        "!\n"
        "interface ethernet1/1/1\n"
        " no shutdown\n"
        " ip access-group BLOCK in\n"
        "!\n"
        "control-plane\n"
        " ip access-group ADMINS mgmt in\n"
        "!\n"
        "line vty\n"
        " ip access-class VTY\n",
        [
            "ip access-group ADMINS mgmt in, on control-plane",
            "ip access-class VTY, on line vty",
            "ip access-group BLOCK in, on interface ethernet1/1/1",
        ],
    ),
    "ios-xr": (
        "cisco_iosxr",
        "hostname r1\n"
        "line default\n"
        " access-class ingress VTY\n"
        "!\n"
        "interface GigabitEthernet0/0/0/1.100 l2transport\n"
        " encapsulation dot1q 100\n"
        " ethernet-services access-group MACS ingress\n"
        "!\n"
        "interface GigabitEthernet0/0/0/2\n"
        " ipv4 address 192.0.2.1 255.255.255.0\n"
        " ipv4 access-group BLOCK ingress hardware-count\n"
        " ipv6 access-group BLOCK6 egress\n"
        "!\n"
        # Held for an interface the router does not have: not in force.
        "interface preconfigure GigabitEthernet0/0/0/9\n"
        " ipv4 access-group ABSENT ingress\n"
        "!\n"
        "end\n",
        [
            "access-class ingress VTY, on line default",
            "ethernet-services access-group MACS ingress, on interface GigabitEthernet0/0/0/1.100",
            "ipv4 access-group BLOCK ingress, on interface GigabitEthernet0/0/0/2",
            "ipv6 access-group BLOCK6 egress, on interface GigabitEthernet0/0/0/2",
        ],
    ),
    "junos": (
        "juniper_junos",
        "set system host-name r1\n"
        "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24\n"
        "set interfaces ge-0/0/0 unit 0 family inet filter input-list [ FIRST SECOND ]\n"
        "set interfaces ge-0/0/0 unit 0 family inet6 filter output BLOCK6\n"
        "set interfaces ge-0/0/1 unit 0 family ethernet-switching filter input PORTS\n"
        "set interfaces ge-0/0/2 unit 5 filter output ANY\n"
        "set interfaces lo0 unit 0 family inet filter input ADMINS\n"
        "set vlans users vlan-id 10\n"
        "set vlans users forwarding-options filter input USERS\n",
        [
            "family inet filter input ADMINS, on interface lo0.0",
            "family inet filter input-list FIRST, on interface ge-0/0/0.0",
            "family inet filter input-list SECOND, on interface ge-0/0/0.0",
            "family inet6 filter output BLOCK6, on interface ge-0/0/0.0",
            "family ethernet-switching filter input PORTS, on interface ge-0/0/1.0",
            "filter output ANY, on interface ge-0/0/2.5",
            "filter input USERS, on vlan users",
        ],
    ),
    "junos as it prints": (
        "juniper_junos",
        "system {\n    host-name r1;\n}\n"
        "interfaces {\n"
        "    lo0 {\n"
        "        unit 0 {\n"
        "            family inet {\n"
        "                filter {\n"
        "                    input-list [ FIRST SECOND ];\n"
        "                    output LAST;\n"
        "                }\n"
        "                address 192.0.2.1/32;\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "    ge-0/0/1 {\n"
        "        unit 0 {\n"
        "            family inet {\n"
        "                inactive: filter {\n"
        "                    input OFF;\n"
        "                }\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n",
        [
            "family inet filter input-list FIRST, on interface lo0.0",
            "family inet filter input-list SECOND, on interface lo0.0",
            "family inet filter output LAST, on interface lo0.0",
        ],
    ),
    "junos groups": (
        "juniper_junos",
        "set system host-name r1\n"
        "set groups GUARD interfaces lo0 unit 0 family inet filter input ADMINS\n"
        "set groups UNUSED interfaces lo0 unit 0 family inet filter input NOBODY\n"
        "set apply-groups GUARD\n"
        "set interfaces lo0 unit 0 family inet address 192.0.2.1/32\n",
        ["family inet filter input ADMINS, on interface lo0.0 (group GUARD)"],
    ),
    "vyos": (
        "vyos",
        "interfaces {\n"
        "    ethernet eth0 {\n"
        "        address 192.0.2.1/24\n"
        "        firewall {\n"
        "            in {\n                name WAN_IN\n            }\n"
        "            local {\n                ipv6-name WAN6_LOCAL\n            }\n"
        "        }\n"
        "        vif 10 {\n"
        "            address 198.51.100.1/24\n"
        "            firewall {\n"
        "                out {\n                    name USERS\n                }\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n"
        "system {\n    host-name r1\n}\n",
        [
            "firewall local ipv6-name WAN6_LOCAL, on interface eth0",
            "firewall in name WAN_IN, on interface eth0",
            "firewall out name USERS, on interface eth0.10",
        ],
    ),
    "vyos set form": (
        "vyos",
        "set interfaces ethernet eth0 address '192.0.2.1/24'\n"
        "set interfaces ethernet eth0 firewall in name 'WAN_IN'\n"
        "set interfaces ethernet eth0 firewall in ipv6-name 'WAN6_IN'\n"
        "set firewall interface eth1 local name 'LAN_LOCAL'\n"
        "set firewall name LAN_LOCAL default-action 'drop'\n"
        "set firewall zone LAN from WAN firewall name 'WAN_LAN'\n"
        "set system host-name 'r1'\n",
        [
            "firewall local name LAN_LOCAL, on interface eth1",
            "firewall in name WAN_IN, on interface eth0",
            "firewall in ipv6-name WAN6_IN, on interface eth0",
            "from WAN firewall name WAN_LAN, on zone LAN",
        ],
    ),
}


#: A source codec, a config of it whose server's own line names a list,
#: and every row for a use it has.  The forms are the vendors' command
#: references', read as the text of their pages is indexed.
OF_A_SERVER: dict[str, tuple[str, str, list[str]]] = {
    "ios-xe": (
        "cisco_iosxe_cli",
        "hostname r1\n"
        "!\n"
        "interface GigabitEthernet1/0/1\n"
        " ip address 192.0.2.1 255.255.255.0\n"
        " ip access-group BLOCK in\n"
        "!\n"
        "ip http server\n"
        "ip http access-class ipv4 WEB\n"
        "ip http access-class ipv6 WEB6\n"
        "ntp access-group peer 10\n"
        "ntp access-group ipv6 serve-only CLOCK6 kod\n"
        "snmp-server group OPS v3 priv read ALL access 50\n"
        "snmp-server group OPS6 v3 auth access ipv6 NMS6\n"
        "snmp-server group OPS7 v3 priv context vlan- match prefix read ALL access 52\n"
        "snmp-server group OPS8 v3 priv access ipv6 NMS6 53 context vlan-1\n"
        "snmp-server group OPS9 v3 priv access ipv6 NMS6 context vlan-1\n"
        "snmp-server group fakeCommunity v2c access 51\n"
        "end\n",
        [
            "ip http access-class ipv4 WEB",
            "ip http access-class ipv6 WEB6",
            "ntp access-group peer 10",
            "ntp access-group ipv6 serve-only CLOCK6 kod",
            "snmp-server group OPS v3 priv read ALL access 50",
            "snmp-server group OPS6 v3 auth access ipv6 NMS6",
            "snmp-server group OPS7 v3 priv context vlan- match prefix read ALL access 52",
            "snmp-server group OPS8 v3 priv access ipv6 NMS6 53",
            "snmp-server group OPS9 v3 priv access ipv6 NMS6",
            "ip access-group BLOCK in, on interface GigabitEthernet1/0/1",
        ],
    ),
    "ios-xe, by number": (
        "cisco_iosxe_cli",
        "hostname r1\n!\nip http access-class 10\nend\n",
        ["ip http access-class 10"],
    ),
    "nx-os": (
        "cisco_nxos",
        "hostname n1\n"
        "ntp access-group peer ALLOW\n"
        "ntp access-group serve DROP\n",
        ["ntp access-group peer ALLOW", "ntp access-group serve DROP"],
    ),
    "eos": (
        "arista_eos",
        "hostname sw1\n"
        "!\n"
        "snmp-server ipv4 access-list NMS\n"
        "snmp-server ipv6 access-list NMS6 vrf MGMT\n"
        "!\n"
        "end\n",
        [
            "snmp-server ipv4 access-list NMS",
            "snmp-server ipv6 access-list NMS6 vrf MGMT",
        ],
    ),
    "ios xr": (
        "cisco_iosxr",
        "hostname r1\n"
        "ntp\n"
        " server 192.0.2.9\n"
        " access-group ipv4 peer PEERS\n"
        " access-group vrf MGMT ipv6 serve CLOCK6\n"
        " access-group query-only ASK\n"
        "!\n"
        "ssh server v2\n"
        "ssh server vrf MGMT ipv4 access-list ADMINS ipv6 access-list ADMINS6\n"
        "ssh server netconf vrf MGMT ipv4 access-list ADMINS\n"
        "end\n",
        [
            "access-group ipv4 peer PEERS, on ntp",
            "access-group vrf MGMT ipv6 serve CLOCK6, on ntp",
            "access-group query-only ASK, on ntp",
            "ssh server vrf MGMT ipv4 access-list ADMINS ipv6 access-list ADMINS6",
            "ssh server netconf vrf MGMT ipv4 access-list ADMINS",
        ],
    ),
}


def _uses(rows: list[str]) -> list[str]:
    """The uses a parser's or a job's *rows* say, each of which holds the
    job."""
    uses = [row for row in rows if row.startswith(_ROW)]
    assert all(map(holds_the_job, uses)), uses
    return [row.removeprefix(_ROW).removesuffix(row_that_holds_the_job("")) for row in uses]


@pytest.mark.parametrize("which", USES)
def test_each_use_has_one_row_that_says_where(which: str) -> None:
    codec, config, expected = USES[which]
    rows = get_codec(codec).parse(config).dropped_tier3_sections
    if codec == "vyos":
        # The order in which a set form's nodes come is the reader's own.
        assert sorted(_uses(rows)) == sorted(expected)
    else:
        assert _uses(rows) == expected
    # No second row for the same use, under the statement or its words.
    others = [row for row in rows if not row.startswith(_ROW)]
    for word in ("access-group", "access-class", "traffic-filter", "apply access-list", "vlans <name>"):
        assert not [row for row in others if word in row], others


@pytest.mark.parametrize("which", OF_A_SERVER)
def test_a_list_of_a_server_has_one_row(which: str) -> None:
    codec, config, expected = OF_A_SERVER[which]
    rows = get_codec(codec).parse(config).dropped_tier3_sections
    assert _uses(rows) == expected
    # No second row for the same line, under the command's words.
    others = [row for row in rows if not row.startswith(_ROW)]
    assert not [row for row in others if row in ("ntp access-group", "snmp-server")], others
    # The name of a v1 or v2c group can be a community string.
    assert not [row for row in rows if "fakeCommunity" in row], rows


def test_the_servers_other_lines_keep_their_row() -> None:
    _codec, config, _expected = OF_A_SERVER["ios-xe"]
    assert "ip http" in get_codec("cisco_iosxe_cli").parse(config).dropped_tier3_sections
    _codec, config, _expected = OF_A_SERVER["ios xr"]
    assert "ssh server" in get_codec("cisco_iosxr").parse(config).dropped_tier3_sections


@pytest.mark.parametrize("line", [
    "no ip http access-class ipv4 WEB",
    "ntp server 192.0.2.9",
    "ntp access-group match-all",
    "snmp-server ipv4 dscp 10",
    "snmp-server group OPS v3 priv read ALL",
    "ssh server vrf MGMT",
    "username x access-class ipv4 WEB",
])
def test_a_server_line_that_names_no_list_is_no_use(line: str) -> None:
    assert filters_in_use_cli(f"{line}\n") == []


#: A source codec, the line of a community or a user that a list
#: restricts, and what the row that counts it says of the list.
NAMED_IN_THE_COUNT: dict[str, tuple[str, str, str]] = {
    "ios-xe": (
        "cisco_iosxe_cli",
        "snmp-server community fakeSecret view OPS RO ipv6 NMS6 10\n",
        "(view OPS ipv6 NMS6 10)",
    ),
    "ios-xe, no access": ("cisco_iosxe_cli", "snmp-server community fakeSecret 10\n", "(10)"),
    "eos": ("arista_eos", "snmp-server community fakeSecret ro NMS\n", "(NMS)"),
    "nx-os": (
        "cisco_nxos",
        "snmp-server community fakeSecret group network-operator\n"
        "snmp-server community fakeSecret use-ipv4acl NMS use-ipv6acl NMS6\n",
        "(use-ipv4acl NMS use-ipv6acl NMS6)",
    ),
    "nx-os, a user": (
        "cisco_nxos",
        "snmp-server user fakeSecret network-operator auth sha 0xfake localizedkey\n"
        "snmp-server user fakeSecret use-ipv4acl NMS\n",
        "(snmp-server user <name> use-ipv4acl NMS)",
    ),
    "nx-os, a user with two lines": (
        "cisco_nxos",
        "snmp-server user fakeSecret network-operator auth sha 0xfake localizedkey\n"
        "snmp-server user fakeSecret use-ipv4acl NMS\n"
        "snmp-server user fakeSecret use-ipv6acl NMS6\n",
        "1 SNMPv3 user(s) answered only to the hosts of an ACL "
        "(snmp-server user <name> use-ipv4acl NMS, use-ipv6acl NMS6)",
    ),
    "nx-os, a community with two lines": (
        "cisco_nxos",
        "snmp-server community fakeSecret group network-operator\n"
        "snmp-server community fakeSecret use-ipv4acl NMS\n"
        "snmp-server community fakeSecret use-ipv6acl NMS6\n",
        "(use-ipv4acl NMS, use-ipv6acl NMS6)",
    ),
    "os10": ("dell_os10", "snmp-server community fakeSecret ro acl NMS\n", "(acl NMS)"),
    "ios xr": (
        "cisco_iosxr",
        "snmp-server community fakeSecret RO SystemOwner IPv4 NMS IPv6 NMS6\n",
        "(IPv4 NMS IPv6 NMS6)",
    ),
    "ios xr, a bare name": (
        "cisco_iosxr", "snmp-server community fakeSecret RO NMS\n", "(NMS)",
    ),
    "aos-cx": (
        "aruba_aoscx",
        "snmp-server community fakeSecret\n    access-list NMS\n",
        "(access-list NMS)",
    ),
    "junos": (
        "juniper_junos",
        "set snmp community fakeSecret client-list-name NMS\n",
        "(client-list-name NMS)",
    ),
}


@pytest.mark.parametrize("which", NAMED_IN_THE_COUNT)
def test_the_row_that_counts_a_restricted_community_names_the_list(which: str) -> None:
    codec, lines, said = NAMED_IN_THE_COUNT[which]
    first = "set system host-name r1\n" if codec == "juniper_junos" else "hostname r1\n"
    rows = get_codec(codec).parse(first + lines).dropped_tier3_sections
    assert len([row for row in rows if said in row]) == 1, rows
    assert not [row for row in rows if "fakeSecret" in row], rows


@pytest.mark.parametrize("words", [
    # The rest of a community string of several words.
    '"fake secret" RO 10',
    "fake secret RO",
    "fake secret RO 10",
    "fake secret",
    # A form that is not known.
    "fake RO 10 more",
    "fake group ops",
    "fake view",
    "fake",
    "fake RO",
])
def test_no_word_is_shown_of_a_line_that_is_not_read_whole(words: str) -> None:
    assert held_by(words.split()[1:]) == ""


def test_many_lists_are_counted_and_not_all_named() -> None:
    lines = "".join(f"snmp-server community c{n} RO {n}\n" for n in range(1, 41))
    rows = get_codec("cisco_iosxe_cli").parse("hostname r1\n" + lines).dropped_tier3_sections
    assert len([row for row in rows if "40 community(ies)" in row and "(1, 2, 3 and 37 more)" in row]) == 1


def test_every_job_of_such_a_config_says_it() -> None:
    codec, config, expected = USES["ios-xe"]
    for target in list_public_codecs():
        job = run_plan_with_checked_names(
            get_codec(codec), get_codec(target), config, port_rename_map={},
        )
        assert _uses(job.dropped_tier3_sections) == expected, target


def test_a_line_that_is_no_use_has_no_row() -> None:
    config = (
        "ip access-list extended BLOCK\n"
        " permit ip any any\n"
        "class-map match-any C\n"
        " match access-group name BLOCK\n"
        "interface Gi1/0/1\n"
        " ip igmp access-group JOINS\n"
        " no ip access-group BLOCK in\n"
        " description ip access-group BLOCK in\n"
        "username x access-class 10\n"
    )
    assert filters_in_use_cli(config) == []


def test_the_lines_of_a_banner_are_no_use() -> None:
    config = (
        "hostname r1\n"
        "banner motd ^C\n"
        "interface GigabitEthernet1/0/1\n"
        " ip access-group TEXT in\n"
        "^C\n"
        "end\n"
    )
    assert _uses(get_codec("cisco_iosxe_cli").parse(config).dropped_tier3_sections) == []


def test_a_use_under_a_header_that_is_no_place_names_none() -> None:
    config = "interface Gi1/0/1\n shutdown\nfrobnicate here\n ip access-group BLOCK in\n"
    assert filters_in_use_cli(config) == [f"{_ROW}ip access-group BLOCK in"]


def test_one_filter_on_many_ports_is_one_row_that_names_them() -> None:
    ports = [f"Gi1/0/{n}" for n in range(1, PLACES_SHOWN + 4)]
    config = "".join(f"interface {port}\n ip access-group BLOCK in\n" for port in ports)
    assert filters_in_use_cli(config) == [
        f"{_ROW}ip access-group BLOCK in, on interface {', '.join(ports[:PLACES_SHOWN])} and 3 more",
    ]
    of_a_switch = "".join(f"interface {port}\n ip access-group BLOCK in\n" for port in ports[:48])
    assert filters_in_use_cli(of_a_switch)[0].endswith("Gi1/0/47, Gi1/0/48")


@pytest.mark.parametrize(("header", "place"), [
    ("interface Ethernet 1/1", "interface Ethernet1/1"),
    ("interface Ethernet1/1", "interface Ethernet1/1"),
    ("interface port-channel 10", "interface port-channel10"),
    ("interface TenGigE 0/0/0/1.20 l2transport", "interface TenGigE0/0/0/1.20"),
    ("interface range ethernet 1/1/1 - 4", "interface range ethernet1/1/1 - 4"),
    ("interface 1", "interface 1"),
    ("vlan 2", "vlan 2"),
    ("line vty 0 4", "line vty 0 4"),
])
def test_an_interface_is_named_as_one_word(header: str, place: str) -> None:
    """Written apart, a type and its number are the name the parsers
    read, so one port is one place however its header is written."""
    assert filters_in_use_cli(f"{header}\n ip access-group BLOCK in\n") == [
        f"{_ROW}ip access-group BLOCK in, on {place}",
    ]


def test_what_guards_the_device_comes_first_and_is_never_cut() -> None:
    ports = "".join(
        f"interface Gi1/0/{n}\n ip access-group LIST{n} in\n" for n in range(USES_SHOWN + 100)
    )
    rows = filters_in_use_cli(ports + "line vty 0 4\n access-class ADMINS in\n")
    assert rows[0] == f"{_ROW}access-class ADMINS in, on line vty 0 4"
    assert rows[1] == f"{_ROW}ip access-group LIST0 in, on interface Gi1/0/0"
    assert len(rows) == USES_SHOWN + 1
    assert rows[-1] == "(101 more filters in use; not listed)"


def test_a_group_applied_below_the_top_is_in_use_and_a_node_s_group_is() -> None:
    config = (
        "set groups HERE interfaces <ge-*> unit <*> family inet filter input F\n"
        "set groups node0 interfaces fxp0 unit 0 family inet filter input G\n"
        "set apply-groups \"${node}\"\n"
        "set interfaces ge-0/0/0 apply-groups HERE\n"
        "set interfaces ge-0/0/1 apply-groups-except NOT\n"
        "set groups NOT interfaces ge-0/0/1 unit 0 family inet filter input H\n"
    )
    assert filters_in_use_junos(config) == [
        f"{_ROW}family inet filter input G, on interface fxp0.0 (group node0)",
        f"{_ROW}family inet filter input F, on interface <ge-*>.<*> (group HERE)",
    ]
