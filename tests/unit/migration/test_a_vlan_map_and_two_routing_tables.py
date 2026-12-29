"""A VLAN map that makes two VLANs one, whose interfaces are in different
routing tables, does not join their networks.

``{20: 30}`` puts the ports of VLAN 20 in VLAN 30, and a VLAN has one
interface.  Where the two interfaces are in one routing table, the one of
VLAN 30 gets the addresses of both.  Where they are not, it got them too:
the network of a VRF came out in the global table, or the other way round,
in a job that said ``completed``.  The interface of the VLAN that is moved
is left out now, with what names it, and the job is ``partial``.

And what a merge in ONE routing table cannot keep of what the hosts of the
VLAN use -- a virtual gateway, an address, being in service or not -- holds
the job too.

The outputs are read as text here, for an address or a network that must
be in one or must not; what each source states is typed by hand.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_RED, _GLOBAL = "VRF RED", "the global table"


def _iosxe(of_20: str = "", of_30: str = "", tail: str = "", a: str = "", b: str = "") -> str:
    a = a or " ip address 192.0.2.1 255.255.255.0\n"
    b = b or " ip address 198.51.100.1 255.255.255.0\n"
    return (
        "hostname r1\n!\nvrf definition RED\n address-family ipv4\n!\nvlan 20\n!\nvlan 30\n!\n"
        "interface GigabitEthernet1/0/1\n switchport mode access\n switchport access vlan 20\n!\n"
        f"interface Vlan20\n{of_20}{a}!\ninterface Vlan30\n{of_30}{b}!\n{tail}end\n"
    )


def _sources(red: int) -> dict[str, str]:
    """VLAN 20 has 192.0.2.1/24 and VLAN 30 has 198.51.100.1/24; the
    interface of VLAN *red* is in VRF RED, in each grammar."""
    vrf = {vid: vid == red for vid in (20, 30)}

    def ios(vid: int) -> str:
        return " vrf forwarding RED\n" * vrf[vid]

    def one(form: str, member: str) -> str:
        return "".join(
            form.format(vid=vid, ip=ip, member=(member if vrf[vid] else ""))
            for vid, ip in ((20, "192.0.2.1"), (30, "198.51.100.1"))
        )

    return {
        "cisco_iosxe_cli": _iosxe(ios(20), ios(30)),
        "arista_eos": (
            "hostname r1\n!\nvlan 20,30\n!\nvrf instance RED\n!\n"
            + one("interface Vlan{vid}\n{member}   ip address {ip}/24\n!\n", "   vrf RED\n")
            + "ip routing\nip routing vrf RED\n!\nend\n"
        ),
        "cisco_nxos": (
            "hostname r1\nfeature interface-vlan\nvlan 1,20,30\nvrf context RED\n"
            + one("interface Vlan{vid}\n{member}  no shutdown\n  ip address {ip}/24\n", "  vrf member RED\n")
        ),
        "aruba_aoscx": (
            "hostname r1\nvrf RED\nvlan 1,20,30\n"
            + one("interface vlan {vid}\n{member}    ip address {ip}/24\n", "    vrf attach RED\n")
        ),
        "juniper_junos": (
            "set vlans a vlan-id 20\nset vlans a l3-interface irb.20\n"
            "set vlans b vlan-id 30\nset vlans b l3-interface irb.30\n"
            + one("set interfaces irb unit {vid} family inet address {ip}/24\n", "")
            + "set routing-instances RED instance-type virtual-router\n"
            + f"set routing-instances RED interface irb.{red}\n"
        ),
    }


_SOURCES = ("arista_eos", "aruba_aoscx", "cisco_iosxe_cli", "cisco_nxos", "juniper_junos")

#: Targets whose output has no interface of a VLAN for the port translator
#: to name: both are gone before the VLAN map is applied, and the job is
#: ``partial`` for their names.
_NO_VLAN_INTERFACE = frozenset({"cisco_iosxr", "vyos"})
_TARGETS = tuple(sorted(set(list_public_codecs()) - _NO_VLAN_INTERFACE))


def _run(source: str, target: str, text: str, vlans: dict[int, int | None]) -> MigrationJob:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={}, vlan_rename_map=vlans,
    )
    assert job.rendered, job.error
    return job


def _has(job: MigrationJob, address: str) -> bool:
    """Whether a line of the output states *address*, comments left out."""
    return any(
        re.search(rf"(?<![\d.]){re.escape(address)}(?![\d.])", line)
        for line in job.rendered.splitlines()
        if not line.lstrip().startswith(("!", "#", ";", "/*", "<!--"))
    )


def _rows(job: MigrationJob) -> list[str]:
    """The rows of the VLAN map (``vlan 20->30: ...``).  FortiOS and
    OPNsense have one of their own for the port a VLAN was put on."""
    return [row for row in job.dropped_tier3_sections if re.match(r"vlan \d", row)]


@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("source", _SOURCES)
@pytest.mark.parametrize("red", [20, 30])
def test_the_two_networks_are_not_joined(source: str, target: str, red: int) -> None:
    text = _sources(red)[source]
    before = _run(source, target, text, {})
    assert _has(before, "192.0.2.1")
    assert _has(before, "198.51.100.1")

    job = _run(source, target, text, {20: 30})
    assert not _has(job, "192.0.2.1")
    assert _has(job, "198.51.100.1")
    assert job.status == MigrationJobStatus.partial
    assert "1 interface(s) are left out" in job.error
    left, stays = (_RED, _GLOBAL) if red == 20 else (_GLOBAL, _RED)
    (row,) = _rows(job)
    assert re.fullmatch(
        rf"vlan 20->30: \S.* \({left}\) is left out with its addresses -- VLAN 30 has one "
        rf"interface, \S.* \({stays}\), and the two are in different routing tables; the "
        rf"ports of VLAN 20 are in VLAN 30 now, and the gateway they had in {left} is gone; "
        rf"the job is partial for this",
        row,
    )
    assert "192.0.2.1" not in row


@pytest.mark.parametrize("described", [20, 30])
@pytest.mark.parametrize("target", _TARGETS)
def test_an_interface_that_is_an_address_alone_is_one(target: str, described: int) -> None:
    """An ``irb`` unit with an address and nothing else is on its VLAN's
    record when a Junos config is read, and the other one here is an
    interface: joined, the address of the first was in no line."""
    text = (
        "set vlans a vlan-id 20\nset vlans a l3-interface irb.20\n"
        "set vlans b vlan-id 30\nset vlans b l3-interface irb.30\n"
        "set interfaces irb unit 20 family inet address 192.0.2.1/24\n"
        "set interfaces irb unit 30 family inet address 198.51.100.1/24\n"
        f"set interfaces irb unit {described} description users\n"
    )
    job = _run("juniper_junos", target, text, {20: 30})
    assert not _rows(job)
    assert _has(job, "192.0.2.1") == (target != "opnsense")
    assert _has(job, "198.51.100.1")


def _irb(families: dict[int, str], tail: str = "") -> str:
    """VLANs 20 and 30, each with the addresses of its *families* ("4",
    "6") and no other line."""
    of = {
        20: {"4": "inet address 192.0.2.1/24", "6": "inet6 address 2001:db8:20::1/64"},
        30: {"4": "inet address 198.51.100.1/24", "6": "inet6 address 2001:db8:30::1/64"},
    }
    return (
        "set vlans a vlan-id 20\nset vlans a l3-interface irb.20\n"
        "set vlans b vlan-id 30\nset vlans b l3-interface irb.30\n"
        + "".join(
            f"set interfaces irb unit {vid} family {of[vid][family]}\n"
            for vid, has in families.items() for family in has
        )
        + tail
    )


@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("families", ["4", "6", "46"])
@pytest.mark.parametrize("red", [20, 30])
def test_an_address_alone_in_a_vrf_is_not_joined(target: str, families: str, red: int) -> None:
    """The interface made for an address that is all its VLAN has is in no
    VRF: the one the source lists in RED is an interface of its own, with
    its table, and the two are not joined."""
    text = _irb({20: families, 30: families}, (
        "set routing-instances RED instance-type virtual-router\n"
        f"set routing-instances RED interface irb.{red}\n"
    ))
    job = _run("juniper_junos", target, text, {20: 30})
    for family, gone, stays in (
        ("4", "192.0.2.1", "198.51.100.1"), ("6", "2001:db8:20::1", "2001:db8:30::1"),
    ):
        assert not _has(job, gone)
        assert _has(job, stays) == (family in families)
    assert len(_rows(job)) == 1
    assert job.status is MigrationJobStatus.partial
    if target in _SOURCES:
        read = get_codec(target).parse(job.rendered)
        assert [
            i.vrf for i in read.interfaces if i.ipv4_addresses or i.ipv6_addresses
        ] in ([["RED"]] if red == 30 else [[""], []])


@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("of_20, of_30", [("6", "6"), ("46", "46"), ("6", "4"), ("4", "6")])
@pytest.mark.parametrize("described", [None, 20, 30])
def test_every_address_of_both_families_is_in_the_output(
    target: str, of_20: str, of_30: str, described: int | None,
) -> None:
    tail = f"set interfaces irb unit {described} description users\n" if described else ""
    job = _run("juniper_junos", target, _irb({20: of_20, 30: of_30}, tail), {20: 30})
    assert not _rows(job)
    for family, version, moved, stays in (
        ("4", "ipv4", "192.0.2.1", "198.51.100.1"),
        ("6", "ipv6", "2001:db8:20::1", "2001:db8:30::1"),
    ):
        assert _has(job, stays) == (family in of_30)
        if target == "opnsense" and family in of_20 and family in of_30:
            # One address of a family for an interface: the validation
            # report says the other is lost, and holds the job.
            assert not _has(job, moved)
            assert job.status is MigrationJobStatus.partial
            assert f"/interfaces/interface/{version}/address/secondary-ip" in {
                path.path for path in job.validation.unsupported_paths
            }
        else:
            assert _has(job, moved) == (family in of_20)


@pytest.mark.parametrize("described", [20, 30])
def test_one_made_for_the_merge_has_a_name_of_the_target(described: int) -> None:
    """IOS XR has no name for a VLAN's interface, and an entry of the port
    map gave one here: no ``Vlan<N>`` is in the output beside it."""
    text = (
        "set vlans a vlan-id 20\nset vlans a l3-interface irb.20\n"
        "set vlans b vlan-id 30\nset vlans b l3-interface irb.30\n"
        "set interfaces irb unit 20 family inet address 192.0.2.1/24\n"
        "set interfaces irb unit 30 family inet address 198.51.100.1/24\n"
        f"set interfaces irb unit {described} description users\n"
    )
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("cisco_iosxr"), text,
        port_rename_map={f"irb.{described}": "BVI20"}, vlan_rename_map={20: 30},
    )
    assert re.findall(r"(?m)^interface (.*)$", job.rendered or "") == ["BVI20"]
    assert _has(job, "192.0.2.1")
    assert _has(job, "198.51.100.1")


@pytest.mark.parametrize("target", sorted(_NO_VLAN_INTERFACE))
def test_where_neither_is_in_the_output_the_job_is_partial_for_that(target: str) -> None:
    for vlans in ({}, {20: 30}):
        job = _run("cisco_iosxe_cli", target, _sources(20)["cisco_iosxe_cli"], vlans)
        assert not _has(job, "192.0.2.1")
        assert not _has(job, "198.51.100.1")
        assert job.status == MigrationJobStatus.partial


@pytest.mark.parametrize("vrf", ["", " vrf forwarding RED\n"], ids=["global", "one VRF"])
@pytest.mark.parametrize("target", _TARGETS)
def test_two_in_one_routing_table_are_joined(target: str, vrf: str) -> None:
    job = _run("cisco_iosxe_cli", target, _iosxe(vrf, vrf), {20: 30})
    assert not _rows(job)
    # OPNsense has one address for an interface, and the validation
    # report says which records that loses.
    assert _has(job, "192.0.2.1") == (target != "opnsense")
    assert _has(job, "198.51.100.1")


@pytest.mark.parametrize("vlans", [{20: 30, 30: 20}, {20: 30, 30: 40}, {20: 40}], ids=[
    "swap", "chain", "rename",
])
def test_a_map_that_makes_no_two_one_leaves_nothing_out(vlans: dict[int, int | None]) -> None:
    job = _run("cisco_iosxe_cli", "cisco_iosxe_cli", _sources(20)["cisco_iosxe_cli"], vlans)
    assert job.status == MigrationJobStatus.completed, job.error
    assert not _rows(job)
    stanzas = dict(re.findall(r"^interface Vlan(\d+)\n((?: .*\n)*)", job.rendered, re.MULTILINE))
    for old, address in ((20, "192.0.2.1"), (30, "198.51.100.1")):
        of = stanzas[str(vlans.get(old, old))]
        assert f"ip address {address} " in of
        assert ("vrf forwarding RED" in of) == (old == 20)


def test_two_moved_onto_a_vlan_of_no_interface() -> None:
    """The first stays, and the one in another routing table is left out."""
    job = _run("cisco_iosxe_cli", "arista_eos", _sources(20)["cisco_iosxe_cli"], {20: 50, 30: 50})
    assert _has(job, "192.0.2.1")
    assert not _has(job, "198.51.100.1")
    (row,) = _rows(job)
    assert row.startswith("vlan 30->50: Vlan30 (the global table) is left out")


def test_one_address_in_both_tables_stays_once() -> None:
    """Two routing tables can use one address, and VLAN 30 keeps its own.
    AOS-S writes it from the VLAN, which holds what its interface has."""
    a = " ip address 192.0.2.1 255.255.255.0\n"
    text = _iosxe(" vrf forwarding RED\n", a=a, b=a)
    for target in ("aruba_aoss", "cisco_iosxe_cli"):
        job = _run("cisco_iosxe_cli", target, text, {20: 30})
        assert len(_rows(job)) == 1
        assert job.rendered.count("ip address 192.0.2.1") == 1


# --- what named the interface left out ---------------------------------------


_TAIL = (
    "ip route vrf RED 203.0.113.0 255.255.255.0 Vlan20 192.0.2.9\n"
    "ip route vrf RED 203.0.114.0 255.255.255.0 192.0.2.9\n"
    "ip route 203.0.115.0 255.255.255.0 198.51.100.9\n"
    "ip route 203.0.116.0 255.255.255.0 192.0.2.9\n!\n"
)


@pytest.mark.parametrize("target", ["arista_eos", "aruba_aoscx", "cisco_iosxe_cli", "cisco_nxos", "dell_os10"])
def test_its_routes_go_or_are_said(target: str) -> None:
    """One out of the interface goes with it.  One by a next hop on its
    network is not removed, since the next hop may be reached another
    way, and is said; one of another routing table is no route of it."""
    text = _iosxe(" vrf forwarding RED\n", tail=_TAIL)
    assert _has(_run("cisco_iosxe_cli", target, text, {}), "203.0.113.0")
    job = _run("cisco_iosxe_cli", target, text, {20: 30})
    assert not re.search(r"203\.0\.113\.", job.rendered)
    for kept in ("203.0.114.", "203.0.115.", "203.0.116."):
        assert kept in job.rendered
    said = [w for w in job.warnings if "static route(s)" in w and w.startswith("vlan_rename")]
    assert sorted(said) == [
        "vlan_rename: 1 static route(s) are not removed, though their next hop was on the "
        "network of an interface left out and no other interface is on it: "
        "203.0.114.0/24 (VRF RED, next hop 192.0.2.9)",
        "vlan_rename: 1 static route(s) that named a dropped interface were removed with it: 203.0.113.0/24",
    ]


def test_a_next_hop_another_interface_reaches_is_not_said() -> None:
    more = "interface Vlan40\n vrf forwarding RED\n ip address 192.0.2.2 255.255.255.0\n!\n"
    job = _run("cisco_iosxe_cli", "arista_eos", _iosxe(" vrf forwarding RED\n", tail=more + _TAIL), {20: 30})
    assert not [w for w in job.warnings if "are not removed" in w]


def test_many_routes_are_counted() -> None:
    tail = "".join(f"ip route vrf RED 203.0.{n}.0 255.255.255.0 192.0.2.9\n" for n in range(20))
    job = _run("cisco_iosxe_cli", "arista_eos", _iosxe(" vrf forwarding RED\n", tail=tail), {20: 30})
    (said,) = [w for w in job.warnings if "are not removed" in w]
    assert "20 static route(s)" in said
    assert said.endswith(" and 12 more")


def test_its_dhcp_pool_goes_with_it() -> None:
    pool = "ip dhcp pool P\n vrf RED\n network 192.0.2.0 255.255.255.0\n default-router 192.0.2.1\n!\n"
    job = _run("cisco_iosxe_cli", "cisco_iosxe_cli", _iosxe(" vrf forwarding RED\n", tail=pool), {20: 30})
    assert "ip dhcp pool" not in job.rendered
    assert (
        "vlan_rename: 1 DHCP pool(s) bound to a dropped interface were removed with it: 192.0.2.0/24"
    ) in job.warnings


# --- a merge in one routing table --------------------------------------------


_A, _B = " ip address 192.0.2.1 255.255.255.0\n", " ip address 198.51.100.1 255.255.255.0\n"
_DHCP = " ip address dhcp\n"


@pytest.mark.parametrize(("a", "b", "lost"), [
    (_A + " vrrp 5 ip 192.0.2.7\n", _B + " vrrp 5 ip 198.51.100.7\n", "VRRP group 5"),
    (_A + " shutdown\n", _B, "that it is shut down"),
    (_A, _B + " shutdown\n", "that it is up"),
    (_DHCP, _B, "its address from DHCP"),
    (_A, _DHCP, "its IPv4 addresses, since the other has its address from DHCP"),
], ids=["virtual gateway", "shut down", "up", "DHCP", "beside DHCP"])
@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "arista_eos", "aruba_aoscx"])
def test_what_its_hosts_lose_holds_the_job(target: str, a: str, b: str, lost: str) -> None:
    job = _run("cisco_iosxe_cli", target, _iosxe(a=a, b=b), {20: 30})
    assert job.status == MigrationJobStatus.partial
    assert "1 interface(s) that the VLAN map merged into another did not keep all they had" in job.error
    (row,) = _rows(job)
    assert re.fullmatch(
        rf"vlan 20->30: \S.* is merged into \S.*, and this is lost: {re.escape(lost)}; "
        rf"the job is partial for this",
        row,
    )
    if a == _A and b == _DHCP:
        # An interface asks for its address or states it, not both.
        assert not _has(job, "192.0.2.1")


@pytest.mark.parametrize(("a", "b", "said"), [
    (_A + " mtu 1400\n", _B, "MTU 1400"),
    (_A + " description one\n", _B + " description two\n", "the description"),
    (" no ip address\n shutdown\n", _B, "that it is shut down"),
    (_A + " vrrp 5 ip 192.0.2.7\n", _B + " vrrp 6 ip 198.51.100.7\n", ""),
    (_DHCP, " no ip address\n", ""),
], ids=["mtu", "description", "shut down with no address", "another group", "DHCP and nothing"])
def test_what_its_hosts_keep_does_not(a: str, b: str, said: str) -> None:
    job = _run("cisco_iosxe_cli", "cisco_iosxe_cli", _iosxe(a=a, b=b), {20: 30})
    assert job.status == MigrationJobStatus.completed, job.error
    assert not _rows(job)
    (merged,) = [w for w in job.warnings if "merged into existing" in w]
    assert merged == (
        "vlan_rename: SVI 'Vlan20' merged into existing 'Vlan30' (VLAN 20->30 rename)"
        + (f"; not carried over from it: {said}" if said else "")
    )
    assert ("ip address dhcp" in job.rendered) == (a == _DHCP)


def test_an_address_not_taken_is_off_the_vlan_too() -> None:
    """AOS-S writes a VLAN's address from the VLAN."""
    job = _run("cisco_iosxe_cli", "aruba_aoss", _iosxe(a=_A, b=_DHCP), {20: 30})
    assert "ip address dhcp-bootp" in job.rendered
    assert not _has(job, "192.0.2.1")
