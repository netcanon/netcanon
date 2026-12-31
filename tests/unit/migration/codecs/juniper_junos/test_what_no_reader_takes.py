"""A Junos statement that no reader takes is a row, and so is a line in
no hierarchy level.

The Junos parser reads a set form (a hierarchical text is converted to
one first) a statement at a time, and its readers take a handful of
hierarchy levels: the interfaces, the VLANs, the routing instances, the
host name, the time zone, the domain and name servers, the users, NTP,
syslog hosts, the DHCP pools, the static routes, SNMP and the VXLAN
switch options.  The Tier-3 detector gave a row to firewall filters, a
few security levels, three kinds of policy option and class of
service.  Every other statement was in no output and no row -- the
routing protocols, SSH, the root password, syslog files, login classes,
the chassis, SNMP views, the rest of SNMPv3, PoE, storm control -- in
jobs that said ``completed``; a statement of an applied group was in no
row even where the detector names its kind; and a line in no hierarchy
level was dropped with nothing said.

Now each such statement is a row (``_tier3_detection.unread_level_rows``):
``set`` and its path down to the first word no reader takes (``set
system services ssh``), with the next word for a level no reader takes
at all (``set protocols bgp``), never a name or a value.  A statement of
an applied group is a row as the same statement at the top would be.
The lines in no hierarchy level -- a line that is no statement, or a
statement whose first word is no top-level statement the parser knows --
are counted in one row that shows none of their text, numbered as the
text that was given numbers its lines.

The check reads the text with a list of the paths the readers take,
the top-level words and what the detector's patterns take, all typed
here, and holds the rows to it: each statement that list does not read
is said by a row, each row says such a statement, and the lines in no
level are counted.  Then it takes every line a row names out of the
text and asks the parser again: the tree is the same tree, so no row
names a statement that is read.  And each path the list says is read
has a statement here that moves the tree.  The check is handed the
parser with the rows taken out, with a row for a path that is read, with
a read path taken off the parser's list, with every word at the top
taken for a top-level statement and with the lines in no level left
uncounted, and has to fail.

A statement of a VLAN or of a routing instance is under a name an
operator chose, and its row has ``<name>`` in the name's place (``set
routing-instances <name> protocols bgp``): when these rows were first
made both levels counted as read, and what their readers left out was
in no output and no row.  A VLAN with no number (``vlan-id none``) is
no record of the tree, and is in one row by its name.

A block ``display max-depth`` does not show (``family inet { ... }``)
is written as its bare path, the line an empty block is written as, and
what is in it is not in the text.  The parser is told which lines those
are, and each is a row wherever it is: ``set`` and the path down to the
deepest level a reader takes in whole or in part, never a word below it
(``set snmp community``, not the community, whose name is a secret);
two such blocks that end at one label are one row.  The check reads
which blocks are not shown from the hierarchical text, by hand.  A bare
line of a set form is an empty block, and says nothing.

A statement under a path a reader takes that the reader then does not
take (``set interfaces ge-0/0/0 unit 0 family inet rpf-check``) is a
row as well, after the others: what each reader takes is typed in
``unread_below_by_hand.py``, with an example of each that moves the
tree.  Up to 0.8.2 such a statement was in no output and no row.

Not reached: a statement that is read only where another is not there
(a unit's description beside its port's); a ``delete`` line, which the
parser does not read at all (pinned below); and a job onto Junos with no
name moved, which writes an applied group's body as it was and still
has its rows (pinned below).
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration._tier3_detection import (
    LEFT_OUT_ROWS_SHOWN,
    detect_tier3_sections_junos,
    is_left_out_row,
    is_no_command_row,
)
from netcanon.migration.codecs.juniper_junos import parse as jp
from netcanon.migration.codecs.juniper_junos import unread_below as ub
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.codecs.juniper_junos.unread_below_by_hand import READ_BELOW, example_of, line_of, path_below
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

#: The paths of the statements a reader of the parser takes, with all
#: that is under them, typed from ``_dispatch_set`` and the handlers it
#: calls (``version`` from ``_extract_version``; ``groups`` and
#: ``apply-groups`` from ``read_intent``).
READ = frozenset({
    ("version",),
    ("groups",),
    ("apply-groups",),
    ("interfaces",),
    ("vlans", "<name>", "vlan-id"),
    ("vlans", "<name>", "description"),
    ("vlans", "<name>", "l3-interface"),
    ("vlans", "<name>", "vxlan", "vni"),
    ("routing-instances", "<name>", "instance-type"),
    ("routing-instances", "<name>", "route-distinguisher"),
    ("routing-instances", "<name>", "description"),
    ("routing-instances", "<name>", "vrf-target"),
    ("routing-instances", "<name>", "interface"),
    ("routing-instances", "<name>", "routing-options", "static", "route"),
    ("routing-instances", "<name>", "routing-options", "static", "defaults"),
    ("routing-instances", "<name>", "routing-options", "rib"),
    ("routing-instances", "<name>", "protocols", "evpn", "ip-prefix-routes", "vni"),
    ("system", "host-name"),
    ("system", "time-zone"),
    ("system", "domain-name"),
    ("system", "name-server"),
    ("system", "management-instance"),
    ("system", "services", "dhcp-local-server"),
    ("system", "services", "dhcp"),
    ("system", "ntp", "server"),
    ("system", "syslog", "host"),
    ("system", "syslog", "routing-instance"),
    ("system", "login", "user"),
    ("access", "address-assignment", "pool"),
    ("routing-options", "static", "route"),
    ("routing-options", "static", "defaults"),
    ("routing-options", "rib"),
    ("snmp", "community"),
    ("snmp", "location"),
    ("snmp", "contact"),
    ("snmp", "trap-group"),
    ("snmp", "v3", "usm", "local-engine"),
    ("snmp", "v3", "vacm", "security-to-group"),
    ("switch-options", "vtep-source-interface"),
    ("switch-options", "vxlan-port"),
    ("protocols", "vrrp", "version-3"),
    ("logical-systems", "<name>", "interfaces"),
    ("tenants", "<name>", "interfaces"),
})

#: The levels a reader takes some of: each path above READ's paths.
IN_PART = frozenset(path[:n] for path in READ for n in range(1, len(path)))
#: The levels of IN_PART whose line with nothing under it is still a row:
#: ``protocols``, read for ``vrrp version-3`` alone, of which ``display
#: max-depth`` prints a block it does not show as ``protocols { ... }``.
SAID_WHEN_BARE = frozenset({("protocols",), ("protocols", "vrrp")})

#: The top-level statements of the table in Juniper's "CLI Configuration
#: Mode Overview", and ``apply-groups``.
TABLE_TOPS = frozenset({
    "access", "accounting-options", "apply-groups", "chassis", "class-of-service", "firewall",
    "forwarding-options", "groups", "interfaces", "policy-options", "protocols",
    "routing-instances", "routing-options", "security", "snmp", "system",
})
#: The first words the committed Junos inputs begin a statement with
#: beside those (``test_the_top_levels_are_the_table_and_the_committed_inputs``).
SEEN_TOPS = frozenset({
    "multi-chassis", "poe", "switch-options", "version", "virtual-chassis", "vlans",
})
#: The two levels that hold routers of their own, which neither has.
SYSTEMS = frozenset({"logical-systems", "tenants"})
#: What Juniper's MX examples write at ``[edit]`` and neither has: named
#: by its level, and by the interfaces each domain connects.
BRIDGING = frozenset({"bridge-domains"})
TOPS = TABLE_TOPS | SEEN_TOPS | SYSTEMS | BRIDGING

#: A word a row may show, as this test reads one.
_KEYWORD = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")
#: What the detector's ``set security`` pattern takes after its second
#: word's beginning (the pattern has no word boundary there).
_SECURITY = (
    "application-tracking", "forwarding-options", "address-book", "policies", "screen",
    "zones", "ipsec", "flow", "nat", "ike", "alg", "utm",
)

#: A row of this kind, and the row that counts those past the ones shown.
_A_LEVEL_ROW = re.compile(r"\Aset \S")
_A_MORE_ROW = re.compile(r"\A\([1-9][0-9]* more hierarchy levels not read; not listed\)\Z")
#: The row that counts the lines in no level, in its two forms.
ONE_UNKNOWN = "a line in no hierarchy level this parser knows (line {first})"
MANY_UNKNOWN = "{count} lines in no hierarchy level this parser knows (the first is line {first})"
_FIRST_RE = re.compile(r"line [1-9][0-9]*\)\Z")

JUNOS_CAPTURES = [path for codec, _, path in CAPTURES if codec == "juniper_junos"]

CONFIG = "\n".join((
    "set version 21.4R3.15",  # 1
    "set groups fakeApplied protocols ospf area 0.0.0.0 interface ge-0/0/1.0",
    "set groups fakeApplied system domain-name example.test",
    "set groups fakeApplied firewall filter GROUP-FILTER term t then accept",
    "set groups fakeUnapplied protocols isis interface all",  # 5
    "set apply-groups fakeApplied",
    "set system host-name fakeEdge",
    "set system services ssh root-login deny",
    'set system root-authentication encrypted-password "$6$fake$hash"',
    "set system syslog file messages any notice",  # 10
    "set system login class fakeClass permissions all",
    "set system login user ops class super-user",
    "set chassis aggregated-devices ethernet device-count 2",
    "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24",
    'set interfaces ge-0/0/2 description "two words"',  # 15
    "set protocols bgp group fakePeers neighbor 192.0.2.9",
    "set protocols lldp interface all",
    "set protocols rstp interface all",
    "deactivate protocols rstp",
    "set routing-options autonomous-system 65000",  # 20
    "set routing-options static route 0.0.0.0/0 next-hop 192.0.2.254",
    "set snmp community fakeCommunity authorization read-only",
    "set snmp view fakeView oid 1",
    "set snmp v3 usm remote-engine 800005 user fakeRemote authentication-sha authentication-key fakeKey",
    "set firewall filter PROTECT-RE term t then accept",  # 25
    "set security zones security-zone trust interfaces ge-0/0/1.0",
    "set policy-options prefix-list LOCAL-NETS 192.0.2.0/24",
    "set forwarding-options storm-control-profiles fakeStorm all",
    "set poe interface all",
    "set lorem ipsum fakeIpsum",  # 30
    "fakeStray words here",
    "",
))

#: CONFIG's rows, typed by hand.  First the parser's: what the source
#: holds and does not run, in the order of the text -- the group that
#: is not applied (one row, and none for what is in it), then the
#: deactivated ``rstp``; then a row for each path no reader takes, in
#: the order of the first line it is on -- the applied group's ``ospf``
#: and filter first, its filter under the detector's own row, and
#: nothing for any line a reader takes; then the two lines in no level,
#: ``lorem`` (no top-level word) and the stray line (no statement).
#: Last the detector's, from the text, in the order of its patterns.
CONFIG_ROWS = [
    "unapplied: groups fakeUnapplied (a configuration group no apply-groups "
    "statement names, which the source applies nowhere; not translated)",
    "inactive: protocols rstp (deactivated in the source; not translated)",
    "set protocols ospf",
    "set firewall filter GROUP-FILTER",
    "set system services ssh",
    "set system root-authentication",
    "set system syslog file",
    "set system login class",
    "set chassis aggregated-devices",
    "set protocols bgp",
    "set protocols lldp",
    "set routing-options autonomous-system",
    "set snmp view",
    "set snmp v3 usm remote-engine",
    "set forwarding-options storm-control-profiles",
    "set poe interface",
    MANY_UNKNOWN.format(count=2, first=30),
    "set firewall filter PROTECT-RE",
    "set security zones",
    "set policy-options prefix-list LOCAL-NETS",
    "filter in use: security-zone trust, on interface ge-0/0/1.0; the job is partial for this",
]

#: CONFIG as ``show configuration`` prints it, typed by hand.
BLOCK_CONFIG = """\
version 21.4R3.15;
groups {
    fakeApplied {
        protocols {
            ospf {
                area 0.0.0.0 {
                    interface ge-0/0/1.0;
                }
            }
        }
        system {
            domain-name example.test;
        }
        firewall {
            filter GROUP-FILTER {
                term t {
                    then accept;
                }
            }
        }
    }
    fakeUnapplied {
        protocols {
            isis {
                interface all;
            }
        }
    }
}
apply-groups fakeApplied;
system {
    host-name fakeEdge;
    services {
        ssh {
            root-login deny;
        }
    }
    root-authentication {
        encrypted-password "$6$fake$hash";
    }
    syslog {
        file messages {
            any notice;
        }
    }
    login {
        class fakeClass {
            permissions all;
        }
        user ops {
            class super-user;
        }
    }
}
chassis {
    aggregated-devices {
        ethernet {
            device-count 2;
        }
    }
}
interfaces {
    ge-0/0/1 {
        unit 0 {
            family inet {
                address 192.0.2.1/24;
            }
        }
    }
    ge-0/0/2 {
        description "two words";
    }
}
protocols {
    bgp {
        group fakePeers {
            neighbor 192.0.2.9;
        }
    }
    lldp {
        interface all;
    }
    inactive: rstp {
        interface all;
    }
}
routing-options {
    autonomous-system 65000;
    static {
        route 0.0.0.0/0 next-hop 192.0.2.254;
    }
}
snmp {
    community fakeCommunity {
        authorization read-only;
    }
    view fakeView {
        oid 1;
    }
    v3 {
        usm {
            remote-engine 800005 {
                user fakeRemote {
                    authentication-sha {
                        authentication-key fakeKey;
                    }
                }
            }
        }
    }
}
firewall {
    filter PROTECT-RE {
        term t {
            then accept;
        }
    }
}
security {
    zones {
        security-zone trust {
            interfaces {
                ge-0/0/1.0;
            }
        }
    }
}
policy-options {
    prefix-list LOCAL-NETS {
        192.0.2.0/24;
    }
}
forwarding-options {
    storm-control-profiles fakeStorm {
        all;
    }
}
poe {
    interface all;
}
lorem {
    ipsum fakeIpsum;
}
fakeStray words here;
"""
#: The line of BLOCK_CONFIG that the statement under ``lorem`` begins on:
#: a statement is numbered by the line its own words begin on, not by
#: the line of a block it is in.
BLOCK_FIRST_UNKNOWN = 142

#: For each path of READ, a statement under it that moves the tree,
#: typed here, said over BASE.
BASE = (
    "set system host-name fakeBase",
    "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.2/24",
    "set routing-options static route 198.51.100.0/24 next-hop 192.0.2.1",
    "set system syslog host 192.0.2.5 any any",
    "set snmp v3 usm local-engine user fakeUser authentication-sha authentication-password fakePassphrase1",
    "set access address-assignment pool fakePool family inet network 192.0.2.0/24",
    "set access address-assignment pool fakePool family inet range R low 192.0.2.10",
    "set access address-assignment pool fakePool family inet range R high 192.0.2.20",
    "set groups fakeGroup system domain-name example.test",
    "set apply-groups fakeGroup",
)
A_LINE_EACH_READER_TAKES: dict[tuple[str, ...], tuple[str, str]] = {
    ("version",): ("set version 21.4R3.15", "source_version"),
    ("groups",): ("set groups fakeGroup system domain-name example.test", "domain"),
    ("apply-groups",): ("set apply-groups fakeGroup", "apply_groups"),
    ("interfaces",): ("set interfaces ge-0/0/1 description fakeUplink", "interfaces"),
    ("vlans", "<name>", "vlan-id"): ("set vlans fakeVlan vlan-id 10", "vlans"),
    ("vlans", "<name>", "description"): ("set vlans fakeVlan description fakeFloor", "vlans"),
    ("vlans", "<name>", "l3-interface"): ("set vlans fakeVlan l3-interface irb.10", "vlans"),
    ("vlans", "<name>", "vxlan", "vni"): ("set vlans fakeVlan vxlan vni 10010", "vxlan_vnis"),
    ("routing-instances", "<name>", "instance-type"): (
        "set routing-instances fakeVrf instance-type vrf", "routing_instances",
    ),
    ("routing-instances", "<name>", "route-distinguisher"): (
        "set routing-instances fakeVrf route-distinguisher 192.0.2.2:7", "routing_instances",
    ),
    ("routing-instances", "<name>", "description"): (
        "set routing-instances fakeVrf description fakeTenant", "routing_instances",
    ),
    ("routing-instances", "<name>", "vrf-target"): (
        "set routing-instances fakeVrf vrf-target target:64500:7", "routing_instances",
    ),
    ("routing-instances", "<name>", "interface"): (
        "set routing-instances fakeVrf interface ge-0/0/0.0", "interfaces",
    ),
    ("routing-instances", "<name>", "routing-options", "static", "route"): (
        "set routing-instances fakeVrf routing-options static route 203.0.113.0/24 next-hop 192.0.2.1",
        "static_routes",
    ),
    ("routing-instances", "<name>", "routing-options", "static", "defaults"): (
        "set routing-instances fakeVrf routing-options static defaults preference 7", "static_routes",
    ),
    ("routing-instances", "<name>", "routing-options", "rib"): (
        "set routing-instances fakeVrf routing-options rib fakeVrf.inet6.0 "
        "static route ::/0 next-hop 2001:db8::1",
        "static_routes",
    ),
    ("routing-instances", "<name>", "protocols", "evpn", "ip-prefix-routes", "vni"): (
        "set routing-instances fakeVrf protocols evpn ip-prefix-routes vni 50007", "routing_instances",
    ),
    ("system", "host-name"): ("set system host-name fakeBase", "hostname"),
    ("system", "time-zone"): ("set system time-zone Europe/Berlin", "timezone"),
    ("system", "domain-name"): ("set system domain-name example.org", "domain"),
    ("system", "name-server"): ("set system name-server 192.0.2.53", "dns_servers"),
    ("system", "management-instance"): ("set system management-instance", "interfaces"),
    ("system", "services", "dhcp-local-server"): (
        "set system services dhcp-local-server group fakeDhcp interface ge-0/0/0.0", "dhcp_servers",
    ),
    ("system", "services", "dhcp"): (
        "set system services dhcp pool 203.0.113.0/24 address-range low 203.0.113.10 high 203.0.113.20",
        "dhcp_servers",
    ),
    ("system", "ntp", "server"): ("set system ntp server 192.0.2.123", "ntp_servers"),
    ("system", "syslog", "host"): ("set system syslog host 192.0.2.5 any any", "syslog_servers"),
    ("system", "syslog", "routing-instance"): (
        "set system syslog routing-instance mgmt_junos", "syslog_servers",
    ),
    ("system", "login", "user"): ("set system login user ops class super-user", "local_users"),
    ("access", "address-assignment", "pool"): (
        "set access address-assignment pool fakePool family inet network 192.0.2.0/24", "dhcp_servers",
    ),
    ("routing-options", "static", "route"): (
        "set routing-options static route 198.51.100.0/24 next-hop 192.0.2.1", "static_routes",
    ),
    ("routing-options", "static", "defaults"): (
        "set routing-options static defaults preference 7", "static_routes",
    ),
    ("routing-options", "rib"): (
        "set routing-options rib inet6.0 static route ::/0 next-hop 2001:db8::1", "static_routes",
    ),
    ("snmp", "community"): ("set snmp community fakeCommunity authorization read-only", "snmp"),
    ("snmp", "location"): ("set snmp location fakeLab", "snmp"),
    ("snmp", "contact"): ("set snmp contact fakeOps", "snmp"),
    ("snmp", "trap-group"): ("set snmp trap-group fakeTraps targets 192.0.2.9", "snmp"),
    ("snmp", "v3", "usm", "local-engine"): (
        "set snmp v3 usm local-engine user fakeUser authentication-sha "
        "authentication-password fakePassphrase1",
        "snmp",
    ),
    ("snmp", "v3", "vacm", "security-to-group"): (
        "set snmp v3 vacm security-to-group security-model usm security-name fakeUser group fakeGroupName",
        "snmp",
    ),
    ("switch-options", "vtep-source-interface"): (
        "set switch-options vtep-source-interface lo0.0", "vxlan_vnis",
    ),
    ("switch-options", "vxlan-port"): ("set switch-options vxlan-port 4790", "vxlan_vnis"),
    ("protocols", "vrrp", "version-3"): ("set protocols vrrp version-3", "interfaces"),
    # Not translated: read for the row that names the system.
    ("logical-systems", "<name>", "interfaces"): (
        "set logical-systems fakeSystem interfaces ge-0/0/1 unit 0", "dropped_tier3_sections",
    ),
    ("tenants", "<name>", "interfaces"): (
        "set tenants fakeTenant interfaces ge-0/0/1 unit 0", "dropped_tier3_sections",
    ),
}
#: What a statement of a level needs beside it to be read onto: a VNI
#: for the VXLAN switch options, a VLAN with its routed unit's address
#: for what a VLAN states, an instance with a route for what an
#: instance states, a management port's address for the statement that
#: puts it in its instance, a VRRP group for the version of every group.  Said
#: with BASE for that level.
_BESIDE: dict[str, tuple[str, ...]] = {
    "system": ("set interfaces fxp0 unit 0 family inet address 198.51.100.200/25",),
    "protocols": (
        "set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.2/24 "
        "vrrp-group 1 virtual-address 192.0.2.1",
    ),
    "switch-options": (
        "set vlans fakeVxlan vlan-id 100",
        "set vlans fakeVxlan vxlan vni 10100",
    ),
    "vlans": (
        "set vlans fakeVlan vlan-id 10",
        "set interfaces irb unit 10 family inet address 198.51.100.129/25",
    ),
    "routing-instances": (
        "set routing-instances fakeVrf instance-type vrf",
        "set routing-instances fakeVrf routing-options static route 203.0.113.0/24 next-hop 192.0.2.1",
    ),
}

#: How many distinct rows of this kind the committed Junos inputs give
#: together.  It moves when a path is read, or an input is added.
COMMITTED_LEVEL_ROWS = 101


def _under_a_name(words: list[str]) -> list[str]:
    """*words* with the name of the VLAN or the routing instance they
    are under, a word an operator chose, as ``<name>``; as they are
    where the word there is ``apply-groups``, which names neither."""
    if words[0] in ("vlans", "routing-instances", *SYSTEMS) and len(words) > 1 and words[1] != "apply-groups":
        return [words[0], "<name>", *words[2:]]
    return words


def _words(line: str) -> list[str]:
    """The words of a ``set`` line after ``set``, a quoted string one word
    without its quotes."""
    return [
        word[1:-1] if len(word) > 1 and word[0] == word[-1] == '"' else word
        for word in re.findall(r'"[^"]*"|\S+', line)
    ]


def _the_detectors(words: list[str]) -> str:
    """The detector's row for a statement of *words*, typed from its
    patterns, or ``""`` where none of them takes it."""
    if words[:2] == ["firewall", "filter"] and len(words) > 2:
        return "set firewall filter " + words[2]
    if words[:2] == ["firewall", "family"] and len(words) > 4 and words[3] == "filter":
        return f"set firewall family {words[2]} filter {words[4]}"
    if words[:1] == ["security"] and len(words) > 1:
        for word in _SECURITY:
            if words[1].startswith(word):
                return "set security " + word
    if words[:1] == ["policy-options"] and len(words) > 2 and words[1] in (
        "policy-statement", "prefix-list", "community",
    ):
        return f"set policy-options {words[1]} {words[2]}"
    if words[:1] == ["class-of-service"]:
        return "set class-of-service"
    return ""


def _is_a_filter_in_use(words: list[str]) -> bool:
    """Whether *words* put a filter in use, in a VLAN or on a unit: such a
    statement has a row of another kind, which says the filter and where
    (``test_a_filter_in_use_is_named.py``)."""
    if len(words) > 3 and words[0] == "interfaces":
        rest = words[3 if words[1] == "interface-range" else 2:]
        rest = rest[2:] if rest[:1] == ["unit"] else rest
        rest = rest[2:] if rest[:1] == ["family"] else rest
        return len(rest) > 2 and rest[0] in ("filter", "simple-filter") and rest[1] in (
            "input", "output", "input-list", "output-list",
        )
    if words[:1] == ["forwarding-options"]:
        return len(words) == 6 and words[1] == "family" and words[3] in ("filter", "flood")
    return (
        len(words) == 6 and words[0] == "vlans" and words[2:4] == ["forwarding-options", "filter"]
        and words[4] in ("input", "output")
    )


def _path(words: list[str]) -> tuple[str, ...] | None:
    """What a row names of a statement of *words*: None where a path of
    READ is a beginning of it (or it ends in a level read in part that
    is not one of SAID_WHEN_BARE); an
    empty path where its first word is no top-level word; or the path
    down to the first word that is not a level read in part, with the
    next word for a top-level word no reader reads -- a word that is no
    keyword's shape left off."""
    if words[0] not in TOPS:
        return ()
    words = _under_a_name(words)
    for depth in range(1, len(words) + 1):
        if tuple(words[:depth]) in READ:
            return None
        if tuple(words[:depth]) not in IN_PART:
            break
    else:
        return tuple(words) if tuple(words) in SAID_WHEN_BARE else None
    if depth == 1:
        depth = 2 if len(words) > 1 else 1
    while depth > 1 and not _KEYWORD.match(words[depth - 1]):
        depth -= 1
    return tuple(words[:depth])


