"""A front port in a management VRF is a front port.

Up to 0.9.0 the IOS-XE and NX-OS parsers took any port in a VRF called
``management`` or ``mgmt`` (and, on IOS-XE, ``Mgmt-vrf``) for the
management port, so a front port came out under the target's name for that
one: ``Ethernet1/1`` as ``mgmt0``, ``GigabitEthernet1/0/1`` as
``Management1/0/1``.  The VRF says where a port's traffic is routed; what
the port is, its name says.  Some of Cisco's names do not: a Catalyst's
management port is ``GigabitEthernet0/0``, a router's
``GigabitEthernet0``, a 2960-X's ``FastEthernet0``, which are front ports
elsewhere, and the VRF tells them apart.

Beside the names: a front port that lands in the VRF a target has for its
own management port, where a page says that no other interface can be in
it or none says that one can, is said in a comment line.
"""
from __future__ import annotations

import re
import time

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalStaticRoute
from netcanon.migration.codecs._management_vrf import routes_by_interface
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

FRONT, MANAGEMENT = "192.0.2.1", "198.51.100.1"


def _nxos(vrf: str, *, mgmt: bool = True, front: str = "Ethernet1/1") -> str:
    return (
        f"!Command: show running-config\nhostname s1\nvrf context {vrf}\n"
        f"interface {front}\n  no switchport\n  vrf member {vrf}\n"
        f"  ip address {FRONT}/24\n  no shutdown\n"
        + (f"interface mgmt0\n  vrf member {vrf}\n  ip address {MANAGEMENT}/24\n" if mgmt else "")
    )


def _iosxe(vrf: str, *, mgmt: bool = True, front: str = "GigabitEthernet1/0/1") -> str:
    return (
        f"hostname s1\n!\nvrf definition {vrf}\n !\n address-family ipv4\n"
        f" exit-address-family\n!\ninterface {front}\n no switchport\n"
        f" vrf forwarding {vrf}\n ip address {FRONT} 255.255.255.0\n!\n"
        + (
            f"interface GigabitEthernet0/0\n vrf forwarding {vrf}\n"
            f" ip address {MANAGEMENT} 255.255.255.0\n!\n" if mgmt else ""
        )
        + "end\n"
    )


def _job(source: str, target: str, text: str, ports: dict | None = None) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=ports or {},
    )


def _tree(codec: str, text: str) -> CanonicalIntent:
    tree = get_codec(codec).parse(text)
    assert isinstance(tree, CanonicalIntent)
    return tree


def _lines(job: MigrationJob) -> list[str]:
    """The comment lines about a management VRF."""
    return [
        line.strip() for line in job.rendered.splitlines()
        if "has for its management port" in line
    ]


# ---------------------------------------------------------------------------
# What the parsers say
# ---------------------------------------------------------------------------

SPELLINGS = (
    "Mgmt-vrf", "mgmt-vrf", "MGMTVRF", "mgmt_vrf", "mgmt", "MGMT", "management",
    "Management", "management-vrf", "Mgmt-intf",
)


@pytest.mark.parametrize("vrf", SPELLINGS)
def test_no_front_port_is_marked(vrf: str) -> None:
    for front in ("GigabitEthernet1/0/1", "GigabitEthernet0/1", "TenGigabitEthernet1/1/1",
                  "GigabitEthernet0/0/0", "Ethernet1/3"):
        port = _tree("cisco_iosxe_cli", _iosxe(vrf, mgmt=False, front=front)).interfaces[0]
        assert (port.name, port.kind, port.vrf) == (front, "", vrf)
    port = _tree("cisco_nxos", _nxos(vrf, mgmt=False)).interfaces[0]
    assert (port.name, port.kind, port.vrf) == ("Ethernet1/1", "", vrf)


@pytest.mark.parametrize("vrf", SPELLINGS)
def test_the_catalysts_management_port_is(vrf: str) -> None:
    ports = {p.name: p.kind for p in _tree("cisco_iosxe_cli", _iosxe(vrf)).interfaces}
    assert ports["GigabitEthernet0/0"] == "mgmt"
    assert ports["GigabitEthernet1/0/1"] == ""


