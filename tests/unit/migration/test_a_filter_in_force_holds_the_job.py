"""A packet filter the source has in force makes the job ``partial``.

No output holds a filter.  Up to 0.9.0 the job of a config whose ports,
lines or VLANs were held to one said ``completed`` wherever nothing else
was missing, and only a row said that the filter was gone.

``_FORMS`` has a config for each form ``docs/CAPABILITIES.md`` says is
read, and the test compares the two lists, so that a form named there
and not held here fails.  What this module does not see: a filter in a
form that is on neither list.  The forms the document names as not read
are held to saying nothing here, so that the change that reads one has
to take it off that list.

UNVERIFIED: whether ``vlan filter`` takes ``all`` for its list, and how
a running config prints the line; the form is from Cisco's guides.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration._filters_in_use import is_a_filter_row, rules_in_force
from netcanon.migration._tier3_detection import holds_the_job, row_that_holds_the_job
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_DOC = Path(__file__).resolve().parents[3] / "docs" / "CAPABILITIES.md"
_ROW = "filter in use: "
_COUNTED = "{} rule(s) in force (allow rules included)"

#: A config of each source that is ``completed`` onto Arista EOS and holds
#: nothing for a filter: what is ahead of its one port, the port, and what
#: is after it.
_CONFIG: dict[str, str] = {
    "arista_eos": (
        "hostname a\n!\n{top}interface Ethernet1\n   no switchport\n"
        "   ip address 192.0.2.5/24\n{port}!\n{end}end\n"
    ),
    "aruba_aoscx": (
        "hostname a\n{top}interface 1/1/1\n    no shutdown\n    routing\n"
        "    ip address 192.0.2.5/24\n{port}{end}"
    ),
    "aruba_aoss": (
        'hostname "a"\n{top}vlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-24\n'
        "   ip address 192.0.2.5 255.255.255.0\n{port}   exit\n{end}"
    ),
    "cisco_iosxe_cli": (
        "hostname a\n!\n{top}interface GigabitEthernet1/0/1\n no switchport\n"
        " ip address 192.0.2.5 255.255.255.0\n{port}!\n{end}end\n"
    ),
    "cisco_iosxr": (
        "hostname a\n{top}interface GigabitEthernet0/0/0/1\n"
        " ipv4 address 192.0.2.5 255.255.255.0\n{port}!\n{end}end\n"
    ),
    "cisco_nxos": (
        "hostname a\n{top}interface Ethernet1/1\n  no switchport\n"
        "  ip address 192.0.2.5/24\n  no shutdown\n{port}{end}"
    ),
    "dell_os10": (
        "hostname a\n{top}interface ethernet1/1/1\n no shutdown\n no switchport\n"
        " ip address 192.0.2.5/24\n{port}!\n{end}"
    ),
    "fortigate_cli": (
        'config system global\n    set hostname "a"\nend\n{top}config system interface\n'
        '    edit "port1"\n        set ip 192.0.2.5 255.255.255.0\n    next\nend\n{port}{end}'
    ),
    "juniper_junos": (
        "set system host-name a\n{top}"
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.5/24\n{port}{end}"
    ),
    "mikrotik_routeros": (
        "/system identity\nset name=a\n/ip address\n"
        "add address=192.0.2.5/24 interface=ether1\n{top}{port}{end}"
    ),
    "opnsense": (
        "<opnsense><system><hostname>a</hostname></system><interfaces><lan>"
        "<if>igb0</if><enable>1</enable><ipaddr>192.0.2.5</ipaddr><subnet>24</subnet>"
        "</lan></interfaces>{top}{port}{end}</opnsense>"
    ),
    "vyos": (
        "set system host-name a\nset interfaces ethernet eth1 address 192.0.2.5/24\n"
        "{top}{port}{end}"
    ),
}

_FOS_RULE = "    edit {}\n        set action {}\n{}    next\n"
_OFF = "        set status disable\n"


def _fortios(table: str, *rules: str) -> str:
    return f"config firewall {table}\n{''.join(rules)}end\n"


def _automation(*rules: str) -> str:
    return (
        "<OPNsense><Firewall><Filter><rules>"
        f"{''.join(rules)}</rules></Filter></Firewall></OPNsense>"
    )


#: The form as the document has it, the source, where in its config the
#: statement stands, the statement, and what its row says.
_FORMS: list[tuple[str, str, str, str, str]] = [
    ("ip access-group", "cisco_iosxe_cli", "port", " ip access-group F in\n",
     "ip access-group F in, on interface GigabitEthernet1/0/1"),
    ("ip access-group", "arista_eos", "port", "   ip access-group F in\n",
     "ip access-group F in, on interface Ethernet1"),
    ("ip access-group", "cisco_nxos", "port", "  ip access-group F in\n",
     "ip access-group F in, on interface Ethernet1/1"),
    ("ip access-group", "dell_os10", "port", " ip access-group F in\n",
     "ip access-group F in, on interface ethernet1/1/1"),
    ("ip access-group", "aruba_aoss", "port", '   ip access-group "F" in\n',
     'ip access-group "F" in, on vlan 1'),
    ("ipv4 access-group", "cisco_iosxr", "port", " ipv4 access-group F ingress\n",
     "ipv4 access-group F ingress, on interface GigabitEthernet0/0/0/1"),
    ("ipv6 access-group", "arista_eos", "port", "   ipv6 access-group F6 in\n",
     "ipv6 access-group F6 in, on interface Ethernet1"),
    ("mac access-group", "cisco_iosxe_cli", "port", " mac access-group F in\n",
     "mac access-group F in, on interface GigabitEthernet1/0/1"),
    ("ipv6 traffic-filter", "cisco_iosxe_cli", "port", " ipv6 traffic-filter F6 out\n",
     "ipv6 traffic-filter F6 out, on interface GigabitEthernet1/0/1"),
    ("access-class", "cisco_iosxe_cli", "end", "line vty 0 4\n access-class 10 in\n",
     "access-class 10 in, on line vty 0 4"),
    ("vlan filter", "cisco_iosxe_cli", "top", "vlan filter M vlan-list 10-20, 30\n",
     "vlan filter M, on vlan 10-20,30"),
    ("vlan filter", "cisco_nxos", "top", "vlan filter M vlan-list 1-20,26-30\n",
     "vlan filter M, on vlan 1-20,26-30"),
    ("apply access-list", "aruba_aoscx", "port", "    apply access-list ip F in\n",
     "apply access-list ip F in, on interface 1/1/1"),
    ("filter", "juniper_junos", "port",
     "set interfaces ge-0/0/1 unit 0 family inet filter input F\n",
     "family inet filter input F, on interface ge-0/0/1.0"),
    ("firewall in name", "vyos", "port", "set interfaces ethernet eth1 firewall in name F\n",
     "firewall in name F, on interface eth1"),
    ("firewall interface", "vyos", "top", "set firewall interface eth1 in name F\n",
     "firewall in name F, on interface eth1"),
    ("from <zone> firewall", "vyos", "top", "set firewall zone LAN from WAN firewall name F\n",
     "from WAN firewall name F, on zone LAN"),
    ("default-firewall", "vyos", "top", "set firewall zone LAN default-firewall ipv6-name F\n",
     "default-firewall ipv6-name F, on zone LAN"),
    ("intra-zone-filtering", "vyos", "top",
     "set firewall zone LAN intra-zone-filtering firewall name F\n",
     "intra-zone-filtering firewall name F, on zone LAN"),
    ("ip http access-class", "cisco_iosxe_cli", "top", "ip http access-class ipv4 F\n",
     "ip http access-class ipv4 F"),
    ("ntp access-group", "cisco_iosxe_cli", "top", "ntp access-group peer 10\n",
     "ntp access-group peer 10"),
    ("ssh server ... access-list", "cisco_iosxr", "top",
     "ssh server vrf default ipv4 access-list F\n",
     "ssh server vrf default ipv4 access-list F"),
    ("snmp-server ipv4 access-list", "arista_eos", "top", "snmp-server ipv4 access-list F\n",
     "snmp-server ipv4 access-list F"),
    ("access", "cisco_iosxe_cli", "top", "snmp-server group G v3 priv access 10\n",
     "snmp-server group G v3 priv access 10"),
    ("config firewall policy", "fortigate_cli", "end",
     _fortios("policy", _FOS_RULE.format(1, "accept", ""), _FOS_RULE.format(2, "deny", _OFF)),
     f"config firewall policy, {_COUNTED.format(1)}"),
    ("policy6", "fortigate_cli", "end", _fortios("policy6", _FOS_RULE.format(1, "accept", "")),
     f"config firewall policy6, {_COUNTED.format(1)}"),
    ("local-in-policy", "fortigate_cli", "end",
     _fortios("local-in-policy", *(_FOS_RULE.format(n, "deny", "") for n in (1, 2))),
     f"config firewall local-in-policy, {_COUNTED.format(2)}"),
    ("local-in-policy6", "fortigate_cli", "end",
     _fortios("local-in-policy6", _FOS_RULE.format(1, "deny", "")),
     f"config firewall local-in-policy6, {_COUNTED.format(1)}"),
    ("/ip firewall filter", "mikrotik_routeros", "end",
     "/ip firewall filter\nadd action=accept chain=input\nadd action=drop chain=input\n"
     "add action=drop chain=forward disabled=yes\n",
     f"/ip firewall filter, {_COUNTED.format(2)}"),
    ("/ip firewall raw", "mikrotik_routeros", "end",
     "/ip firewall raw add action=drop chain=prerouting\n",
     f"/ip firewall raw, {_COUNTED.format(1)}"),
    ("/ipv6 firewall filter", "mikrotik_routeros", "end",
     "/ipv6 firewall filter\nadd action=drop chain=input disabled=no\n",
     f"/ipv6 firewall filter, {_COUNTED.format(1)}"),
    ("/ipv6 firewall raw", "mikrotik_routeros", "end",
     "/ipv6 firewall raw\nadd action=drop chain=prerouting\n",
     f"/ipv6 firewall raw, {_COUNTED.format(1)}"),
    ("/interface bridge filter", "mikrotik_routeros", "end",
     "/interface bridge filter\nadd action=drop chain=forward\n",
     f"/interface bridge filter, {_COUNTED.format(1)}"),
    ("<filter>", "opnsense", "end",
     "<filter><rule><type>pass</type></rule><rule><type>block</type><disabled>0</disabled></rule>"
     "<rule><type>block</type><disabled>1</disabled></rule></filter>",
     f"<filter>, {_COUNTED.format(2)}"),
    ("<OPNsense><Firewall><Filter>", "opnsense", "end",
     _automation("<rule><enabled>1</enabled></rule>", "<rule><enabled>0</enabled></rule>"),
     f"<OPNsense><Firewall><Filter>, {_COUNTED.format(1)}"),
    ("firewall ipv4 input filter", "vyos", "end",
     "set firewall ipv4 input filter rule 10 action accept\n"
     "set firewall ipv4 input filter rule 20 action drop\n"
     "set firewall ipv4 input filter rule 20 disable\n",
     f"firewall ipv4 input filter, {_COUNTED.format(1)}"),
    ("firewall ipv4 input filter", "vyos", "end",
     "set firewall ipv6 forward filter default-action drop\n",
     "firewall ipv6 forward filter, default-action drop"),
    ("firewall ipv4 input filter", "vyos", "end",
     "set firewall bridge prerouting filter rule 1 action drop\n"
     "set firewall bridge prerouting filter default-action drop\n",
     f"firewall bridge prerouting filter, {_COUNTED.format(1)}, default-action drop"),
    ("firewall ipv4 input filter", "vyos", "end",
     "set firewall ipv4 output raw rule 5 action drop\n",
     f"firewall ipv4 output raw, {_COUNTED.format(1)}"),
    ("security policies", "juniper_junos", "end",
     "set security policies from-zone A to-zone B policy P match source-address any\n"
     "set security policies from-zone A to-zone B policy P then deny\n"
     "set security policies from-zone B to-zone A policy P then permit\n",
     f"security policies, {_COUNTED.format(2)}"),
    ("security policies", "juniper_junos", "end",
     "set security policies default-policy deny-all\n",
     "security policies, default-policy deny-all"),
    ("global", "juniper_junos", "end",
     "set security policies global policy P match from-zone A\n"
     "set security policies global policy P then deny\n",
     f"security policies global, {_COUNTED.format(1)}"),
    ("security-zone <zone> interfaces", "juniper_junos", "end",
     "set security zones security-zone A interfaces ge-0/0/1.0 host-inbound-traffic "
     "system-services ssh\nset security zones security-zone A interfaces ge-0/0/2.0\n",
     "security-zone A, on interface ge-0/0/1.0, ge-0/0/2.0"),
    ("security-zone <zone> interfaces", "juniper_junos", "end",
     "set security zones security-zone A interfaces all\n",
     "security-zone A, on interface all"),
    ("forwarding-options family <family> filter", "juniper_junos", "end",
     "set forwarding-options family inet filter input F\n",
     "family inet filter input F, on forwarding-options"),
    ("forwarding-options family <family> filter", "juniper_junos", "end",
     "set routing-instances R forwarding-options family inet6 filter output F\n",
     "forwarding-options family inet6 filter output F, on routing-instance R"),
    ("zone-member security", "cisco_iosxe_cli", "port", " zone-member security A\n",
     "zone-member security A, on interface GigabitEthernet1/0/1"),
    ("service-policy type inspect", "cisco_iosxe_cli", "end",
     "zone-pair security ZP source A destination B\n service-policy type inspect PM\n!\n",
     "service-policy type inspect PM, on zone-pair security ZP source A destination B"),
    ("ip inspect", "cisco_iosxe_cli", "port", " ip inspect FW in\n",
     "ip inspect FW in, on interface GigabitEthernet1/0/1"),
]

#: A definition nothing uses, or a table with no rule in force: the source,
#: where it stands and the text.  Its own row is all it has.
_NOT_IN_FORCE: dict[str, tuple[str, str, str]] = {
    "ios-xe list": ("cisco_iosxe_cli", "top", "ip access-list extended F\n permit ip any any\n!\n"),
    "eos list": ("arista_eos", "top", "ip access-list F\n   10 permit ip any any\n!\n"),
    "nx-os access map": (
        "cisco_nxos", "top", "vlan access-map M 10\n  match ip address F\n  action drop\n",
    ),
    "vlan filter taken back": ("cisco_nxos", "top", "no vlan filter M vlan-list 1-20\n"),
    "vlan filter with no list": ("cisco_nxos", "top", "vlan filter M\n"),
    "aos-cx list": ("aruba_aoscx", "top", "access-list ip F\n    10 permit any any any\n"),
    "junos filter": (
        "juniper_junos", "end", "set firewall family inet filter F term A then accept\n",
    ),
    "fortios disabled": (
        "fortigate_cli", "end", _fortios("policy", _FOS_RULE.format(1, "accept", _OFF)),
    ),
    "fortios empty": ("fortigate_cli", "end", _fortios("local-in-policy6")),
    "fortios address": (
        "fortigate_cli", "end",
        'config firewall address\n    edit "A"\n        set type fqdn\n    next\nend\n',
    ),
    "routeros disabled": (
        "mikrotik_routeros", "end", "/ip firewall filter\nadd action=drop chain=input disabled=yes\n",
    ),
    "routeros nat": (
        "mikrotik_routeros", "end", "/ip firewall nat\nadd action=masquerade chain=srcnat\n",
    ),
    "opnsense disabled": (
        "opnsense", "end", "<filter><rule><disabled>1</disabled></rule></filter>",
    ),
    "opnsense none": ("opnsense", "end", "<filter/>"),
    "opnsense automation off": ("opnsense", "end", _automation("<rule><enabled>0</enabled></rule>")),
    "vyos set used nowhere": (
        "vyos", "end", "set firewall ipv4 name F rule 1 action drop\n"
        "set firewall ipv4 name F default-action drop\n",
    ),
    "vyos chain that accepts": (
        "vyos", "end", "set firewall ipv4 input filter default-action accept\n",
    ),
    "vyos chain with its rule off": (
        "vyos", "end", "set firewall ipv4 input filter rule 1 action drop\n"
        "set firewall ipv4 input filter rule 1 disable\n",
    ),
    "srx zone with no port": (
        "juniper_junos", "end",
        "set security zones security-zone A host-inbound-traffic system-services ssh\n",
    ),
    "srx that lets through what no policy takes": (
        "juniper_junos", "end", "set security policies default-policy permit-all\n",
    ),
    "srx policy that is deactivated": (
        "juniper_junos", "end",
        "set security policies from-zone A to-zone B policy P then deny\n"
        "deactivate security policies from-zone A to-zone B policy P\n",
    ),
    "srx group not applied": (
        "juniper_junos", "end",
        "set groups G security policies global policy P then deny\n"
        "set groups G security zones security-zone A interfaces ge-0/0/1.0\n",
    ),
    "ios-xe zone pair with no policy": (
        "cisco_iosxe_cli", "end",
        "zone security A\nzone-pair security ZP source A destination self\n!\n",
    ),
    "ios-xe inspection rules": ("cisco_iosxe_cli", "top", "ip inspect name FW tcp\n"),
}

#: What the document says is not read: the words it names it by, the
#: source, and the text.
_NOT_READ: list[tuple[str, str, str]] = [
    ("service-policy", "cisco_iosxe_cli", "control-plane\n service-policy input COPP\n!\n"),
    ("http server", "cisco_iosxr", "http server ssl access-group F\n"),
    ("snmp-server file-transfer", "cisco_iosxe_cli",
     "snmp-server file-transfer access-group 10 protocol tftp\n"),
    ("global-options state-policy", "vyos",
     "set firewall global-options state-policy invalid action drop\n"),
    ("/interface ethernet switch rule", "mikrotik_routeros",
     "/interface ethernet switch rule\nadd ports=ether1 switch=switch1\n"),
    ("interface-policy", "fortigate_cli",
     _fortios("interface-policy", _FOS_RULE.format(1, "deny", ""))),
    ("logical-systems", "juniper_junos",
     "set logical-systems L security policies from-zone A to-zone B policy P then deny\n"
     "set logical-systems L interfaces ge-0/0/9 unit 0 family inet filter input F\n"),
    ("tenants", "juniper_junos",
     "set tenants T security policies from-zone A to-zone B policy P then deny\n"
     "set tenants T security zones security-zone A interfaces ge-0/0/9.0\n"),
]


def _text(source: str, place: str = "end", statement: str = "") -> str:
    parts = {"top": "", "port": "", "end": "", place: statement}
    return _CONFIG[source].format(**parts)


def _job(text: str, source: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _filters(job: MigrationJob) -> list[str]:
    return [row for row in job.dropped_tier3_sections if is_a_filter_row(row)]


def _section() -> tuple[str, str, str]:
    """The document's entry on filters: what is ahead of `Read:`, the forms
    it says are read, and those it says are not."""
    text = _DOC.read_text(encoding="utf-8")
    entry = text[text.index("* **`filter in use: <statement>, on <place>`**"):]
    entry = " ".join(entry[:entry.index("\n* **", 1)].split())
    said, _, rest = entry.partition(" Read: ")
    read, _, not_read = rest.partition(" Not read: ")
    assert said and read and not_read
    return said, read, not_read


def test_the_forms_are_the_documents() -> None:
    _said, read, _not_read = _section()
    assert set(re.findall(r"`([^`]+)`", read)) == {form for form, *_rest in _FORMS}


def test_what_is_not_read_is_named_in_the_document() -> None:
    _said, _read, not_read = _section()
    assert set(re.findall(r"`([^`]+)`", not_read)) == {name for name, *_rest in _NOT_READ}


@pytest.mark.parametrize("source", _CONFIG)
def test_the_config_with_no_filter_is_completed(source: str) -> None:
    job = _job(_text(source), source, "arista_eos")
    assert job.status.value == "completed", job.error
    assert not _filters(job)


@pytest.mark.parametrize(
    ("source", "place", "statement", "says"),
    [form[1:] for form in _FORMS], ids=[f"{form[1]}: {form[4]}" for form in _FORMS],
)
def test_a_filter_in_force_holds_the_job(source: str, place: str, statement: str, says: str) -> None:
    """Onto another platform, and onto its own: a config that comes back
    on the platform it left has lost its filters as well."""
    for target in ("arista_eos", source):
        job = _job(_text(source, place, statement), source, target)
        assert _filters(job) == [row_that_holds_the_job(f"{_ROW}{says}")], target
        assert job.status.value == "partial", target
        assert "packet filters in force" in (job.error or "")
        assert "1 row(s)" in (job.error or "")
        # The sentence on what the output does not hold of the ports is
        # for the rows on ports.
        assert "every static route" not in (job.error or "")


@pytest.mark.parametrize("which", _NOT_IN_FORCE)
def test_what_filters_nothing_holds_nothing(which: str) -> None:
    source, place, text = _NOT_IN_FORCE[which]
    job = _job(_text(source, place, text), source, "arista_eos")
    assert not _filters(job)
    assert job.status.value == "completed", job.error


@pytest.mark.parametrize(("name", "source", "text"), _NOT_READ)
def test_a_form_that_is_not_read_says_nothing_of_a_filter(name: str, source: str, text: str) -> None:
    assert not _filters(_job(_text(source, "top", text), source, "arista_eos")), name


def test_every_target_is_held() -> None:
    text = _text("cisco_iosxe_cli", "port", " ip access-group F in\n")
    for target in list_public_codecs():
        job = _job(text, "cisco_iosxe_cli", target)
        assert job.status.value == "partial", target
        assert "packet filters in force" in (job.error or ""), target


def test_a_filter_and_a_lost_route_are_two_sentences() -> None:
    """Each kind of row is counted in its own sentence, and in no other."""
    text = _text(
        "cisco_iosxe_cli", "end",
        "ip route 203.0.113.0 255.255.255.0 dhcp\nline vty 0 4\n access-class 10 in\n",
    )
    job = _job(text, "cisco_iosxe_cli", "arista_eos")
    held = [row for row in job.dropped_tier3_sections if holds_the_job(row)]
    assert len(held) == 2 and len(_filters(job)) == 1
    assert (job.error or "").count("1 row(s)") == 2


def test_the_row_that_counts_the_rest_holds_the_job_too() -> None:
    lines = "".join(f" ip access-group F{n} in\n" for n in range(203))
    job = _job(_text("cisco_iosxe_cli", "port", lines), "cisco_iosxe_cli", "arista_eos")
    rows = _filters(job)
    assert rows[-1] == row_that_holds_the_job("(3 more filters in use; not listed)")
    assert len(rows) == 201 and all(map(holds_the_job, rows))
    assert "201 row(s)" in (job.error or "")
    assert "every static route" not in (job.error or "")


def test_a_policy_met_again_goes_by_its_last_status() -> None:
    """FortiOS applies a text line by line: an entry opened again goes on."""
    on, off = _FOS_RULE.format(1, "accept", ""), _FOS_RULE.format(1, "accept", _OFF)
    back = "    edit 1\n        set status enable\n    next\n"
    for rules, held in (((on, off), False), ((off, on), False), ((off, back), True), ((on, on), True)):
        job = _job(_text("fortigate_cli", "end", _fortios("policy", *rules)), "fortigate_cli", "arista_eos")
        assert _filters(job) == (
            [row_that_holds_the_job(f"{_ROW}config firewall policy, {_COUNTED.format(1)}")] if held else []
        ), rules


def test_a_vyos_chain_reads_the_same_in_braces() -> None:
    braces = (
        "firewall {\n    ipv4 {\n        input {\n            filter {\n"
        "                default-action drop\n"
        "                rule 10 {\n                    action accept\n                }\n"
        "                rule 20 {\n                    action drop\n"
        "                    disable\n                }\n"
        "            }\n        }\n    }\n}\n"
        "interfaces {\n    ethernet eth1 {\n        address 192.0.2.5/24\n    }\n}\n"
        "system {\n    host-name a\n}\n"
    )
    assert _filters(_job(braces, "vyos", "arista_eos")) == [row_that_holds_the_job(
        f"{_ROW}firewall ipv4 input filter, {_COUNTED.format(1)}, default-action drop",
    )]


def _srx(text: str) -> list[str]:
    """The rows for a Junos config, as the row reads ahead of the words
    that hold the job."""
    rows = _filters(_job(text, "juniper_junos", "arista_eos"))
    assert all(map(holds_the_job, rows))
    return [row.removesuffix(row_that_holds_the_job("")).removeprefix(_ROW) for row in rows]


_BETWEEN = "set security policies from-zone A to-zone B policy "


@pytest.mark.parametrize(("text", "says"), [
    # A policy is its zones and its name, on however many lines.
    (f"{_BETWEEN}P match source-address any\n{_BETWEEN}P match application any\n"
     f"{_BETWEEN}P then deny\n{_BETWEEN}P then log session-init\n",
     [f"security policies, {_COUNTED.format(1)}"]),
    (f"{_BETWEEN}P then deny\n{_BETWEEN}Q then permit\n"
     "deactivate security policies from-zone A to-zone B policy P\n",
     [f"security policies, {_COUNTED.format(1)}"]),
    # What it lets through by default does not undo a policy that denies.
    (f"{_BETWEEN}P then deny\nset security policies default-policy permit-all\n",
     [f"security policies, {_COUNTED.format(1)}"]),
    (f"{_BETWEEN}P then permit\nset security policies default-policy deny-all\n",
     [f"security policies, {_COUNTED.format(1)}, default-policy deny-all"]),
    # The config's own default stands before a group's.
    ("set groups G security policies default-policy deny-all\nset apply-groups G\n"
     "set security policies default-policy permit-all\n", []),
    # A group counts where it is applied; a wildcard goes to what is there.
    (f"{_BETWEEN}P then permit\nset apply-groups G\n"
     "set groups G security policies from-zone <*> to-zone <*> policy LAST then deny\n"
     "set groups G security policies from-zone <*> to-zone <*> policy <*> then log session-init\n"
     "set groups H security policies from-zone A to-zone B policy R then deny\n",
     [f"security policies, {_COUNTED.format(2)}"]),
    ("set groups G security policies from-zone <*> to-zone <*> policy LAST then deny\n"
     "set apply-groups G\n", []),
    ("set groups G security zones security-zone A interfaces ge-0/0/1.0\n"
     "set groups G security zones security-zone <*> interfaces <*> host-inbound-traffic "
     "system-services ping\nset apply-groups G\n",
     ["security-zone A, on interface ge-0/0/1.0 (group G)"]),
    # A group's name in quotes is one name, with the spaces it has.
    ("set groups \"G 1\" security policies global policy P then deny\n"
     "set apply-groups [ H \"G 1\" ]\n",
     [f"security policies global, {_COUNTED.format(1)}"]),
    ("set groups \"G 1\" security policies global policy P then deny\n"
     "set apply-groups [ G 1 ]\n", []),
    ("set groups \"G 1\" interfaces ge-0/0/1 unit 0 family inet filter input F\n"
     "set apply-groups \"G 1\"\n",
     ['family inet filter input F, on interface ge-0/0/1.0 (group "G 1")']),
    ("set security zones functional-zone management interfaces ge-0/0/1.0\n",
     ["functional-zone management, on interface ge-0/0/1.0"]),
    ("set forwarding-options family vpls flood input F\n",
     ["family vpls flood input F, on forwarding-options"]),
])
def test_the_policies_and_zones_of_an_srx(text: str, says: list[str]) -> None:
    assert _srx(_text("juniper_junos", "end", text)) == says


def test_the_policies_of_a_committed_srx_are_counted() -> None:
    """The counts are typed from the text: four between zones, two global."""
    text = (
        Path(__file__).resolve().parents[2]
        / "fixtures/real/junos/jnprautomate_mnha_vsrx_a_junos.set"
    ).read_text(encoding="utf-8")
    rows = _srx(text)
    assert rows[-2:] == [
        f"security policies, {_COUNTED.format(4)}, default-policy deny-all",
        f"security policies global, {_COUNTED.format(2)}",
    ]
    assert sum(row.startswith("security-zone ") for row in rows) == 8


def test_an_srx_reads_the_same_in_braces() -> None:
    sets = (
        "set system host-name a\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.5/24\n"
        "set security policies from-zone A to-zone B policy P match source-address any\n"
        "set security policies from-zone A to-zone B policy P then deny\n"
        "set security policies from-zone A to-zone B policy Q then permit\n"
        "deactivate security policies from-zone A to-zone B policy Q\n"
        "set security policies global policy G then deny\n"
        "set security policies default-policy deny-all\n"
        "set security zones security-zone A interfaces ge-0/0/1.0\n"
        "set forwarding-options family inet filter input F\n"
    )
    braces = (
        "system {\n    host-name a;\n}\n"
        "interfaces {\n    ge-0/0/1 {\n        unit 0 {\n            family inet {\n"
        "                address 192.0.2.5/24;\n            }\n        }\n    }\n}\n"
        "security {\n    policies {\n        from-zone A to-zone B {\n"
        "            policy P {\n                match {\n                    source-address any;\n"
        "                }\n                then {\n                    deny;\n                }\n"
        "            }\n"
        "            inactive: policy Q {\n                then {\n                    permit;\n"
        "                }\n            }\n        }\n"
        "        global {\n            policy G {\n                then {\n                    deny;\n"
        "                }\n            }\n        }\n"
        "        default-policy {\n            deny-all;\n        }\n    }\n"
        "    zones {\n        security-zone A {\n            interfaces {\n"
        "                ge-0/0/1.0;\n            }\n        }\n    }\n}\n"
        "forwarding-options {\n    family inet {\n        filter {\n            input F;\n"
        "        }\n    }\n}\n"
    )
    says = [
        "family inet filter input F, on forwarding-options",
        "security-zone A, on interface ge-0/0/1.0",
        f"security policies, {_COUNTED.format(1)}, default-policy deny-all",
        f"security policies global, {_COUNTED.format(1)}",
    ]
    assert sorted(_srx(sets)) == sorted(says)
    assert _srx(braces) == _srx(sets)


def test_a_zone_pair_with_the_router_itself_comes_first() -> None:
    text = _text(
        "cisco_iosxe_cli", "port", " zone-member security A\n ip access-group F in\n",
    ).replace("end\n", (
        "zone-pair security ZP source A destination self\n service-policy type inspect PM\n!\n"
        "end\n"
    ))
    rows = _filters(_job(text, "cisco_iosxe_cli", "arista_eos"))
    assert [row.removeprefix(_ROW).split(" ")[0] for row in rows] == [
        "service-policy", "zone-member", "ip",
    ]


def test_a_table_s_row_shows_no_rule() -> None:
    """A rule's name, comment and addresses stay out of the row."""
    fake = "fakeRuleName"
    texts = {
        "fortigate_cli": _fortios(
            "policy", f'    edit 7\n        set name "{fake}"\n        set comments "{fake}"\n    next\n',
        ),
        "mikrotik_routeros": f"/ip firewall filter\nadd action=drop chain=input comment={fake}\n",
        "opnsense": f"<filter><rule><descr>{fake}</descr></rule></filter>",
        "vyos": f"set firewall ipv4 input filter rule 7 description {fake}\n",
    }
    for source, text in texts.items():
        (row,) = _filters(_job(_text(source, "end", text), source, "arista_eos"))
        assert fake not in row and " 7" not in row, source


@pytest.mark.parametrize("row", [
    "config firewall policy", "/ip firewall filter", "<filter>", "firewall",
    "(3 more command words not read; not listed)", "ip route: 1 route(s) in the global table",
])
def test_no_other_row_is_a_filters(row: str) -> None:
    assert not is_a_filter_row(row)


def test_a_table_with_a_default_and_no_rule_counts_none() -> None:
    assert rules_in_force("X", 0, also="default-action drop") == f"{_ROW}X, default-action drop"