def _elided_label(words: list[str]) -> str:
    """The row of a block ``display max-depth`` does not show, at the
    path *words*: the path down to the deepest level of READ or IN_PART,
    a VLAN's or a routing instance's name as ``<name>``, and no word
    below."""
    words = _under_a_name(words)
    depth = 1
    while depth < len(words) and (tuple(words[: depth + 1]) in READ or tuple(words[: depth + 1]) in IN_PART):
        depth += 1
    return "set " + " ".join(words[:depth])


_A_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[{};]|[^\s{};"]+')


def _elided_paths(text: str) -> frozenset[tuple[str, ...]]:
    """The path of each block ``display max-depth`` does not show
    (``name { ... }``) in the hierarchical *text*, read by hand: the
    words of each block it is in, then its own.  A ``#`` comment line,
    a ``/* */`` comment and a marker that ends in a colon
    (``inactive:``) are no words of a path."""
    if "..." not in text or not jp._looks_like_blockform(text):
        return frozenset()
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.DOTALL)
    text = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    found: set[tuple[str, ...]] = set()
    open_blocks: list[list[str]] = []
    words: list[str] = []
    for token in _A_TOKEN.findall(text):
        if token == "{":
            open_blocks.append(words)
            words = []
        elif token == "}":
            if words == ["..."]:
                found.add(tuple(word for block in open_blocks for word in block))
            words = []
            if open_blocks:
                open_blocks.pop()
        elif token == ";":
            words = []
        elif not words and token.endswith(":"):
            continue
        else:
            words.append(token[1:-1] if len(token) > 1 and token[0] == token[-1] == '"' else token)
    return frozenset(found)