def test_the_case_of_the_name_is_not_asked() -> None:
    text = _iosxe("Mgmt-vrf").replace("GigabitEthernet0/0", "gigabitethernet0/0")
    ports = {p.name.lower(): p.kind for p in _tree("cisco_iosxe_cli", text).interfaces}
    assert ports["gigabitethernet0/0"] == "mgmt"


#: The management ports of other IOS and IOS-XE platforms: a router's, a
#: 2960-X's and a Catalyst 4500's.
OTHERS = ("GigabitEthernet0", "FastEthernet0", "FastEthernet1")
#: The VRFs that Cisco's software makes for the management port.
MADE = ("Mgmt-intf", "Mgmt-vrf", "mgmtVrf")


def _other(name: str, vrf: str, *, front: bool = True) -> str:
    """:func:`_iosxe` with the management port under *name*, or that port
    alone."""
    text = _iosxe(vrf).replace("interface GigabitEthernet0/0\n", f"interface {name}\n")
    if not front:
        start = text.index("interface GigabitEthernet1/0/1\n")
        text = text[:start] + text[text.index(f"interface {name}\n"):]
    return text


@pytest.mark.parametrize("name", OTHERS)
def test_another_name_is_the_management_port_in_a_vrf_made_for_it(name: str) -> None:
    for vrf in (*MADE, "mgmt-INTF"):
        for typed in (name, name.lower()):
            ports = {p.name: p.kind for p in _tree("cisco_iosxe_cli", _other(typed, vrf)).interfaces}
            assert ports == {typed: "mgmt", "GigabitEthernet1/0/1": ""}, (typed, vrf)
    # A VRF of an operator's own, whatever it is called, says nothing of a
    # small router's front port; nor does no VRF.
    for vrf in ("management", "mgmt", "mgmt_vrf", "BLUE", "Mgmt-intf2", "Mgmt"):
        ports = {p.name: p.kind for p in _tree("cisco_iosxe_cli", _other(name, vrf)).interfaces}
        assert ports[name] == "", vrf
    text = _other(name, "Mgmt-vrf").replace(" vrf forwarding Mgmt-vrf\n ip address 198", " ip address 198")
    port = next(p for p in _tree("cisco_iosxe_cli", text).interfaces if p.name == name)
    assert (port.vrf, port.kind) == ("", "")


def test_a_port_beside_these_names_is_a_front_port() -> None:
    for name in ("FastEthernet0/0", "FastEthernet0/1", "GigabitEthernet1", "FastEthernet2",
                 "GigabitEthernet0.10", "TenGigabitEthernet0"):
        port = _tree("cisco_iosxe_cli", _other(name, "Mgmt-intf", front=False)).interfaces[0]
        assert (port.name, port.kind) == (name, ""), name


# ---------------------------------------------------------------------------
# Two ports are two ports
# ---------------------------------------------------------------------------

#: By source and target, typed by hand: the front port's name and the
#: management port's (``None``: the target has no name for it, and it is
#: dropped and said).
NAMES: dict[str, dict[str, tuple[str | None, str | None]]] = {
    "cisco_nxos": {
        "arista_eos": ("Ethernet1", "Management1"),
        "aruba_aoscx": ("1/1/1", "mgmt"),
        "aruba_aoss": (None, "oobm"),
        "cisco_iosxe": ("GigabitEthernet1/1", None),
        "cisco_iosxe_cli": ("GigabitEthernet1/1", None),
        "cisco_iosxr": ("GigabitEthernet0/0/1/1", "MgmtEth0/RP0/CPU0/0"),
        "cisco_nxos": ("Ethernet1/1", "mgmt0"),
        "dell_os10": ("ethernet1/1/1", "mgmt1/1/1"),
        "fortigate_cli": ("port-0-1-1", "mgmt1"),
        "juniper_junos": ("ge-0/1/1", "em0"),
        "mikrotik_routeros": ("ether101", None),
        "opnsense": ("igb1", "opt_mgmt"),
        "vyos": ("eth1", None),
    },
    "cisco_iosxe_cli": {
        "arista_eos": ("Ethernet1", "Management1"),
        "aruba_aoscx": ("1/1/1", "mgmt"),
        "aruba_aoss": ("1/1", "oobm"),
        "cisco_iosxe": ("GigabitEthernet1/0/1", "GigabitEthernet0/0"),
        "cisco_iosxe_cli": ("GigabitEthernet1/0/1", "GigabitEthernet0/0"),
        "cisco_iosxr": ("GigabitEthernet0/1/0/1", "MgmtEth0/RP0/CPU0/0"),
        "cisco_nxos": ("Ethernet1/0/1", "mgmt0"),
        "dell_os10": ("ethernet1/1/1", "mgmt1/1/1"),
        "fortigate_cli": ("port1", "mgmt1"),
        "juniper_junos": ("ge-1/0/1", "em0"),
        "mikrotik_routeros": ("ether1", None),
        "opnsense": ("igb1", "opt_mgmt"),
        "vyos": ("eth1", None),
    },
}
_TEXT = {"cisco_nxos": _nxos, "cisco_iosxe_cli": _iosxe}
_PORTS = {
    "cisco_nxos": ("Ethernet1/1", "mgmt0"),
    "cisco_iosxe_cli": ("GigabitEthernet1/0/1", "GigabitEthernet0/0"),
}
_VRFS = {"cisco_nxos": ("management", "mgmt"), "cisco_iosxe_cli": SPELLINGS}


