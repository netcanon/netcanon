"""A Junos logical system and a tenant are routers of their own: what
the config gives one is not written into the target's one table.

``logical-systems <name> interfaces ...`` was counted among the "lines
in no hierarchy level this parser knows", in a job that said
``completed``; and an interface of the top that a routing instance of a
logical system or of a tenant names was written with its addresses into
the global table of every target, with that same row.  Now each is
named, and holds the job (``juniper_junos/systems.py``, which says what
of the two forms no Juniper page read confirms).

Each case goes through a job onto every public codec, and the output is
read as text: the address is the only thing in it that begins
``198.51.100.``."""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import holds_the_job
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

TARGETS = list_public_codecs()

HEAD = """\
set version 21.4R3.15
set system host-name r1
set interfaces ge-0/0/0 vlan-tagging
set interfaces ge-0/0/0 unit 0 vlan-id 3
set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24
"""
UNIT_1 = """\
set interfaces ge-0/0/0 unit 1 description kept
set interfaces ge-0/0/0 unit 1 vlan-id 5
set interfaces ge-0/0/0 unit 1 family inet address 198.51.100.1/24
"""
#: The two levels, each with the words a row has for the system.
SYSTEMS = (("logical-systems", "logical system S1"), ("tenants", "tenant S1"))


def _job(text: str, target: str = "cisco_iosxe_cli"):
    return run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target), text, port_rename_map={},
    )


def _member(level: str, name: str) -> str:
    return (
        f"set {level} S1 routing-instances ri instance-type virtual-router\n"
        f"set {level} S1 routing-instances ri interface {name}\n"
    )


def _held(job) -> list[str]:
    return [row for row in job.dropped_tier3_sections if holds_the_job(row)]


def _with(text: str, words: str) -> list[str]:
    return [line for line in text.splitlines() if words in line]


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(("level", "system"), SYSTEMS)
class TestOntoEveryTarget:
    def test_its_own_interfaces_are_named(self, level: str, system: str, target: str) -> None:
        job = _job(HEAD + UNIT_1.replace("set ", f"set {level} S1 "), target)
        assert not _with(job.rendered, "198.51.100.")
        assert _with(job.rendered, "192.0.2.1")
        (row,) = _held(job)
        assert row.startswith(f"{system}: interfaces configured under it")
        assert job.status.value == "partial"
        assert "1 row(s)" in job.error
        assert not [row for row in job.dropped_tier3_sections if "no hierarchy level" in row]

    def test_an_interface_of_the_top_it_names_loses_what_it_routes(
        self, level: str, system: str, target: str,
    ) -> None:
        """Unit 1 alone: unit 0 of the same port keeps its address."""
        assert _with(_job(HEAD + UNIT_1, target).rendered, "198.51.100.1")
        job = _job(HEAD + UNIT_1 + _member(level, "ge-0/0/0.1"), target)
        assert not _with(job.rendered, "198.51.100.")
        assert _with(job.rendered, "192.0.2.1")
        (row,) = _held(job)
        assert row.startswith(f"interfaces ge-0/0/0.1 ({system}): named by a routing instance")
        assert job.status.value == "partial"
        assert "1 row(s)" in job.error


@pytest.mark.parametrize(("level", "system"), SYSTEMS)
def test_the_two_forms_of_a_config_are_read_alike(level: str, system: str) -> None:
    braces = f"""\
version 21.4R3.15;
system {{ host-name r1; }}
interfaces {{
    ge-0/0/0 {{
        vlan-tagging;
        unit 0 {{ vlan-id 3; family inet {{ address 192.0.2.1/24; }} }}
        unit 1 {{ description kept; vlan-id 5; family inet {{ address 198.51.100.1/24; }} }}
    }}
}}
{level} {{
    S1 {{
        interfaces {{ ge-0/0/1 {{ unit 0 {{ family inet {{ address 198.51.100.129/25; }} }} }} }}
        routing-instances {{ ri {{ instance-type virtual-router; interface ge-0/0/0.1; }} }}
    }}
}}
"""
    lines = (
        HEAD + UNIT_1
        + f"set {level} S1 interfaces ge-0/0/1 unit 0 family inet address 198.51.100.129/25\n"
        + _member(level, "ge-0/0/0.1")
    )
    one, other = (get_codec("juniper_junos").parse(text) for text in (braces, lines))
    assert one.model_dump() == other.model_dump()
    assert len([row for row in one.dropped_tier3_sections if holds_the_job(row)]) == 2


def test_the_record_stays() -> None:
    tree = get_codec("juniper_junos").parse(HEAD + UNIT_1 + _member("tenants", "ge-0/0/0.1"))
    unit = next(iface for iface in tree.interfaces if iface.name == "ge-0/0/0.1")
    assert (unit.description, unit.dot1q_vlan, unit.vrf) == ("kept", 5, "")
    assert not unit.ipv4_addresses