def _by_hand(
    set_text: str, elided: frozenset[tuple[str, ...]] = frozenset(),
) -> tuple[list[str], list[int], dict[int, int]]:
    """The rows of *set_text* that the parser gives for what no reader
    takes, in the order of the first line each is on, those under a path
    that is read after the others; the numbers of the lines in no level;
    and the number of every line either names, with how many of the
    words after ``set`` are read.
    *elided* holds the paths of the blocks ``display max-depth`` does
    not show (:func:`_elided_paths`): the line each is written as is
    read, and what is in the block is said by a row."""
    lines = set_text.splitlines()
    inactive: set[tuple[str, ...]] = set()
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("deactivate "):
            inactive.add(tuple(_words(stripped[len("deactivate "):])))
        elif stripped.startswith("activate "):
            inactive.discard(tuple(_words(stripped[len("activate "):])))

    def under_inactive(words: list[str]) -> bool:
        return any(tuple(words[:n]) in inactive for n in range(1, len(words) + 1))

    rows: dict[str, int] = {}
    nowhere: list[int] = []
    named: dict[int, int] = {}
    below: set[str] = set()
    applied: list[str] = []
    in_groups: list[tuple[str, int, list[str]]] = []

    def note(
        words: list[str], number: int, at_the_top: str | None, as_written: tuple[str, ...] = (),
    ) -> None:
        path = _path(words)
        if path is None:
            if (as_written or tuple(words)) in elided:
                label = _elided_label(words)
                rows[label] = min(rows.get(label, number), number)
                return
            under = None if _is_a_filter_in_use(words) else path_below(words)
            if under is not None:
                label = "set " + " ".join(under[0])
                below.add(label)
                rows[label] = min(rows.get(label, number), number)
                named[number] = under[1] + (len(as_written) - len(words) if as_written else 0)
            return
        named[number] = 0
        if _is_a_filter_in_use(words):
            return
        if not path:
            nowhere.append(number)
            return
        if at_the_top is not None and at_the_top.startswith("set ") and _the_detectors(words):
            return
        label = _the_detectors(words) or "set " + " ".join(path)
        rows[label] = min(rows.get(label, number), number)

    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith(
            ("set ", "delete ", "protect ", "unprotect ", "#", "deactivate ", "activate "),
        ):
            nowhere.append(number)
            named[number] = 0
            continue
        if not stripped.startswith("set "):
            continue
        words = _words(stripped[len("set "):])
        if not words or under_inactive(words):
            continue
        if words[0] == "groups" and len(words) > 2:
            if not under_inactive(words[2:]):
                in_groups.append((words[1], number, words))
            continue
        if words[0] == "apply-groups" and len(words) > 1:
            applied += [word for word in words[1:] if word not in ("[", "]")]
            continue
        note(words, number, line)
    for group, number, words in in_groups:
        if group in applied:
            note(words[2:], number, None, tuple(words))
    return sorted(rows, key=lambda label: (label in below, rows[label])), sorted(nowhere), named