def _by_address(target: str, job: MigrationJob) -> dict[str, list[str]]:
    """The interfaces of the output by their address."""
    held: dict[str, list[str]] = {}
    for iface in _tree(target, job.rendered).interfaces:
        for addr in iface.ipv4_addresses:
            held.setdefault(addr.ip, []).append(iface.name)
    return held


def test_every_public_codec_is_in_the_table() -> None:
    assert {source: set(named) for source, named in NAMES.items()} == {
        source: set(list_public_codecs()) for source in NAMES
    }


@pytest.mark.parametrize("source, target", [(s, t) for s in NAMES for t in NAMES[s]])
def test_a_front_port_and_the_management_port_are_two(source: str, target: str) -> None:
    front, management = NAMES[source][target]
    for vrf in _VRFS[source]:
        job = _job(source, target, _TEXT[source](vrf))
        what = f"{source} -> {target}, VRF {vrf}"
        assert not job.fused_ports, what
        own = dict(zip(_PORTS[source], (front, management), strict=True))
        for port, name in own.items():
            if name is None:
                # The NETCONF codec keeps the source's name, and says so.
                assert port in (*job.port_drops, *job.untranslated_ports), (what, port)
            else:
                assert job.port_renames.get(port, port) == name, (what, port)
        if target == "aruba_aoss":
            # The parser reads nothing of ``oobm``: its stanza is read.
            stanza = re.search(r"^oobm\n(?: .*\n)+", job.rendered, re.M)
            assert stanza and MANAGEMENT in stanza[0] and FRONT not in stanza[0], what
            continue
        held = _by_address(target, job)
        assert held.get(FRONT, []) == ([front] if front else []), what
        if management and target != "cisco_iosxe":
            assert held.get(MANAGEMENT, []) == [management], what


@pytest.mark.parametrize("name", OTHERS)
@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_the_other_names_get_the_targets_management_port(target: str, name: str) -> None:
    """The translator does not read these names: what says that one is the
    management port is the parser, from its VRF."""
    front, management = NAMES["cisco_iosxe_cli"][target]
    if target in ("cisco_iosxe", "cisco_iosxe_cli"):
        management = name  # the platform's own name stands
    for vrf in MADE:
        job = _job("cisco_iosxe_cli", target, _other(name, vrf))
        assert not job.fused_ports, vrf
        assert job.port_renames.get("GigabitEthernet1/0/1", "GigabitEthernet1/0/1") == front, vrf
        if management is None:
            # No name for a management port: the source's stays, and is said.
            assert job.status.value == "partial", vrf
            assert job.untranslated_ports == [name], vrf
            assert _by_address(target, job).get(MANAGEMENT) == [name], vrf
            continue
        assert job.untranslated_ports == [], vrf
        assert job.port_renames.get(name, name) == management, vrf
        if target == "aruba_aoss":
            stanza = re.search(r"^oobm\n(?: .*\n)+", job.rendered, re.M)
            assert stanza and MANAGEMENT in stanza[0], vrf
        elif target != "cisco_iosxe":
            assert _by_address(target, job).get(MANAGEMENT) == [management], vrf