#: A statement of the top about an interface, the name a routing
#: instance gives it, and what of it an output must not have.
ROUTED = {
    "IPv4 and IPv6 of an IRB unit with its VLAN": (
        "set vlans V10 vlan-id 10\nset vlans V10 l3-interface irb.10\n"
        "set interfaces irb unit 10 family inet address 198.51.100.1/24\n"
        "set interfaces irb unit 10 family inet6 address 2001:db8::1/64\n",
        "irb.10",
    ),
    "an IRB unit that goes by its VLAN's number, and its pool": (
        "set vlans V101 vlan-id 101\nset vlans V101 l3-interface irb.5\n"
        "set interfaces irb unit 5 family inet address 198.51.100.1/24\n"
        "set system services dhcp-local-server group P interface irb.5\n"
        "set access address-assignment pool P family inet network 198.51.100.0/24\n"
        "set access address-assignment pool P family inet range R low 198.51.100.10\n"
        "set access address-assignment pool P family inet range R high 198.51.100.20\n",
        "irb.5",
    ),
    "a pool no group ties to it, of its network": (
        "set interfaces ge-0/0/4 unit 0 family inet address 198.51.100.1/24\n"
        "set access address-assignment pool P family inet network 198.51.100.0/24\n"
        "set access address-assignment pool P family inet range R low 198.51.100.10\n"
        "set access address-assignment pool P family inet range R high 198.51.100.20\n",
        "ge-0/0/4.0",
    ),
    "a loopback unit": (
        "set interfaces lo0 unit 1 family inet address 198.51.100.1/32\n", "lo0.1",
    ),
    "a VRRP group": (
        "set interfaces ge-0/0/4 unit 0 family inet address 198.51.100.65/26 "
        "vrrp-group 1 virtual-address 198.51.100.66\n",
        "ge-0/0/4.0",
    ),
    "a static route out of it": (
        "set interfaces ge-0/0/4 unit 0 family inet address 198.51.100.65/26\n"
        "set routing-options static route 198.51.100.0/28 next-hop ge-0/0/4.0\n",
        "ge-0/0/4.0",
    ),
    "an address an interface range gives it": (
        "set interfaces interface-range X member ge-0/0/5\n"
        "set interfaces interface-range X unit 0 family inet address 198.51.100.1/24\n",
        "ge-0/0/5.0",
    ),
    "an address a group gives it": (
        "set groups G interfaces ge-0/0/4 unit 0 family inet address 198.51.100.1/24\n"
        "set apply-groups G\n",
        "ge-0/0/4.0",
    ),
}


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("case", ROUTED)
def test_what_hangs_on_the_interface_goes_with_it(case: str, target: str) -> None:
    lines, name = ROUTED[case]
    text = HEAD + lines
    assert _with(_job(text).rendered, "198.51.100.")
    job = _job(text + _member("logical-systems", name), target)
    assert not _with(job.rendered, "198.51.100.")
    assert not _with(job.rendered.lower(), "2001:db8:")
    assert _with(job.rendered, "192.0.2.1")
    assert job.status.value == "partial"
    assert [row for row in _held(job) if row.startswith(f"interfaces {name} (logical system S1)")]


@pytest.mark.parametrize(("lines", "kept"), [
    ("firewall family inet filter F term T then accept", True),
    ("interfaces ge-0/0/7 mtu 9000", True),
    ("protocols lldp interface all", True),
    ("interfaces ge-0/0/0 mtu 9000", False),
    ("interfaces <ge-*> unit <*> family inet dhcp", False),
    ("interfaces interface-range X member ge-0/0/0", False),
    ("access address-assignment pool P family inet network 198.51.100.0/24", False),
    ("routing-options static route 203.0.113.0/24 next-hop ge-0/0/0.1", False),
])
def test_a_group_that_cannot_state_what_is_left_out_is_written_back(lines: str, kept: bool) -> None:
    """Onto Junos a group's body is written back as it was, and it is the
    one way there for a statement no reader takes: every group went when
    one interface was left out, with no word that this was why."""
    text = (
        HEAD + UNIT_1 + _member("tenants", "ge-0/0/0.1")
        + f"set groups G {lines}\nset groups G firewall family inet filter F2 term T then accept\n"
        "set groups G2 interfaces ge-0/0/0 unit 1 family inet address 198.51.100.1/24\n"
        "set apply-groups G\nset apply-groups G2\n"
    )
    job = _job(text, "juniper_junos")
    assert not _with(job.rendered, "198.51.100.")
    assert bool(_with(job.rendered, f"set groups G {lines}")) is kept
    assert bool(_with(job.rendered, "set groups G firewall family inet filter F2")) is kept
    assert _with(job.rendered, "apply-groups") == (["set apply-groups G"] if kept else [])
    (row,) = [row for row in job.dropped_tier3_sections if row.startswith("groups ")]
    assert row.startswith("groups G2: can state" if kept else "groups G, G2: can state")
    before = _job(text.replace(_member("tenants", "ge-0/0/0.1"), ""), "juniper_junos")
    assert _with(before.rendered, "apply-groups") == ["set apply-groups G", "set apply-groups G2"]
    assert not [row for row in before.dropped_tier3_sections if row.startswith("groups ")]