def _counted_row(numbers: list[int], first: int | None = None) -> list[str]:
    if not numbers:
        return []
    first = numbers[0] if first is None else first
    if len(numbers) == 1:
        return [ONE_UNKNOWN.format(first=first)]
    return [MANY_UNKNOWN.format(count=len(numbers), first=first)]


def _set_form(text: str) -> str:
    return jp._blockform_to_setform(text) if jp._looks_like_blockform(text) else text


def _check_every_unread_statement_is_said(text: str, first: int | None = None) -> list[str]:
    """Each path nothing reads is said by a row of its kind, in the order
    of its first line, each row says one, and the lines in no level are
    counted -- the first named by *first* where it is given (a
    hierarchical text's numbering).  Past ``LEFT_OUT_ROWS_SHOWN`` rows
    the rest are counted in one row.  Returns the rows of this kind."""
    tree, _as_read = jp.read_intent(text)
    expected, nowhere, _named = _by_hand(_set_form(text), _elided_paths(text))
    if len(expected) > LEFT_OUT_ROWS_SHOWN:
        unlisted = len(expected) - LEFT_OUT_ROWS_SHOWN
        expected[LEFT_OUT_ROWS_SHOWN:] = [f"({unlisted} more hierarchy levels not read; not listed)"]
    rows = [row for row in tree.dropped_tier3_sections if _A_LEVEL_ROW.match(row) or _A_MORE_ROW.match(row)]
    assert rows == expected
    counted = [row for row in tree.dropped_tier3_sections if is_no_command_row(row)]
    assert counted == _counted_row(nowhere, first)
    return [row for row in rows if _A_LEVEL_ROW.match(row)]


def _without_what_rows_name(text: str, also: tuple[int, ...] = ()) -> None:
    """The set form of *text* with every line a row of this kind names
    taken out -- and the lines *also* -- parses to the tree *text*
    parses to, its rows apart.  Of a line that is read down to a word,
    that word and what is after it are taken out.  ``group_content`` is apart too: it is
    the body of each applied group as it was written, which a job onto
    Junos writes back (see ``test_onto_junos_a_groups_body_is_written_as_it_was``);
    and ``apply_groups``, which names those bodies.
    And so is what an SNMPv3 user's group grants it (``group_access``):
    a ``vacm access`` entry and the ``snmp view`` it names are rows,
    since the tree holds neither the view's name nor an entry of a
    level no user meets, and the grant of the entry a user meets is
    read from the same lines.  Taken out, they leave the group granting
    nothing the tree can say.  And so are the names of the login
    classes the config defines (``roles_defined``): a class's
    definition is a row, and its NAME is read from the same lines, so
    that an account in it is written onto Junos under a comment line."""
    set_text = _set_form(text)
    _rows, _nowhere, named = _by_hand(set_text)
    left = "\n".join(
        "set " + " ".join(re.findall(r'"[^"]*"|\S+', line)[1 : named[number] + 1]) if named.get(number) else line
        for number, line in enumerate(set_text.splitlines(), start=1)
        if named.get(number, 1) and number not in also
    )

    def tree_of(source: str) -> dict[str, Any]:
        tree = get_codec("juniper_junos").parse(source + "\n").model_dump()
        tree.pop("dropped_tier3_sections")
        tree.pop("group_content")
        tree.pop("apply_groups")
        tree.pop("roles_defined")
        for user in (tree["snmp"] or {}).get("v3_users", []):
            user.pop("group_access")
        return tree

    assert tree_of(left) == tree_of(set_text)


# ---------------------------------------------------------------------------
# What the rows are
# ---------------------------------------------------------------------------


def test_each_statement_nothing_reads_is_a_row() -> None:
    """CONFIG's rows are the parser's -- the deactivated path, the paths
    nothing reads, the lines in no level -- and then the detector's; and
    what its levels that are read state is in the tree."""
    tree = get_codec("juniper_junos").parse(CONFIG)
    assert tree.dropped_tier3_sections == CONFIG_ROWS
    _check_every_unread_statement_is_said(CONFIG)
    assert tree.hostname == "fakeEdge"
    assert tree.domain == "example.test"
    by_name = {iface.name: iface for iface in tree.interfaces}
    assert [(a.ip, a.prefix_length) for a in by_name["ge-0/0/1"].ipv4_addresses] == [("192.0.2.1", 24)]
    assert [route.destination for route in tree.static_routes] == ["0.0.0.0/0"]


def test_a_row_shows_no_value() -> None:
    """A row of the parser's is a path: a name, a key or a value under it
    is not in it, nor any word of a line in no level.  (The detector's
    rows name a filter and a list, as they did before; and the row of a
    group that is applied nowhere names the group, as the row of a
    deactivated group does.)"""
    rows = jp.read_intent(CONFIG)[0].dropped_tier3_sections
    shown = [
        row for row in rows
        if not row.startswith(("set firewall filter", "unapplied: groups fakeUnapplied "))
    ]
    assert not [
        row for row in shown
        if "fake" in row.lower() or "lorem" in row or "800005" in row or "192.0.2" in row
    ], rows


def test_the_hierarchical_form_gives_the_same_rows() -> None:
    """BLOCK_CONFIG gives CONFIG's rows, the lines in no level counted by
    the lines of the text that was given: the statement under ``lorem``
    begins on line 142."""
    assert BLOCK_CONFIG.splitlines()[BLOCK_FIRST_UNKNOWN - 2 : BLOCK_FIRST_UNKNOWN] == [
        "lorem {", "    ipsum fakeIpsum;",
    ]
    tree = get_codec("juniper_junos").parse(BLOCK_CONFIG)
    assert tree.dropped_tier3_sections == [
        MANY_UNKNOWN.format(count=2, first=BLOCK_FIRST_UNKNOWN) if is_no_command_row(row) else row
        for row in CONFIG_ROWS
    ]
    _check_every_unread_statement_is_said(BLOCK_CONFIG, first=BLOCK_FIRST_UNKNOWN)


def test_a_line_is_numbered_as_the_text_numbers_it() -> None:
    """A statement over two lines is one statement, and a block with
    nothing in it is one: the line in no level after them is named by
    the text's own number for it.  (An empty ``services`` is a level a
    reader takes some of, with nothing under it: no row.)"""
    text = "\n".join((
        "system {",  # 1
        "    host-name",
        "        fakeEdge;",
        "    services { }",
        "}",  # 5
        "unknown-word;",
        "",
    ))
    tree = get_codec("juniper_junos").parse(text)
    assert tree.hostname == "fakeEdge"
    assert tree.dropped_tier3_sections == [ONE_UNKNOWN.format(first=6)]


@pytest.mark.parametrize(
    ("text", "rows"),
    [
        ("set protocols\n", ["set protocols"]),
        ("set protocols vrrp\n", ["set protocols vrrp"]),
        ("set protocols vrrp version-3\n", []),
    ],
)
def test_a_bare_protocols_line_keeps_its_row(text: str, rows: list[str]) -> None:
    """``protocols`` is read for one statement, ``vrrp version-3``: a
    bare ``set protocols`` or ``set protocols vrrp`` -- a block
    ``display max-depth`` does not show -- is still the row it was
    before that statement was read, and the statement is no row."""
    assert jp.read_intent(text)[0].dropped_tier3_sections == rows
    _check_every_unread_statement_is_said(text)


#: A config as ``show configuration | display max-depth`` prints it,
#: typed by hand: a block it does not show at each kind of level -- one
#: a reader takes whole (``interfaces``, twice), one under a level read
#: whole whose next word is a secret (``snmp community``), one read in
#: part (``system login user``), a routing instance's name, and
#: ``protocols``, which is said when bare.
MAX_DEPTH = "\n".join((
    "system {",
    "    host-name r1;",
    "    login {",
    "        user ops { ... }",
    "    }",
    "}",
    "interfaces {",
    "    ge-0/0/0 {",
    "        unit 0 {",
    "            family inet { ... }",
    "        }",
    "    }",
    "    ge-0/0/1 {",
    "        unit 0 { ... }",
    "    }",
    "}",
    "snmp {",
    "    community fakeCommunity { ... }",
    "}",
    "routing-instances {",
    "    blue { ... }",
    "}",
    "protocols { ... }",
    "",
))


def test_a_block_max_depth_does_not_show_is_a_row() -> None:
    """Up to 0.8.2 only ``protocols { ... }`` was said: every other
    block ``display max-depth`` does not show was read as an empty
    block, and what it held was in no output and no row."""
    rows = jp.read_intent(MAX_DEPTH)[0].dropped_tier3_sections
    assert rows == [
        "set system login user",
        "set interfaces",
        "set snmp community",
        "set routing-instances <name>",
        "set protocols",
    ]
    assert not {"ops", "fakeCommunity", "blue", "ge-0/0/0", "ge-0/0/1"} & {
        word for row in rows for word in row.split()
    }
    _check_every_unread_statement_is_said(MAX_DEPTH)


def test_the_blocks_not_shown_are_read_by_hand() -> None:
    """The check's own reader of the text finds each block, so that a
    check that found none would not pass for agreement."""
    assert _elided_paths(MAX_DEPTH) == {
        ("system", "login", "user", "ops"),
        ("interfaces", "ge-0/0/0", "unit", "0", "family", "inet"),
        ("interfaces", "ge-0/0/1", "unit", "0"),
        ("snmp", "community", "fakeCommunity"),
        ("routing-instances", "blue"),
        ("protocols",),
    }


def test_two_blocks_not_shown_at_one_label_are_one_row() -> None:
    """Two interfaces whose units are not shown are one row, ``set
    interfaces``, as two statements of one label are: a row says what
    kind of thing is left out, and the interface it is under is a name
    an operator chose."""
    rows = jp.read_intent(MAX_DEPTH)[0].dropped_tier3_sections
    assert rows.count("set interfaces") == 1
    one = "interfaces {\n    ge-0/0/1 {\n        unit 0 { ... }\n    }\n}\nsystem {\n    host-name r1;\n}\n"
    assert jp.read_intent(one)[0].dropped_tier3_sections == ["set interfaces"]