@pytest.mark.parametrize("name", OTHERS)
def test_with_nothing_else_the_job_is_completed(name: str) -> None:
    """Onto a platform that has a management port and no VRF of its own
    for it, and is a job that lists the port where the VRF is an
    operator's own."""
    for target in ("arista_eos", "cisco_iosxr"):
        job = _job("cisco_iosxe_cli", target, _other(name, "Mgmt-intf", front=False))
        assert (job.status.value, job.untranslated_ports) == ("completed", []), target
        job = _job("cisco_iosxe_cli", target, _other(name, "BLUE", front=False))
        assert (job.status.value, job.untranslated_ports) == ("partial", [name]), target


def test_an_entry_of_the_port_map_comes_first() -> None:
    text = _other("GigabitEthernet0", "Mgmt-intf", front=False)
    job = _job("cisco_iosxe_cli", "arista_eos", text, {"GigabitEthernet0": "Ethernet7"})
    assert _by_address("arista_eos", job) == {MANAGEMENT: ["Ethernet7"]}
    job = _job("cisco_iosxe_cli", "arista_eos", text, {"GigabitEthernet0": None})
    assert MANAGEMENT not in job.rendered


@pytest.mark.parametrize("source", sorted(NAMES))
@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_front_port_alone_takes_no_management_name(source: str, target: str) -> None:
    front, management = NAMES[source][target]
    for vrf in _VRFS[source]:
        job = _job(source, target, _TEXT[source](vrf, mgmt=False))
        port = _PORTS[source][0]
        if front is None:
            assert job.port_drops == [port]
        else:
            assert job.port_renames.get(port, port) == front
        assert "oobm" not in job.rendered
        assert management not in job.port_renames.values()


def test_a_port_map_still_puts_it_there() -> None:
    """What an operator maps to the management port is that port."""
    job = _job(
        "cisco_nxos", "arista_eos", _nxos("management", mgmt=False),
        {"Ethernet1/1": "Management1"},
    )
    assert _by_address("arista_eos", job) == {FRONT: ["Management1"]}


# ---------------------------------------------------------------------------
# The target's own management VRF
# ---------------------------------------------------------------------------

_CLOSED = "no other interface can be in it -- put it in a VRF of another name"
_OPEN = (
    "no page found says whether another interface can be in it -- check that, or put it in "
    "a VRF of another name"
)
#: By target and VRF, typed by hand: whose word it is, and the words.
SAID = {
    ("dell_os10", "management"): ("Dell OS10", f"by Dell's guide {_CLOSED}"),
    ("juniper_junos", "mgmt_junos"): ("Junos", f"by Juniper's guide {_CLOSED}"),
    ("cisco_iosxe_cli", "Mgmt-intf"): (
        "IOS-XE", f"by Cisco's guide to the Catalyst 8400 {_CLOSED}",
    ),
    ("cisco_iosxe_cli", "Mgmt-vrf"): ("IOS-XE", _OPEN),
    ("cisco_nxos", "management"): ("NX-OS", f"by Cisco's guide {_CLOSED}"),
    ("aruba_aoscx", "mgmt"): ("AOS-CX", _OPEN),
}


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_front_port_in_the_targets_own_management_vrf_is_said(target: str) -> None:
    for source, text in _TEXT.items():
        for vrf in (*SPELLINGS, "mgmt_junos", "BLUE"):
            # ``GigabitEthernet0/0`` is the management port in a VRF of a
            # Catalyst's own name alone; in another it is a port as well.
            both = source == "cisco_nxos" or vrf in _VRFS[source]
            job = _job(source, target, text(vrf, mgmt=both))
            platform, words = SAID.get((target, vrf), ("", ""))
            own = get_codec(source).capabilities.vendor_id == get_codec(target).capabilities.vendor_id
            named = NAMES[source][target][0]
            # The Junos lines stand ahead of the instances, in no stanza.
            mark = f"# interface {named} --" if target == "juniper_junos" else "!"
            due = [
                f"{mark} review: VRF {vrf} is the one {platform} has for its management "
                f"port, and {words}"
            ] if words and not own else []
            # One line: the management port beside it has none.
            assert _lines(job) == due, (source, target, vrf)
            assert [w for w in job.warnings if "for its management port" in w] == [
                f"Review: interface {named} -- {line.split('review: ')[1]}." for line in due
            ]
            if due:
                assert job.status.value == "partial"


