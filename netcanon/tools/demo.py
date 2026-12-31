"""Netcanon demo — run a cross-vendor translation in one command, no setup.

Shipped inside the ``netcanon`` package (wheel + Docker image), so it
works from a bare install with no source checkout::

    pip install netcanon
    netcanon demo                         # default: Cisco IOS-XE -> Junos
    netcanon demo --pair fortigate__mikrotik
    netcanon demo --list                  # show every available scenario

In the Docker image the entrypoint is the FastAPI server, so override
it to reach the CLI::

    docker run --rm --entrypoint netcanon \\
        registry.gitlab.com/netcanon/netcanon:latest demo --pair cisco__junos

From a source checkout the repo-root shim also works::

    python tools/demo.py --pair cisco__junos

Each scenario uses a small embedded synthetic config (~10-25 lines) so the
demo is fully self-contained: no devices, no fixtures on disk, no FastAPI
server.

Internally this runs the rename-aware migration pipeline
(``run_plan_with_rename``) — the run the HTTP API's
``POST /api/v1/migration/plan`` makes for a request that declares no
devices.  So the cross-vendor interface-name translation you see here
(``GigabitEthernet1/0/1`` -> ``ge-1/0/1``) is exactly what the API and
browser UI produce, through the same codec registry.  The API then
reads that run for port names it left unsettled — two source names on
one name, a name dropped for want of one, a name the translator could
not read and left as the source config has it — and calls such a job
``partial`` until an entry of ``port_rename_map`` decides each.

The demo does not: it prints the output, and lists such a name under
its advisories.  The two scenarios on the landing page
(``cisco__junos``, ``aruba__arista``) have none, nor have
``fortigate__mikrotik`` and ``nxos__os10``.  The API calls three of the
four ``completed``.  ``fortigate__mikrotik`` is ``partial`` on purpose:
its firewall policy is in no output, which is what it is there to show.
The demo prints it whole, with the reason, and takes a scenario that is
``partial`` for any other reason, or not at all, as failed.
``tests/unit/tools/test_demo.py`` pins what the API calls each.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass

from ..migration._filters_in_use import filters_lost
from ..migration._tier3_detection import holds_the_job, row_that_holds_the_job
from ..migration.codecs.registry import get_codec
from ..models.migration import MigrationJob, MigrationJobStatus
from ..services.migration_pipeline import run_plan_with_rename

# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


@dataclass
class Scenario:
    name: str
    source_codec: str
    target_codec: str
    description: str
    source_text: str
    #: The filters whose loss makes this scenario ``partial`` on purpose,
    #: each as its row reads.
    lost_filters: tuple[str, ...] = ()


_CISCO_IOSXE = """\
hostname access-sw-01
!
vlan 10
 name DATA
!
vlan 20
 name VOICE
!
interface GigabitEthernet1/0/1
 description Server-A
 switchport mode access
 switchport access vlan 10
 no shutdown
!
interface GigabitEthernet1/0/2
 description Desk-Phone
 switchport mode access
 switchport access vlan 20
 no shutdown
!
interface GigabitEthernet1/0/24
 description Uplink-to-core
 switchport mode trunk
 switchport trunk allowed vlan 10,20
!
snmp-server community public RO
ip name-server 192.168.1.10
ip name-server 192.168.1.11
ntp server 192.168.1.20
!
ip access-list extended MGMT-PROTECT
 permit tcp 192.168.99.0 0.0.0.255 any eq 22
 deny   ip any any log
!
ip nat inside source list MGMT-PROTECT interface GigabitEthernet1/0/24 overload
!
ip route 0.0.0.0 0.0.0.0 192.168.1.1
"""


_FORTIGATE = """\
config system global
    set hostname "branch-fw-01"
end
config system dns
    set primary 192.168.1.10
    set secondary 192.168.1.11
end
config system interface
    edit "internal1"
        set ip 192.168.10.1 255.255.255.0
        set allowaccess ping
    next
    edit "internal2"
        set ip 192.168.20.1 255.255.255.0
        set allowaccess ping
    next
end
config system dhcp server
    edit 1
        set interface "internal1"
        set default-gateway 192.168.10.1
        set netmask 255.255.255.0
        config ip-range
            edit 1
                set start-ip 192.168.10.100
                set end-ip 192.168.10.200
            next
        end
    next
end
config firewall policy
    edit 1
        set name "lan-to-wan"
        set srcintf "internal1"
        set dstintf "wan1"
        set srcaddr "all"
        set dstaddr "all"
        set action accept
        set schedule "always"
        set service "ALL"
        set nat enable
    next
end
"""


_ARUBA_AOSS = """\
hostname "access-sw-01"
!
vlan 1
   name "DEFAULT_VLAN"
   no untagged 1-24
   no ip address
   exit