def test_a_bare_line_of_a_set_form_is_an_empty_block() -> None:
    """The set form has no line for a block that is not shown: ``set
    <path>`` with nothing after it is an empty block, and says nothing
    where the level is read."""
    text = "\n".join((
        "set system host-name r1",
        "set system login user ops",
        "set interfaces ge-0/0/0 unit 0",
        "set snmp community fakeCommunity",
        "",
    ))
    assert jp.read_intent(text)[0].dropped_tier3_sections == []
    _check_every_unread_statement_is_said(text)


def test_a_block_not_shown_in_a_group_is_a_row_where_it_is_applied() -> None:
    """A group's block that is not shown is said where the group is
    applied, as the group's statements are, and not where it is not."""
    group = "groups {\n    g1 {\n        snmp { ... }\n    }\n}\n"
    host = "system {\n    host-name r1;\n}\n"
    applied = group + "apply-groups g1;\n" + host
    assert jp.read_intent(applied)[0].dropped_tier3_sections == ["set snmp"]
    _check_every_unread_statement_is_said(applied)
    assert "set snmp" not in jp.read_intent(group + host)[0].dropped_tier3_sections
    _check_every_unread_statement_is_said(group + host)


def test_a_word_that_is_no_keyword_is_not_shown() -> None:
    """Where the word a row would end with is a name, an address or a
    quoted string, the row stops above it."""
    text = "\n".join((
        'set system "fake quoted" thing',
        "set chassis 10 thing",
        "set system login Fake thing",
        "set poe",
        "",
    ))
    rows = jp.read_intent(text)[0].dropped_tier3_sections
    assert rows == ["set system", "set chassis", "set system login", "set poe"]
    _check_every_unread_statement_is_said(text)


def test_a_group_gives_rows_only_where_it_is_applied() -> None:
    """A group's statement is in force where the group is applied, and is
    a row there as the same statement at the top is, once; a group that
    is not applied gives nothing, and one row that says so -- none for
    what is in it."""
    applied = "\n".join((
        "set groups fakeA protocols ospf area 0",
        "set groups fakeB protocols isis interface all",
        "set protocols ospf export fakeExport",
        "set apply-groups fakeA",
        "",
    ))

    def unapplied(name: str) -> str:
        return (
            f"unapplied: groups {name} (a configuration group no apply-groups "
            "statement names, which the source applies nowhere; not translated)"
        )

    assert jp.read_intent(applied)[0].dropped_tier3_sections == [unapplied("fakeB"), "set protocols ospf"]
    _check_every_unread_statement_is_said(applied)
    neither = applied.replace("set apply-groups fakeA\n", "")
    assert jp.read_intent(neither)[0].dropped_tier3_sections == [
        unapplied("fakeA"), unapplied("fakeB"), "set protocols ospf",
    ]
    only_in_a_group = "set groups fakeB protocols isis interface all\n"
    assert jp.read_intent(only_in_a_group)[0].dropped_tier3_sections == [unapplied("fakeB")]


def test_a_deactivated_statement_has_its_own_row_only() -> None:
    """What is deactivated has its ``inactive:`` row, and no row of this
    kind as well."""
    text = "set protocols bgp group G neighbor 192.0.2.9\ndeactivate protocols bgp\n"
    assert jp.read_intent(text)[0].dropped_tier3_sections == [
        "inactive: protocols bgp (deactivated in the source; not translated)",
    ]


def test_a_delete_line_is_not_reached() -> None:
    """Pinned: a ``delete`` line is a statement the parser does not read
    at all, and has no row.  The change that reads one moves this."""
    assert jp.read_intent("delete system services telnet\nset system host-name r1\n")[
        0
    ].dropped_tier3_sections == []


def test_the_rows_are_bounded() -> None:
    """Past ``LEFT_OUT_ROWS_SHOWN`` paths one row counts the rest, and any
    number of lines in no level is one row."""
    def letters(n: int) -> str:
        return "".join(chr(ord("a") + int(d)) for d in str(n))

    kinds = LEFT_OUT_ROWS_SHOWN + 100
    text = "".join(f"set protocols kind{letters(n)} x\n" for n in range(kinds))
    text += "fakeStray x\n" * 1000
    rows = get_codec("juniper_junos").parse(text).dropped_tier3_sections
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 2
    assert rows[LEFT_OUT_ROWS_SHOWN] == "(100 more hierarchy levels not read; not listed)"
    assert rows[-1] == MANY_UNKNOWN.format(count=1000, first=kinds + 1)
    _check_every_unread_statement_is_said(text)


# ---------------------------------------------------------------------------
# Under a name: a VLAN, a routing instance
# ---------------------------------------------------------------------------

#: Two VLANs and two instances, each stating what is read and what is
#: not, and the rows of the second kind typed by hand: one for both
#: names, in the order of the first line each is on.
NAMED = "\n".join((
    "set vlans fakeRed vlan-id 10",
    "set vlans fakeRed description fakeFloor",
    "set vlans fakeRed interface ge-0/0/1.0",
    "set vlans fakeBlue vlan-id 20",
    "set vlans fakeBlue interface ge-0/0/2.0",
    "set vlans fakeBlue vxlan vni 10020",
    "set vlans fakeBlue vxlan ingress-node-replication",
    "set vlans fakeBlue forwarding-options filter input fakeFilter",
    "set routing-instances fakeOne instance-type vrf",
    "set routing-instances fakeOne protocols bgp group fakePeers neighbor 192.0.2.9",
    "set routing-instances fakeOne vrf-table-label",
    "set routing-instances fakeOne vrf-import fakePolicy",
    "set routing-instances fakeTwo instance-type virtual-switch",
    "set routing-instances fakeTwo protocols bgp group fakePeers neighbor 192.0.2.10",
    "set routing-instances fakeTwo protocols evpn extended-vni-list all",
    "set routing-instances fakeTwo protocols evpn ip-prefix-routes vni 50007",
    "set routing-instances fakeTwo protocols evpn ip-prefix-routes advertise direct-nexthop",
    "set routing-instances fakeTwo vlans fakeInner vlan-id 30",
    "set routing-instances fakeTwo routing-options auto-export",
    "set routing-instances fakeTwo routing-options static route 203.0.113.0/24 next-hop 192.0.2.1",
    "",
))
NAMED_ROWS = [
    "set vlans <name> interface",
    "set vlans <name> vxlan ingress-node-replication",
    "set routing-instances <name> protocols bgp",
    "set routing-instances <name> vrf-table-label",
    "set routing-instances <name> vrf-import",
    "set routing-instances <name> protocols evpn extended-vni-list",
    "set routing-instances <name> protocols evpn ip-prefix-routes advertise",
    "set routing-instances <name> vlans",
    "set routing-instances <name> routing-options auto-export",
]


def test_a_statement_under_a_name_is_a_row_with_no_name() -> None:
    """NAMED's rows are the ones typed here: none has a VLAN's or an
    instance's name in it, and two instances that state one kind of
    thing give one row."""
    tree = jp.read_intent(NAMED)[0]
    assert tree.dropped_tier3_sections == NAMED_ROWS
    assert not [row for row in tree.dropped_tier3_sections if "fake" in row]
    _check_every_unread_statement_is_said(NAMED)
    _without_what_rows_name(NAMED)
    assert [(vlan.id, vlan.name) for vlan in tree.vlans] == [(10, "fakeRed"), (20, "fakeBlue")]
    assert [instance.name for instance in tree.routing_instances] == ["fakeOne", "fakeTwo"]