@pytest.mark.parametrize("target, vrf", sorted(SAID))
def test_the_line_alone_holds_the_job(target: str, vrf: str) -> None:
    source = "cisco_nxos" if target.startswith("cisco_iosxe") else "cisco_iosxe_cli"
    assert _job(source, target, _TEXT[source](vrf, mgmt=False)).status.value == "partial"
    assert _job(source, target, _TEXT[source]("BLUE", mgmt=False)).status.value == "completed"


@pytest.mark.parametrize("target, vrf", sorted(set(SAID) - {("juniper_junos", "mgmt_junos")}))
def test_the_line_is_in_the_stanza_ahead_of_the_vrf(target: str, vrf: str) -> None:
    source = "cisco_nxos" if target.startswith("cisco_iosxe") else "cisco_iosxe_cli"
    lines = [line.strip() for line in _job(source, target, _TEXT[source](vrf)).rendered.splitlines()]
    (place,) = [n for n, line in enumerate(lines) if "has for its management port" in line]
    assert re.fullmatch(rf"(?:ip vrf forwarding|vrf (?:forwarding|member|attach)) {vrf}", lines[place + 1])


def test_an_interface_that_is_no_port_is_said_too() -> None:
    text = _nxos("management", mgmt=False).replace("  no switchport\n", "")
    text = "feature interface-vlan\n" + text.replace("interface Ethernet1/1", "interface loopback5")
    job = _job("cisco_nxos", "dell_os10", text)
    assert len(_lines(job)) == 1
    assert "Review: interface loopback5 -- VRF management" in " ".join(job.warnings)


# ---------------------------------------------------------------------------
# The management port in a VRF that is not the target's own
# ---------------------------------------------------------------------------

_UNKNOWN = (
    "no page found says whether it takes the port in this one -- check that, or put"
)
#: By target, typed by hand: its management port and that port's VRF.
ITS_VRF = {
    "cisco_nxos": ("NX-OS", "mgmt0", "management", ""),
    "dell_os10": ("Dell OS10", "mgmt1/1/1", "management", _UNKNOWN),
    "aruba_aoscx": ("AOS-CX", "mgmt", "mgmt", _UNKNOWN),
}


def _the_port(source: str, vrf: str) -> str:
    """A config whose one interface is the management port, in *vrf*."""
    if source == "cisco_nxos":
        context, member = (f"vrf context {vrf}\n", f"  vrf member {vrf}\n") if vrf else ("", "")
        return f"hostname s1\n{context}interface mgmt0\n{member}  ip address {MANAGEMENT}/24\n"
    if source == "arista_eos":
        instance, line = (f"vrf instance {vrf}\n!\n", f"   vrf {vrf}\n") if vrf else ("", "")
        return (
            f"hostname s1\n!\n{instance}interface Management1\n{line}"
            f"   ip address {MANAGEMENT}/24\n!\n"
        )
    definition, line = (
        (f"vrf definition {vrf}\n !\n address-family ipv4\n exit-address-family\n!\n",
         f" vrf forwarding {vrf}\n") if vrf else ("", "")
    )
    return (
        f"hostname s1\n!\n{definition}interface GigabitEthernet0/0\n{line}"
        f" ip address {MANAGEMENT} 255.255.255.0\n!\nend\n"
    )


def _said_of_the_port(job: MigrationJob) -> list[str]:
    return [line for line in job.rendered.splitlines() if "of its own for the management port" in line]