vlan 10
   name "USERS"
   untagged 1-20
   ip address 192.168.10.1 255.255.255.0
   exit
vlan 20
   name "MGMT"
   tagged 21-24
   ip address 192.168.20.1 255.255.255.0
   exit
ip default-gateway 192.168.1.1
ip dns server-address priority 1 192.168.1.10
snmp-server community "monitoring" operator
"""


_CISCO_NXOS = """\
hostname dc-leaf-01
feature interface-vlan
feature lacp
feature vpc
!
vlan 10
  name WEB
vlan 20
  name APP
!
vpc domain 1
  peer-keepalive destination 192.0.2.2 source 192.0.2.1
!
interface Vlan10
  no shutdown
  ip address 10.10.10.2/24
!
interface Vlan20
  no shutdown
  ip address 10.10.20.2/24
!
interface port-channel10
  description server-01 bond
  switchport mode trunk
  switchport trunk native vlan 10
  switchport trunk allowed vlan 10,20
!
interface Ethernet1/1
  description server-01 nic1
  channel-group 10 mode active
!
interface Ethernet1/2
  description web-host
  switchport access vlan 10
!
interface Ethernet1/49
  description spine-01
  no switchport
  ip address 10.0.0.1/31
!
ip route 0.0.0.0/0 10.0.0.0
ntp server 192.0.2.10
snmp-server community monitoring group network-operator
"""


SCENARIOS: dict[str, Scenario] = {
    "cisco__junos": Scenario(
        name="Cisco IOS-XE -> Juniper Junos",
        source_codec="cisco_iosxe_cli",
        target_codec="juniper_junos",
        description=(
            "Translate a Catalyst access switch into Junos set-form: "
            "hostname, VLAN definitions, switchport access + trunk ports "
            "with their VLAN membership, an SNMP community, DNS / NTP "
            "servers, and a default static route - including cross-vendor "
            "interface-name translation (GigabitEthernet1/0/1 -> ge-1/0/1). "
            "The source also carries an ACL and a NAT rule, which are "
            "detected and deliberately NOT translated (the Tier-3 boundary) "
            "- they are listed by name instead."
        ),
        source_text=_CISCO_IOSXE,
    ),
    "fortigate__mikrotik": Scenario(
        name="Fortinet FortiGate -> MikroTik RouterOS",
        source_codec="fortigate_cli",
        target_codec="mikrotik_routeros",
        description=(
            "Translate FortiGate's nested config / edit / set / next / end "
            "model (system global, system dns, system interface, system "
            "dhcp server) into RouterOS's `/path` slash-prefixed form. "
            "The source also carries a firewall policy, which is detected "
            "and deliberately NOT translated (the Tier-3 boundary) - "
            "stateful policy does not move between vendors by find-replace. "
            "So the job is `partial`, on purpose, and says why"
        ),
        source_text=_FORTIGATE,
        lost_filters=(
            row_that_holds_the_job(
                "filter in use: config firewall policy, 1 rule(s) in force (allow rules included)"
            ),
        ),
    ),
    "aruba__arista": Scenario(
        name="Aruba AOS-S -> Arista EOS",
        source_codec="aruba_aoss",
        target_codec="arista_eos",
        description=(
            "Switch refresh: translate AOS-S's banner-style positional "
            "port-list grammar (untagged 1-20, tagged 21-24) into Arista "
            "EOS's per-interface switchport configuration."
        ),
        source_text=_ARUBA_AOSS,
    ),
    "nxos__os10": Scenario(
        name="Cisco NX-OS -> Dell OS10",
        source_codec="cisco_nxos",
        target_codec="dell_os10",
        description=(
            "Data-centre leaf refresh: translate an NX-OS leaf (VLANs, "
            "VLAN interfaces, a server-facing LACP port-channel trunk, a "
            "routed spine uplink, a static route, NTP and SNMP) into Dell "
            "OS10 - including interface-name translation (Ethernet1/49 -> "
            "ethernet1/1/49) and the trunk's native VLAN, which OS10 "
            "states as the port's access VLAN.  The source also carries a "
            "vPC domain, which is detected and deliberately NOT translated "
            "(the Tier-3 boundary) - OS10's counterpart, VLT, is set up by "
            "hand."
        ),
        source_text=_CISCO_NXOS,
    ),
}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


_HEADER = "=" * 72


def _print_section(title: str, body: str = "") -> None:
    print(_HEADER)
    print(title)
    print(_HEADER)
    if body:
        print(body)


def _list_scenarios() -> None:
    print(_HEADER)
    print("Available demo scenarios")
    print(_HEADER)
    for key, scenario in SCENARIOS.items():
        print(f"  --pair {key}")
        print(f"      {scenario.name}")
        # Wrap description lightly (don't pull in textwrap for one line)
        for line in scenario.description.split(". "):
            line = line.strip().rstrip(".")
            if line:
                print(f"      {line}.")
        print()


def _is_as_meant(scenario: Scenario, job: MigrationJob) -> bool:
    """Whether *job* ended as *scenario* is meant to end: ``completed``,
    or ``partial`` for the filters it names and for nothing else."""
    if not scenario.lost_filters:
        return job.status == MigrationJobStatus.completed
    return (
        job.status == MigrationJobStatus.partial
        and job.error == filters_lost(len(scenario.lost_filters))
        and tuple(filter(holds_the_job, job.dropped_tier3_sections)) == scenario.lost_filters
        and (job.validation is None or job.validation.severity != "block")
    )


def _run_scenario(scenario: Scenario) -> int:
    _print_section(f"SCENARIO: {scenario.name}")
    print(scenario.description)
    print()

    _print_section(
        f"INPUT ({scenario.source_codec})",
        scenario.source_text.rstrip(),
    )
    print()

    source = get_codec(scenario.source_codec)
    target = get_codec(scenario.target_codec)
    job = run_plan_with_rename(source, target, scenario.source_text, port_rename_map={})

    # API-5: branch on the enum, not the stringified repr. There are THREE
    # terminal states (completed / partial / failed); the old
    # ``str(job.status).endswith("failed")`` matched only `failed` and let a
    # `partial` job (a block-severity validation, or a wrong-codec empty tree)
    # print the full success flow and exit 0.
    if not _is_as_meant(scenario, job):
        label = {
            MigrationJobStatus.failed: "FAILED",
            MigrationJobStatus.partial: "PARTIAL",
        }.get(job.status, "NOT AS THIS SCENARIO IS MEANT TO END")
        _print_section(label)
        if job.error:
            print(f"Error: {job.error}")
        if job.status == MigrationJobStatus.partial:
            print(
                "Job did not fully translate (lossy / unsupported surfaces or "
                "unrecognised input); output is NOT deploy-safe. See the "
                "validation report."
            )
        if scenario.lost_filters:
            print("This scenario is meant to be partial for these rows and nothing else:")
            for entry in scenario.lost_filters:
                print(f"  - {entry}")
        return 1

    _print_section(
        f"OUTPUT ({scenario.target_codec})",
        (job.rendered or "").rstrip(),
    )
    print()

    # Show the cross-vendor interface-name translation explicitly — it
    # is the load-bearing step that turns source-vendor port names into
    # valid target-vendor syntax (GigabitEthernet1/0/1 -> ge-1/0/1).
    renames = dict(job.port_renames or {})
    if renames:
        _print_section("Interface-name translations applied")
        for src_name, tgt_name in renames.items():
            print(f"  {src_name} -> {tgt_name}")
        print()

    # Advisories: port names the target codec has no clean equivalent
    # for (each line says what became of it), plus any other per-pane
    # warnings — honest about what the auto-heuristic could not resolve.
    if job.warnings:
        _print_section("Advisories")
        for entry in job.warnings:
            print(f"  - {entry}")
        print()

    # Honest reporting of what didn't translate
    dropped = list(job.dropped_tier3_sections or [])
    if dropped:
        _print_section("Tier-3 sections detected but NOT translated")
        for entry in dropped:
            print(f"  - {entry}")
        print()
    else:
        _print_section("Tier-3 sections detected")
        print("  (none -- input was Tier-1/2 only)")
        print()

    if scenario.lost_filters:
        _print_section("This job is `partial`, on purpose")
        print(job.error)
        print()

    _print_section("Done")
    print(
        f"Translated {scenario.source_codec} -> {scenario.target_codec} via "
        f"the canonical-intermediate model."
    )
    print(
        "Same pipeline used by the HTTP API at /api/v1/migration; same codec "
        "registry; same matrix-honesty discipline.  See "
        "docs/walkthroughs/ for narrative walkthroughs of real-world "
        "migration scenarios."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="netcanon demo",
        description=(
            "Run a cross-vendor translation demo in one command.  "
            "No setup, no devices, no FastAPI server."
        ),
    )
    parser.add_argument(
        "--pair",
        default="cisco__junos",
        choices=list(SCENARIOS.keys()),
        help="Source__target codec pair (default: cisco__junos)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all available demo scenarios and exit",
    )
    args = parser.parse_args(argv)

    if args.list:
        _list_scenarios()
        return 0

    return _run_scenario(SCENARIOS[args.pair])


if __name__ == "__main__":
    sys.exit(main())