def test_a_level_read_whole_says_nothing_of_a_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check sees the defect: with ``vlans`` and
    ``routing-instances`` counted as read, as they were, NAMED has a row
    only for what is under an instance's ``routing-options``, whose
    statements are judged one by one."""
    monkeypatch.setattr(jp, "_READ", jp._READ | {("vlans",), ("routing-instances",)})
    assert jp.read_intent(NAMED)[0].dropped_tier3_sections == [
        "set routing-instances <name> routing-options auto-export",
    ]
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(NAMED)


#: A VLAN with no number, however it says so; what follows the name in
#: the row.
_NO_NUMBER = (
    ": no number in `vlan-id` -- the tree knows a VLAN by its number, so the VLAN "
    "is not translated, nor its description and its VNI"
)


@pytest.mark.parametrize(
    "statement",
    ["vlan-id none", "vlan-id all", "vxlan vni 10030", "description fakeFloor", "interface ge-0/0/1.0"],
)
def test_a_vlan_with_no_number_is_said_by_its_name(statement: str) -> None:
    tree = jp.read_intent(
        "set vlans fakeRed vlan-id 10\n" f"set vlans fakeNone {statement}\n",
    )[0]
    assert [vlan.name for vlan in tree.vlans] == ["fakeRed"]
    assert tree.vxlan_vnis == []
    assert "vlans fakeNone" + _NO_NUMBER in tree.dropped_tier3_sections


def test_a_vlan_that_has_a_number_is_in_no_such_row() -> None:
    """Wherever the number is stated -- after the VLAN's other lines,
    in a group -- and where the number is that of the routed unit the
    VLAN names.  Two names of one number are one VLAN, and neither is
    without its number."""
    text = "\n".join((
        "set vlans fakeRed description fakeFloor",
        "set vlans fakeRed vlan-id 10",
        "set groups fakeGroup vlans fakeBlue vlan-id 20",
        "set apply-groups fakeGroup",
        "set vlans fakeBlue vxlan vni 10020",
        "set vlans fakeUnit l3-interface irb.30",
        "set interfaces irb unit 30 family inet address 192.0.2.1/24",
        "set vlans fakeSame vlan-id 40",
        "set vlans fakeAgain vlan-id 40",
        "",
    ))
    tree = jp.read_intent(text)[0]
    assert {vlan.id for vlan in tree.vlans} == {10, 20, 30, 40}
    assert tree.dropped_tier3_sections == []


def test_many_vlans_with_no_number_are_one_row() -> None:
    text = "".join(f"set vlans fakeV{n} vlan-id none\n" for n in range(500))
    rows = jp.read_intent(text)[0].dropped_tier3_sections
    assert len(rows) == 1
    assert rows[0].startswith("vlans fakeV0, ") and rows[0].endswith(" more" + _NO_NUMBER)
    assert len(rows[0]) < 400


def test_a_target_junos_derives_is_read_and_written_back() -> None:
    """``vrf-target auto``, which the render writes for a target
    another platform derives, was read as nothing.  With an
    ``import-as`` it is more than the tree holds: a row."""
    text = "set routing-instances fakeVrf instance-type vrf\nset routing-instances fakeVrf vrf-target auto\n"
    codec = get_codec("juniper_junos")
    tree = codec.parse(text)
    instance = tree.routing_instances[0]
    assert (instance.rt_imports, instance.rt_exports) == (["auto"], ["auto"])
    assert tree.dropped_tier3_sections == []
    assert "set routing-instances fakeVrf vrf-target auto" in codec.render(tree).splitlines()
    more = codec.parse(text.replace("auto\n", "auto import-as 64500 vni-list 10010\n"))
    assert more.routing_instances[0].rt_imports == []
    assert more.dropped_tier3_sections == ["set routing-instances <name> vrf-target auto"]


# ---------------------------------------------------------------------------
# What is read and what is not
# ---------------------------------------------------------------------------


def test_no_row_names_a_statement_that_is_read() -> None:
    """Taken out of CONFIG and BLOCK_CONFIG, the lines the rows name leave
    the tree as it was."""
    _without_what_rows_name(CONFIG)
    _without_what_rows_name(BLOCK_CONFIG)


@pytest.mark.parametrize("path", sorted(READ), ids=" ".join)
def test_each_path_that_is_read_moves_the_tree(path: tuple[str, ...]) -> None:
    """A statement under each path of READ moves the field of the tree it
    is read into, and is no row of this kind."""
    line, field = A_LINE_EACH_READER_TAKES[path]
    assert tuple(_under_a_name(_words(line[len("set "):]))[: len(path)]) == path
    base = [*BASE, *_BESIDE.get(path[0], ())]
    with_it = list(dict.fromkeys([*base, line]))
    without = [other for other in with_it if other != line]
    tree = get_codec("juniper_junos").parse("\n".join(with_it) + "\n")
    before = get_codec("juniper_junos").parse("\n".join(without) + "\n")
    assert getattr(tree, field) != getattr(before, field)
    assert not [row for row in tree.dropped_tier3_sections if _A_LEVEL_ROW.match(row)]


def test_each_path_that_is_read_has_a_line() -> None:
    assert set(A_LINE_EACH_READER_TAKES) == READ


def test_the_parsers_tables_are_the_ones_typed_here() -> None:
    assert jp._READ == READ
    assert jp._READ_IN_PART == IN_PART
    assert jp._SAID_WHEN_BARE == SAID_WHEN_BARE
    assert jp._TOP_LEVELS == TOPS


def test_the_top_levels_are_the_table_and_the_committed_inputs() -> None:
    """The first words of the statements of the committed Junos inputs,
    at the top and in a group, are top-level words, and each word of
    SEEN_TOPS is one of them."""
    words: set[str] = set()
    for path in JUNOS_CAPTURES:
        for line in _set_form(path.read_text(encoding="utf-8")).splitlines():
            stripped = line.strip()
            if not stripped.startswith("set "):
                continue
            said = _words(stripped[len("set "):])
            if said[:1] == ["groups"] and len(said) > 2:
                said = said[2:]
            if said:
                words.add(said[0])
    assert words <= TOPS, sorted(words - TOPS)
    assert words >= SEEN_TOPS, sorted(SEEN_TOPS - words)


def test_the_committed_inputs_give_their_rows() -> None:
    """Over the committed Junos inputs each path nothing reads is a row
    and each row a path nothing reads; the lines the rows name leave the
    tree as it was; and the rows of this kind number what is counted
    here."""
    assert JUNOS_CAPTURES
    found: set[str] = set()
    for path in JUNOS_CAPTURES:
        text = path.read_text(encoding="utf-8")
        tree = jp.read_intent(text)[0]
        counted = [row for row in tree.dropped_tier3_sections if is_no_command_row(row)]
        first = int(_FIRST_RE.search(counted[0]).group()[5:-1]) if counted else None
        found.update(_check_every_unread_statement_is_said(text, first=first))
        _without_what_rows_name(text)
    assert len(found) == COMMITTED_LEVEL_ROWS


# ---------------------------------------------------------------------------
# Under a path a reader takes
# ---------------------------------------------------------------------------

#: Every port, unit, user, pool and instance the examples of READ_BELOW
#: are under, so that an example moves the tree by what it says and not
#: by naming a thing the tree did not have.
_HOLDERS = (
    *BASE,
    "set system login user fakeUser class read-only",
    "set snmp trap-group fakeTraps targets 192.0.2.9",
    "set routing-instances fakeVrf instance-type vrf",
    *(
        f"set {at}routing-options static route 198.51.100.0/24 {hop} 192.0.2.9"
        for at in ("", "routing-instances fakeVrf ") for hop in ("next-hop", "qualified-next-hop")
    ),
    "set interfaces interface-range fakeRange member ge-0/0/9",
    "set system services dhcp pool 203.0.113.0/24 address-range low 203.0.113.50 high 203.0.113.60",
    "set interfaces ge-0/0/0 vlan-tagging",
    "set interfaces ge-0/0/0 unit 10 vlan-id 99",
    *(
        f"set interfaces {port} unit {unit} {rest}"
        for port, n in (("ge-0/0/0", 1), ("irb", 2)) for unit in (0, 10)
        for rest in (
            f"family inet address 198.18.{n}{unit}.2/24",
            f"family inet address 198.18.{n}{unit}.3/24 virtual-gateway-address 198.18.{n}{unit}.9",
            f"family inet6 address 2001:db8:{n}{unit}::2/64",
            f"family inet6 address 2001:db8:{n}{unit}::3/64 virtual-gateway-address 2001:db8:{n}{unit}::9",
        )
    ),
)
#: The examples that leave the tree as it is.  How a port is tagged is
#: what its units say, and is written for them
#: (``test_how_a_port_is_tagged_is_written``); and ``uid`` is the one
#: statement that is not read and not said, by decision: it is the
#: number of the account's record on this device, and every device has
#: its own.
_TAGGED = ("vlan-tagging", "stacked-vlan-tagging", "flexible-vlan-tagging")
_LEAVES_THE_TREE = {
    *(f"set interfaces {port} {how}" for port in ("irb", "ge-0/0/0") for how in _TAGGED),
    "set system login user fakeUser uid 2001",
}


def _tree(lines: list[str]) -> dict[str, Any]:
    return get_codec("juniper_junos").parse("\n".join(lines) + "\n").model_dump()


@pytest.mark.parametrize("path", READ_BELOW)
def test_each_statement_below_a_path_moves_the_tree(path: str) -> None:
    """Each example of what a reader takes moves the tree, or the rows
    of another kind it is in, and is no row of this kind."""
    stayed = set()
    for what in READ_BELOW[path]:
        line = example_of(path, what)
        others = [other for other in _HOLDERS if other != line]
        tree, before = _tree([*others, line]), _tree(others)
        if tree == before:
            stayed.add(line)
        assert not [
            row for row in tree["dropped_tier3_sections"]
            if _A_LEVEL_ROW.match(row) and row not in before["dropped_tier3_sections"]
        ], line
    assert stayed == {line for line in _LEAVES_THE_TREE if line.startswith(line_of(path) + " ")}


@pytest.mark.parametrize(
    "under",
    [*READ_BELOW, "interfaces ge-0/0/0 unit 0", "interfaces irb unit 10", "interfaces ge-0/0/0 unit 0 family inet"],
)
def test_a_word_nobody_reads_leaves_the_tree(under: str) -> None:
    """The control of the test above: a word no reader takes at the same
    place is a row and moves nothing else of the tree."""
    start = line_of(under) if under in READ_BELOW else f"set {under}"
    if under in ("system name-server <address>", "system ntp server <address>"):
        others = [*_HOLDERS, start]
    else:
        others = list(_HOLDERS)
    tree, before = _tree([*others, f"{start} nothing-reads-this 1"]), _tree(others)
    rows, rows_before = (t.pop("dropped_tier3_sections") for t in (tree, before))
    assert tree == before
    assert [row for row in rows if row not in rows_before] == [
        "set " + " ".join(path_below([*_words(start[len("set "):]), "nothing-reads-this"])[0]),
    ]


def _paths_of(level: Any, above: tuple[str, ...] = ()) -> list[list[str]]:
    """Every path of the parser's table, a place filled in."""
    fill = {"<name>": "fakeName", "<N>": "10", "<address>": "192.0.2.5", "<value>": "7"}
    found = [list(above)] if above else []
    for word, below in (level or {}).items():
        if word not in (ub._OTHER, ub._BARE):
            found += _paths_of(below, (*above, fill.get(word, word)))
    return found


def test_the_table_is_the_one_typed_by_hand() -> None:
    """The parser's table and READ_BELOW say the same of every path of
    either, of what each path begins with, and of each with a word after
    it that nothing reads -- a keyword's shape or not."""
    paths = _paths_of(ub._BELOW)
    paths += [_words(example_of(path, what)[len("set "):]) for path in READ_BELOW for what in READ_BELOW[path]]
    assert len(paths) > 500
    asked = 0
    for whole in paths:
        for words in (whole, [*whole, "nothing-reads-this"], [*whole, "Fake!"]):
            if jp._what_no_reader_takes(words) is None:
                asked += 1
                by_hand = path_below(words)
                assert ub.what_is_not_read_below(words) == (by_hand and by_hand[0]), words
    assert asked > 1000