#: Onto NX-OS such a port moves to ``management``, with a line of its own:
#: test_the_management_port_goes_in_its_own_vrf.py.
@pytest.mark.parametrize("target", sorted(set(ITS_VRF) - {"cisco_nxos"}))
@pytest.mark.parametrize("source, vrf", [
    ("cisco_iosxe_cli", "Mgmt-vrf"), ("cisco_iosxe_cli", "Mgmt-intf"), ("cisco_nxos", "management"),
    ("cisco_nxos", "BLUE"), ("arista_eos", "MGMT"), ("arista_eos", "mgmt"), ("arista_eos", "management"),
])
def test_the_port_in_a_vrf_that_is_not_the_targets_own_is_said(source: str, vrf: str, target: str) -> None:
    platform, port, own, words = ITS_VRF[target]
    job = _job(source, target, _the_port(source, vrf))
    if source == target or vrf == own:
        assert _said_of_the_port(job) == []
        assert job.status.value == "completed"
        return
    said = (
        f"{platform} has a VRF of its own for the management port, {own}, and {words} the "
        f"port and any routes of VRF {vrf} there"
    )
    [line] = _said_of_the_port(job)
    assert line.strip() == f"! review: {said}"
    assert f"Review: interface {port} -- {said}." in job.warnings
    assert job.status.value == "partial"
    lines = [line.strip() for line in job.rendered.splitlines()]
    assert lines[lines.index(line.strip()) + 1].endswith(f" {vrf}")
    assert _by_address(target, job)[MANAGEMENT] == [port]


@pytest.mark.parametrize("target", sorted(ITS_VRF))
@pytest.mark.parametrize("source", ["arista_eos", "cisco_nxos"])
def test_the_port_in_no_vrf_has_no_line(source: str, target: str) -> None:
    job = _job(source, target, _the_port(source, ""))
    assert _said_of_the_port(job) == [] and job.status.value == "completed"


@pytest.mark.parametrize("target, named", [
    ("arista_eos", "Management1"), ("cisco_iosxr", "MgmtEth0/RP0/CPU0/0"),
])
def test_an_operator_names_that_vrf_on_eos_and_ios_xr(target: str, named: str) -> None:
    job = _job("cisco_iosxe_cli", target, _the_port("cisco_iosxe_cli", "Mgmt-vrf"))
    assert _by_address(target, job)[MANAGEMENT] == [named]
    assert _said_of_the_port(job) == [] and job.status.value == "completed"
    assert "review" not in job.rendered


@pytest.mark.parametrize("name", ["GigabitEthernet0/0", "GigabitEthernet0", "FastEthernet0", "FastEthernet1"])
def test_the_vrf_stated_last_says_what_the_port_is(name: str) -> None:
    def kind(*vrfs: str) -> tuple[str, str]:
        lines = "".join(f" vrf forwarding {vrf}\n" for vrf in vrfs)
        [iface] = _tree("cisco_iosxe_cli", f"hostname s1\n!\ninterface {name}\n{lines}!\nend\n").interfaces
        return iface.vrf, iface.kind

    assert kind("Mgmt-intf") == ("Mgmt-intf", "mgmt")
    assert kind("Mgmt-intf", "BLUE") == ("BLUE", "")
    assert kind("BLUE", "Mgmt-intf") == ("Mgmt-intf", "mgmt")
    twice = "".join(f"interface {name}\n vrf forwarding {vrf}\n!\n" for vrf in ("Mgmt-intf", "BLUE"))
    [iface] = _tree("cisco_iosxe_cli", f"hostname s1\n!\n{twice}end\n").interfaces
    assert (iface.vrf, iface.kind) == ("BLUE", "")


# ---------------------------------------------------------------------------
# The routes of Dell's management VRF
# ---------------------------------------------------------------------------


def _with_routes(*routes: str, mgmt: bool = True) -> str:
    return _nxos("management", mgmt=mgmt).replace(
        "vrf context management\n",
        "vrf context management\n" + "".join(f"  ip route {r}\n" for r in routes),
    )


@pytest.mark.parametrize("mgmt", [False, True])
def test_the_route_a_front_port_carries_goes_with_it(mgmt: bool) -> None:
    job = _job("cisco_nxos", "dell_os10", _with_routes("0.0.0.0/0 192.0.2.254", mgmt=mgmt))
    assert "management route 0.0.0.0/0 192.0.2.254" in job.rendered
    (line,) = _lines(job)
    assert line.endswith("a VRF of another name, and its route (0.0.0.0/0) with it")