def test_a_dhcp_client_goes_with_it() -> None:
    lines = HEAD + "set interfaces ge-0/0/3 unit 0 family inet dhcp\n"
    assert _with(_job(lines).rendered, "ip address dhcp")
    assert not _with(_job(lines + _member("tenants", "ge-0/0/3.0")).rendered, "ip address dhcp")


def test_an_interface_of_an_instance_of_the_top_stays_there() -> None:
    """Named by both, it is read as it was, and a row says so."""
    text = HEAD + UNIT_1 + (
        "set routing-instances OWN instance-type virtual-router\n"
        "set routing-instances OWN interface ge-0/0/0.1\n"
    )
    job = _job(text + _member("tenants", "ge-0/0/0.1"))
    assert job.rendered == _job(text).rendered
    (row,) = _held(job)
    assert row.startswith("interfaces ge-0/0/0.1 (tenant S1): named by")
    assert "by one of the device's own" in row
    assert job.status.value == "partial"


@pytest.mark.parametrize(("lines", "in_force"), [
    (_member("tenants", "ge-0/0/0.1"), True),
    (_member("tenants", "ge-0/0/0.1")
     + "deactivate tenants S1 routing-instances ri interface ge-0/0/0.1\n", False),
    (_member("tenants", "ge-0/0/0.1") + "deactivate tenants S1 routing-instances ri\n", False),
    (_member("tenants", "ge-0/0/0.1") + "deactivate tenants S1\n", False),
    (_member("tenants", "ge-0/0/0.1") + "delete tenants S1\n", False),
    ("set groups G tenants S1 routing-instances ri interface ge-0/0/0.1\n", False),
    ("set groups G tenants S1 routing-instances ri interface ge-0/0/0.1\nset apply-groups G\n", True),
    ("set groups G tenants <*> routing-instances ri interface ge-0/0/0.1\n"
     "set tenants S1 routing-instances ri instance-type virtual-router\n"
     "set tenants S1 apply-groups G\n", True),
])
def test_only_a_statement_in_force_takes_it_away(lines: str, in_force: bool) -> None:
    job = _job(HEAD + UNIT_1 + lines)
    assert bool(_with(job.rendered, "198.51.100.1")) is not in_force
    assert bool(_held(job)) is in_force
    assert job.status.value == ("partial" if in_force else "completed")


def test_a_deactivated_system_is_one_left_out_row() -> None:
    text = HEAD + UNIT_1.replace("set ", "set logical-systems S1 ") + "deactivate logical-systems S1\n"
    job = _job(text)
    assert job.status.value == "completed"
    assert [row for row in job.dropped_tier3_sections if row.startswith("inactive: logical-systems S1")]
    assert not _held(job)


def test_any_other_statement_is_a_row_of_its_level() -> None:
    """Named, with ``<name>`` for the system's, and no reason to hold a job."""
    job = _job(
        HEAD + "set logical-systems S1 protocols ospf area 0 interface all\n"
        "set tenants S1 security policies default-policy deny-all\n"
    )
    assert job.dropped_tier3_sections == [
        "set logical-systems <name> protocols", "set tenants <name> security",
    ]
    assert job.status.value == "completed"


def test_an_interface_the_top_does_not_state_has_no_row_of_its_own() -> None:
    """One the system configures itself is said by the system's row."""
    job = _job(HEAD + _member("logical-systems", "ge-0/0/9.0"))
    assert not _held(job)
    assert job.dropped_tier3_sections == ["set logical-systems <name> routing-instances"]


def test_a_few_are_named_and_the_rest_counted() -> None:
    text = HEAD + "".join(
        f"set interfaces ge-0/0/{n} unit 0 family inet address 198.51.100.{n}/32\n"
        f"set tenants T{n} routing-instances ri interface ge-0/0/{n}.0\n"
        f"set logical-systems L{n} interfaces ge-0/1/{n} unit 0\n"
        for n in range(1, 41)
    )
    rows = _held(_job(text))
    assert len(rows) == 2
    assert rows[0].startswith("logical system L1, logical system L2, logical system L3 and 37 more: ")
    assert " and 37 more: named by a routing instance" in rows[1]