#: What was in no output and no row up to 0.8.2, a line of each with its
#: row.
UNREAD_BELOW = {
    "interfaces ge-0/0/0 speed 1g": "interfaces <name> speed",
    "interfaces ge-0/0/0 link-mode full-duplex": "interfaces <name> link-mode",
    "interfaces ge-0/0/0 ether-options no-auto-negotiation": "interfaces <name> ether-options no-auto-negotiation",
    "interfaces ge-0/0/0 hold-time up 5000 down 0": "interfaces <name> hold-time",
    "interfaces ge-0/0/0 esi 00:11:22:33:44:55:66:77:88:99": "interfaces <name> esi",
    "interfaces ge-0/0/0 mac 02:00:00:00:00:01": "interfaces <name> mac",
    "interfaces ae0 aggregated-ether-options minimum-links 2":
        "interfaces <name> aggregated-ether-options minimum-links",
    "interfaces ae0 aggregated-ether-options lacp periodic fast":
        "interfaces <name> aggregated-ether-options lacp periodic",
    "interfaces ge-0/0/0 unit 0 bandwidth 100m": "interfaces <name> unit <N> bandwidth",
    "interfaces ge-0/0/0 unit 0 family iso": "interfaces <name> unit <N> family iso",
    "interfaces ge-0/0/0 unit 0 family mpls": "interfaces <name> unit <N> family mpls",
    "interfaces ge-0/0/0 unit 0 family inet rpf-check": "interfaces <name> unit <N> family inet rpf-check",
    "interfaces ge-0/0/0 unit 0 family inet policer input fakePolicer":
        "interfaces <name> unit <N> family inet policer",
    "interfaces ge-0/0/0 unit 0 family inet unnumbered-address lo0.0":
        "interfaces <name> unit <N> family inet unnumbered-address",
    "interfaces ge-0/0/0 unit 0 family inet address 192.0.2.2/24 preferred":
        "interfaces <name> unit <N> family inet address <address> preferred",
    "interfaces ge-0/0/0 unit 0 family inet address 192.0.2.2/24 arp 192.0.2.8 mac 02:00:00:00:00:02":
        "interfaces <name> unit <N> family inet address <address> arp",
    "interfaces ge-0/0/0 unit 0 family inet6 dad-disable": "interfaces <name> unit <N> family inet6 dad-disable",
    "interfaces ge-0/0/1 unit 0 family ethernet-switching storm-control default":
        "interfaces <name> unit <N> family ethernet-switching storm-control",
    "interfaces ge-0/0/1 unit 0 family inet": "interfaces <name> unit <N> family inet",
    "interfaces ge-0/0/1 unit 0 family inet6": "interfaces <name> unit <N> family inet6",
    "interfaces ge-0/0/1 unit 0 family ethernet-switching": "interfaces <name> unit <N> family ethernet-switching",
    "interfaces interface-range fakeRange unit 0 family ethernet-switching storm-control default":
        "interfaces interface-range <name> unit <N> family ethernet-switching storm-control",
    "interfaces interface-range fakeRange unit 10 vlan-id 10": "interfaces interface-range <name> unit <N>",
    "system login user u full-name fakeName": "system login user <name> full-name",
    'system login user u authentication ssh-rsa "ssh-rsa fakeKey"':
        "system login user <name> authentication ssh-rsa",
    "system syslog host 192.0.2.5 daemon notice": "system syslog host <address> daemon",
    "system syslog host 192.0.2.5 any notice": "system syslog host <address> any notice",
    "system syslog host 192.0.2.5 port 5514": "system syslog host <address> port",
    "system syslog host 192.0.2.5 match fakeWord": "system syslog host <address> match",
    "system syslog host 192.0.2.5 source-address 192.0.2.1": "system syslog host <address> source-address",
    "system syslog host 192.0.2.5 transport tls": "system syslog host <address> transport",
    "system ntp server 192.0.2.6 prefer": "system ntp server <address> prefer",
    "system ntp server 192.0.2.6 key 1": "system ntp server <address> key",
    "routing-options static route 198.51.100.0/24 metric 5": "routing-options static route <address> metric",
    "routing-options static route 198.51.100.0/24 tag 7": "routing-options static route <address> tag",
    "routing-options static route 198.51.100.0/24 no-readvertise":
        "routing-options static route <address> no-readvertise",
    "routing-options static route 198.51.100.0/24 qualified-next-hop 192.0.2.8 tag 5":
        "routing-options static route <address> qualified-next-hop <address> tag",
    "routing-options static route 198.51.100.0/24 bfd-liveness-detection minimum-interval 300":
        "routing-options static route <address> bfd-liveness-detection",
    "routing-instances fakeVrf routing-options static route 198.51.100.0/24 tag 7":
        "routing-instances <name> routing-options static route <address> tag",
    "access address-assignment pool fakePool family inet host fakeHost hardware-address 02:00:00:00:00:03":
        "access address-assignment pool <name> family inet host",
    "access address-assignment pool fakePool family inet dhcp-attributes option 150 ip-address 192.0.2.4":
        "access address-assignment pool <name> family inet dhcp-attributes option",
    "access address-assignment pool fakePool family inet6 prefix 2001:db8::/64":
        "access address-assignment pool <name> family inet6",
    "snmp trap-group fakeTraps categories link": "snmp trap-group <name> categories",
}


@pytest.mark.parametrize("statement", UNREAD_BELOW)
def test_a_statement_below_a_path_that_nobody_reads_is_a_row(statement: str) -> None:
    """The row, and the same row of the statement in an applied group;
    a group that is not applied has its own row and not this one."""
    row = "set " + UNREAD_BELOW[statement]

    def rows(*lines: str) -> list[str]:
        text = "\n".join([*BASE, *lines, ""])
        _check_every_unread_statement_is_said(text)
        return jp.read_intent(text)[0].dropped_tier3_sections

    assert rows(f"set {statement}").count(row) == 1
    in_a_group = f"set groups fakeOther {statement}"
    assert rows(in_a_group, "set apply-groups fakeOther").count(row) == 1
    assert row not in rows(in_a_group)


def test_the_rows_of_the_hierarchical_form_below_a_path() -> None:
    """As ``show configuration`` prints it, and with a block that is not
    shown, whose row stops at the path that is read."""
    text = """\
system {
    host-name r1;
    syslog {
        host 192.0.2.5 {
            any notice;
            port 5514;
        }
    }
}
interfaces {
    ge-0/0/0 {
        speed 1g;
        unit 0 {
            family inet {
                rpf-check;
                address 192.0.2.1/24 {
                    preferred;
                }
            }
            family inet6;
        }
    }
    ge-0/0/1 {
        unit 0 {
            family inet { ... }
        }
    }
}
"""
    assert jp.read_intent(text)[0].dropped_tier3_sections == [
        "set interfaces",
        "set system syslog host <address> any notice",
        "set system syslog host <address> port",
        "set interfaces <name> speed",
        "set interfaces <name> unit <N> family inet rpf-check",
        "set interfaces <name> unit <N> family inet address <address> preferred",
        "set interfaces <name> unit <N> family inet6",
    ]
    _check_every_unread_statement_is_said(text)


#: A name, a key or a community that reads as a word of Junos's own.
@pytest.mark.parametrize("name", ["class", "uid", "unit", "irb", "description", "fakesecret", "0", "any"])
def test_a_name_that_reads_as_a_keyword_is_not_shown(name: str) -> None:
    """A name is known by its place: whatever an operator chose there, a
    row has the placeholder, and what follows is judged as under any
    other name."""
    rows = jp.read_intent("\n".join((
        f"set system login user {name} full-name {name}",
        f"set system login user {name} authentication ssh-rsa {name}",
        f"set system syslog host {name} match {name}",
        f"set system ntp server {name} key {name}",
        f"set snmp trap-group {name} categories {name}",
        f"set access address-assignment pool {name} family inet host {name} ip-address 192.0.2.7",
        f"set interfaces interface-range {name} hold-time up {name}",
        f"set routing-instances {name} routing-options static route 192.0.2.0/24 community {name}",
        f"set routing-options static route 192.0.2.0/24 qualified-next-hop 192.0.2.8 tag {name}",
        "",
    )))[0].dropped_tier3_sections
    assert [row for row in rows if _A_LEVEL_ROW.match(row)] == [
        "set system login user <name> full-name",
        "set system login user <name> authentication ssh-rsa",
        "set system syslog host <address> match",
        "set system ntp server <address> key",
        "set snmp trap-group <name> categories",
        "set access address-assignment pool <name> family inet host",
        "set interfaces interface-range <name> hold-time",
        "set routing-instances <name> routing-options static route <address> community",
        "set routing-options static route <address> qualified-next-hop <address> tag",
    ]


def test_a_word_after_the_last_is_shown_only_as_a_value() -> None:
    """A word where a keyword goes that is no keyword's shape -- a key,
    an address, a quoted string -- is ``<value>``."""
    rows = jp.read_intent("\n".join((
        'set system login user ops authentication "fake Key"',
        "set system syslog host 192.0.2.5 192.0.2.6",
        "set interfaces ge-0/0/0 FAKE",
        "",
    )))[0].dropped_tier3_sections
    assert rows == [
        "set system login user <name> authentication <value>",
        "set system syslog host <address> <value>",
        "set interfaces <name> <value>",
    ]


_STATIC = "set routing-options static route 192.0.2.0/24"
_ROW = "set routing-options static route <address>"
_ADDRESS_OF = "set interfaces {} unit 0 family inet address 192.0.2.1/24"
_ADDRESS_ROW = "set interfaces {} unit <N> family inet address <address>"