def test_two_routes_are_two() -> None:
    job = _job("cisco_nxos", "dell_os10", _with_routes(
        "0.0.0.0/0 192.0.2.254", "10.9.0.0/16 192.0.2.253", "10.8.0.0/16 198.51.100.254",
    ))
    (line,) = _lines(job)
    assert line.endswith("a VRF of another name, and its routes (0.0.0.0/0, 10.9.0.0/16) with it")


def test_the_management_ports_route_stays_without_a_word() -> None:
    job = _job("cisco_nxos", "dell_os10", _with_routes("0.0.0.0/0 198.51.100.254"))
    assert "management route 0.0.0.0/0 198.51.100.254" in job.rendered
    (line,) = _lines(job)
    assert line.endswith("a VRF of another name")


def test_no_other_target_names_a_route() -> None:
    """Only Dell writes the routes of that VRF in a form of its own."""
    text = _with_routes("0.0.0.0/0 192.0.2.254").replace("management", "Mgmt-vrf")
    (line,) = _lines(_job("cisco_nxos", "cisco_iosxe_cli", text))
    assert line.endswith("a VRF of another name")


def _tree_of(interfaces: list[tuple[str, str, str, int]]) -> CanonicalIntent:
    return CanonicalIntent.model_validate({"interfaces": [
        {"name": name, "vrf": vrf, "ipv4_addresses": [{"ip": ip, "prefix_length": length}]}
        for name, vrf, ip, length in interfaces
    ]})


def _through(interfaces: list[tuple[str, str, str, int]], gateway: str) -> dict[str, list[str]]:
    return routes_by_interface(
        _tree_of(interfaces).interfaces,
        [CanonicalStaticRoute(destination="0.0.0.0/0", gateway=gateway, vrf="management")],
        lambda name: name == "mgmt0",
    )


def test_whose_route_it_is() -> None:
    wide, narrow = ("p1", "management", "10.0.0.1", 8), ("p2", "management", "10.1.0.1", 24)
    assert _through([wide, narrow], "10.1.0.9") == {"p2": ["0.0.0.0/0"]}
    assert _through([wide, narrow], "10.2.0.9") == {"p1": ["0.0.0.0/0"]}
    assert _through([wide, narrow], "172.16.0.9") == {}
    assert _through([wide, narrow], "2001:db8::9") == {}
    # An interface of another VRF, and one the management port shares.
    assert _through([("p1", "BLUE", "10.0.0.1", 8)], "10.1.0.9") == {}
    assert _through([narrow, ("mgmt0", "management", "10.1.0.2", 24)], "10.1.0.9") == {}
    # Two interfaces on one network: the first one's.
    assert _through([narrow, ("p3", "management", "10.1.0.3", 24)], "10.1.0.9") == {
        "p2": ["0.0.0.0/0"],
    }
    # A /0 and a /32 are networks too.
    assert _through([("p1", "management", "10.0.0.1", 0)], "192.0.2.9") == {"p1": ["0.0.0.0/0"]}
    assert _through([("p1", "management", "10.0.0.1", 32)], "10.0.0.1") == {"p1": ["0.0.0.0/0"]}


def test_many_ports_and_many_routes_are_read_once_each() -> None:
    """Each route asked of each port would be sixteen million questions."""
    ports = [(f"p{n}", "management", f"10.{n >> 8}.{n & 255}.1", 24) for n in range(4000)]
    routes = [
        CanonicalStaticRoute(
            destination=f"172.{16 + (n >> 8)}.{n & 255}.0/24", vrf="management",
            gateway=f"10.{n >> 8}.{n & 255}.9",
        ) for n in range(4000)
    ]
    interfaces = _tree_of(ports).interfaces
    began = time.perf_counter()
    found = routes_by_interface(interfaces, routes, lambda name: False)
    assert len(found) == 4000
    assert time.perf_counter() - began < 2.0