@pytest.mark.parametrize("word", ["hunter2word", "preference", "any"])
@pytest.mark.parametrize(
    ("statement", "row"),
    [
        (f"{_STATIC} next-hop 192.0.2.8", f"{_ROW} next-hop <address>"),
        (f"{_STATIC} preference 9", f"{_ROW} preference <value>"),
        (f"{_STATIC} discard", f"{_ROW} discard"),
        (f"{_STATIC} qualified-next-hop 192.0.2.8 preference 9",
         f"{_ROW} qualified-next-hop <address> preference <value>"),
        (f"{_STATIC} qualified-next-hop 192.0.2.8 metric 9",
         f"{_ROW} qualified-next-hop <address> metric <value>"),
        ("set routing-options static defaults preference 9", "set routing-options static defaults preference <value>"),
        ("set system name-server 192.0.2.5 routing-instance fakeVrf",
         "set system name-server <address> routing-instance <name>"),
        ("set system ntp server 192.0.2.5 routing-instance fakeVrf",
         "set system ntp server <address> routing-instance <name>"),
        ("set system syslog host 192.0.2.5 routing-instance fakeVrf",
         "set system syslog host <address> routing-instance <name>"),
        ("set system syslog host 192.0.2.5 any any", "set system syslog host <address> any any"),
        (_ADDRESS_OF.format("ge-0/0/0") + " primary", _ADDRESS_ROW.format("<name>") + " primary"),
        (_ADDRESS_OF.format("ge-0/0/0") + " virtual-gateway-address 192.0.2.9",
         _ADDRESS_ROW.format("<name>") + " virtual-gateway-address <value>"),
        ("set interfaces ae0 aggregated-ether-options lacp active",
         "set interfaces <name> aggregated-ether-options lacp active"),
    ],
)
def test_a_word_after_the_end_of_a_statement_is_not_shown(statement: str, row: str, word: str) -> None:
    """Such a word is nothing Junos has there, and may be anything an
    operator typed: it is ``<value>`` in the shape of a keyword too."""
    rows = jp.read_intent(f"{statement} {word}\n")[0].dropped_tier3_sections
    assert f"{row} <value>" in rows
    assert "hunter2word" not in " ".join(rows)


@pytest.mark.parametrize(
    ("statement", "row"),
    [
        ("set interfaces interface-range fakeRange member ge-0/0/1\n"
         + _ADDRESS_OF.format("interface-range fakeRange") + " preferred",
         _ADDRESS_ROW.format("interface-range <name>") + " preferred"),
        ("set system services dhcp-local-server group fakeDhcp interface ge-0/0/0.0 upto ge-0/0/9.0",
         "set system services dhcp-local-server group <name> interface <name> upto"),
    ],
)
def test_a_word_of_a_statement_that_holds_others_is_shown(statement: str, row: str) -> None:
    """Where a statement may hold others and none is read, the first one
    is named."""
    rows = jp.read_intent(f"{statement}\n")[0].dropped_tier3_sections
    # A server group in a config with no pool has a row of its own.
    assert [r for r in rows if not r.startswith("system services dhcp-local-server: ")] == [row]


def test_the_rows_below_a_path_come_last() -> None:
    """Past the bound it is one of these that is not listed, and no row
    of a whole level: what was said before is said still."""
    levels = [f"set protocols kind{chr(97 + n // 26)}{chr(97 + n % 26)} x" for n in range(LEFT_OUT_ROWS_SHOWN)]
    text = "\n".join(("set interfaces ge-0/0/0 speed 1g", *levels, ""))
    rows = jp.read_intent(text)[0].dropped_tier3_sections
    assert rows == [*(line[: -len(" x")] for line in levels), "(1 more hierarchy levels not read; not listed)"]
    _check_every_unread_statement_is_said(text)


def test_every_message_to_a_server_is_what_the_tree_holds() -> None:
    """``any any`` is not said because it is held: a server of the tree is
    sent every message, and is written with ``any any``."""
    codec = get_codec("juniper_junos")
    host = "set system syslog host 192.0.2.5"
    with_it, without = codec.parse(f"{host} any any\n"), codec.parse(f"{host}\n")
    assert with_it == without
    assert with_it.dropped_tier3_sections == []
    assert f"{host} any any" in codec.render(with_it).splitlines()


@pytest.mark.parametrize(
    ("how", "unit"),
    [("vlan-tagging", "vlan-id 10"), ("stacked-vlan-tagging", "vlan-tags outer 10 inner 20")],
)
def test_how_a_port_is_tagged_is_written(how: str, unit: str) -> None:
    """How a port is tagged is not said because the output holds it: it
    is written for what the port's units say, with the statement in the
    source or without."""
    codec = get_codec("juniper_junos")
    port = "set interfaces ge-0/0/0"
    lines = [f"{port} unit 10 {unit}", f"{port} unit 10 family inet address 192.0.2.1/24"]
    for text in ([f"{port} {how}", *lines], lines):
        assert f"{port} {how}" in codec.render(codec.parse("\n".join(text) + "\n")).splitlines()


def test_the_check_fails_without_the_rows_below_a_path(monkeypatch: pytest.MonkeyPatch) -> None:
    text = "set interfaces ge-0/0/0 speed 1g\n"
    _check_every_unread_statement_is_said(text)
    monkeypatch.setattr(jp, "what_is_not_read_below", lambda tokens: None)
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(text)


# ---------------------------------------------------------------------------
# A job
# ---------------------------------------------------------------------------


def test_a_job_says_the_rows() -> None:
    """A job from Junos says them, and what those statements hold is in
    no output."""
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"), CONFIG, port_rename_map={},
    )
    assert job.rendered, job.error
    for row in CONFIG_ROWS:
        assert row in job.dropped_tier3_sections, row
    for value in (
        "fakePeers", "fakeClass", "fakeView", "fakeRemote", "fakeKey", "fakeStorm", "fakeIpsum",
        "fakeStray", "fakeUnapplied", "65000",
    ):
        assert value not in job.rendered, value


def test_onto_junos_a_groups_body_is_written_as_it_was() -> None:
    """Pinned: a job onto Junos that moves no name writes an applied
    group's body as it was, the statements no reader takes included, and
    still has their rows -- the rows say what the source held that no
    reader took.  A name that moves clears the body (the translator
    says so), and the row is then the whole truth."""
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("juniper_junos"), CONFIG, port_rename_map={},
    )
    assert job.rendered, job.error
    assert "set groups fakeApplied protocols ospf" in job.rendered
    assert "set protocols ospf" in job.dropped_tier3_sections


def test_a_text_that_is_no_config_is_still_said_to_be_none() -> None:
    """Text that is no config, given as Junos, has the row that counts its
    lines and nothing else, and its job is ``partial``: the row is no
    sign that the text was a config.  A level's row is."""
    garbage = "lorem ipsum dolor\nsit amet\n"
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"), garbage, port_rename_map={},
    )
    assert job.dropped_tier3_sections == [MANY_UNKNOWN.format(count=2, first=1)]
    assert job.status is MigrationJobStatus.partial
    known = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"),
        "set protocols lldp interface all\n", port_rename_map={},
    )
    assert known.dropped_tier3_sections == ["set protocols lldp"]
    assert known.status is MigrationJobStatus.completed


def test_the_codec_reads_with_the_parser() -> None:
    """The codec's rows are the parser's, then the detector's of the text
    the parser read, each once."""
    tree, as_read = jp.read_intent(CONFIG)
    assert get_codec("juniper_junos").parse(CONFIG).dropped_tier3_sections == list(
        dict.fromkeys([*tree.dropped_tier3_sections, *detect_tier3_sections_junos(as_read)])
    )
    assert not [row for row in tree.dropped_tier3_sections if is_left_out_row(row) and "set " in row]


# ---------------------------------------------------------------------------
# The check can fail
# ---------------------------------------------------------------------------


def test_the_check_fails_without_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the rows taken out, the check fails."""
    monkeypatch.setattr(jp, "unread_level_rows", lambda labels, **counts: [])
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(CONFIG)


def test_the_check_fails_for_a_row_of_a_path_that_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """A row for a statement a reader takes says no statement nothing
    reads: the check fails."""
    real = jp.unread_level_rows
    monkeypatch.setattr(
        jp, "unread_level_rows",
        lambda labels, **counts: real(["set system host-name", *labels], **counts),
    )
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(CONFIG)


def test_the_check_fails_for_a_read_path_taken_off_the_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a path that is read taken off the parser's list, the parser
    names it: the check fails."""
    monkeypatch.setattr(jp, "_READ", jp._READ - {("snmp", "community")})
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(CONFIG)


def test_the_check_fails_for_every_word_a_top_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were every word at the top taken for a top-level statement,
    ``lorem`` would be a row and not counted: the check fails."""
    monkeypatch.setattr(jp, "_TOP_LEVELS", frozenset({*jp._TOP_LEVELS, "lorem"}))
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(CONFIG)


def test_the_check_fails_for_lines_left_uncounted(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the lines in no level left uncounted, the check fails."""
    real = jp.unread_level_rows
    monkeypatch.setattr(
        jp, "unread_level_rows",
        lambda labels, **counts: real(labels, in_no_level=0, first_in_no_level=0),
    )
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(CONFIG)


def test_the_check_fails_without_the_blocks_not_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the converter telling the reader of no block that is not
    shown, the check fails."""
    real = jp._blockform_convert
    monkeypatch.setattr(
        jp, "_blockform_convert", lambda raw, *, numbers=None, elided=None: real(raw, numbers=numbers),
    )
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(MAX_DEPTH)


def test_the_check_fails_for_a_block_not_shown_named_below_its_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """A row that shows a word below the level a reader takes -- the
    community's name -- fails the check."""
    monkeypatch.setattr(jp, "_elided_path", lambda tokens: tuple(tokens))
    with pytest.raises(AssertionError):
        _check_every_unread_statement_is_said(MAX_DEPTH)


def test_the_tree_check_fails_for_a_line_that_is_read() -> None:
    """Handed a line a reader takes to take out as well (the host name,
    line 7), the check that the tree is as it was fails."""
    with pytest.raises(AssertionError):
        _without_what_rows_name(CONFIG, also=(7,))