# ---------------------------------------------------------------------------
# Where no line is due
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", [
    "GigabitEthernet0/0", "GigabitEthernet0", "FastEthernet0", "FastEthernet1",
])
@pytest.mark.parametrize("vrf", ["Mgmt-vrf", "Mgmt-intf"])
def test_the_names_of_an_ios_xe_management_port_have_no_line(name: str, vrf: str) -> None:
    text = _nxos(vrf).replace(f"  ip address {FRONT}/24\n", "").replace(
        f"interface Ethernet1/1\n  no switchport\n  vrf member {vrf}\n", "interface Ethernet1/1\n",
    )
    job = _job("cisco_nxos", "cisco_iosxe_cli", text, {"mgmt0": name})
    assert f"interface {name}\n vrf forwarding {vrf}\n" in job.rendered
    assert _lines(job) == []


#: A front port in the platform's own management VRF, as the platform
#: itself writes it.
OWN = {
    "dell_os10": (
        "! Version 10.5.4.0\nhostname s1\n!\nip vrf management\n!\ninterface ethernet1/1/1\n"
        " no shutdown\n no switchport\n ip vrf forwarding management\n ip address 192.0.2.1/24\n!\n"
    ),
    "aruba_aoscx": (
        "!Version ArubaOS-CX FL.10.10.1000\nhostname s1\nvrf mgmt\ninterface 1/1/1\n"
        "    no shutdown\n    vrf attach mgmt\n    ip address 192.0.2.1/24\n"
    ),
    "juniper_junos": (
        "set system host-name s1\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n"
        "set routing-instances mgmt_junos instance-type virtual-router\n"
        "set routing-instances mgmt_junos interface ge-0/0/1.0\n"
    ),
    "cisco_nxos": _nxos("management", mgmt=False),
    "cisco_iosxe_cli": _iosxe("Mgmt-vrf", mgmt=False),
}


@pytest.mark.parametrize("codec", sorted(OWN))
def test_a_config_of_the_platform_itself_has_no_line(codec: str) -> None:
    job = _job(codec, codec, OWN[codec])
    vrfs = {i.vrf for i in _tree(codec, job.rendered).interfaces if i.ipv4_addresses}
    assert vrfs <= {vrf for target, vrf in SAID if target == codec} and vrfs
    assert _lines(job) == []


def test_every_platform_with_such_a_vrf_is_asked_of_itself() -> None:
    assert {target for target, _vrf in SAID} == set(OWN)


def test_two_stanzas_of_one_port_are_one_line() -> None:
    """One record of the tree; and one line where the tree has two records
    of the name, as from a parser that makes a record of each stanza."""
    text = _iosxe("mgmt_junos", mgmt=False).replace("end\n", (
        "interface GigabitEthernet1/0/1\n vrf forwarding mgmt_junos\n"
        " ip address 203.0.113.1 255.255.255.0 secondary\n!\nend\n"
    ))
    assert len(_lines(_job("cisco_iosxe_cli", "juniper_junos", text))) == 1
    tree = _tree("cisco_iosxe_cli", text)
    (port,) = [iface for iface in tree.interfaces if iface.vrf]
    tree.interfaces.append(port.model_copy(deep=True))
    rendered = get_codec("juniper_junos").render(tree)
    assert rendered.count("VRF mgmt_junos is the one Junos has for its management port") == 1


def test_each_junos_line_names_its_interface() -> None:
    text = _iosxe("mgmt_junos", mgmt=False).replace("end\n", (
        "interface Vlan20\n vrf forwarding mgmt_junos\n"
        " ip address 203.0.113.1 255.255.255.0\n!\nend\n"
    ))
    words = "VRF mgmt_junos is the one Junos has for its management port, and by"
    assert [line.split(" Juniper's ")[0] for line in _lines(
        _job("cisco_iosxe_cli", "juniper_junos", text)
    )] == [
        f"# interface ge-1/0/1 -- review: {words}", f"# interface irb.20 -- review: {words}",
    ]


def test_a_route_of_another_table_is_not_named() -> None:
    text = _with_routes("0.0.0.0/0 192.0.2.254", mgmt=False) + "ip route 10.7.0.0/16 192.0.2.253\n"
    job = _job("cisco_nxos", "dell_os10", text)
    assert "ip route 10.7.0.0/16 192.0.2.253" in job.rendered
    (line,) = _lines(job)
    assert line.endswith("and its route (0.0.0.0/0) with it")
