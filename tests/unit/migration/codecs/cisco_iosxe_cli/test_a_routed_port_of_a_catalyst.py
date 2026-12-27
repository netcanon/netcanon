"""``no switchport`` in an IOS-XE output.

A Catalyst's ports are switched until the config says ``no switchport``,
and a router's ports do not have the line.  Up to 0.8.2 no output had
it, so an address on a port of a Catalyst did nothing, in a job that
said nothing.  Each case here is read from the text of the output.
"""

from __future__ import annotations

import pytest

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.device_models import (
    Deployment,
    MemberSpec,
    compile_deployment,
    inventory_from_profile,
    load_model_families_dir,
)
from netcanon.migration.target_profiles import (
    TargetPort,
    TargetProfile,
    load_profiles_dir,
)
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    run_plan_with_models,
)

REGISTRY = load_model_families_dir(LIBRARY_DIR / "model_families")
PROFILES = load_profiles_dir(LIBRARY_DIR / "target_profiles")
VENDOR = "cisco_iosxe"
CLI = "cisco_iosxe_cli"
LINE = "no switchport"
P1, P2, P3 = (f"GigabitEthernet1/0/{n}" for n in (1, 2, 3))
V4 = "ip address 192.0.2.1 255.255.255.0"

#: A declared device with no port of the role ``mgmt``.  None today.  A
#: device goes here only where Cisco says it has no management port: the
#: role is what keeps the line off that port.
NO_MANAGEMENT_PORT: frozenset[str] = frozenset()


def _family(model: str):
    return compile_deployment(
        Deployment(vendor=VENDOR, members=[MemberSpec(model=model)]), REGISTRY,
    )


def _devices() -> dict[str, object]:
    """Every IOS-XE device a request can declare, by its name."""
    devices = {
        key.rpartition("/")[2]: _family(key.rpartition("/")[2])
        for key in REGISTRY.model_keys(VENDOR)
    }
    devices |= {
        f"profile {key}": inventory_from_profile(profile)
        for key, profile in PROFILES.items() if profile.vendor == VENDOR
    }
    return devices


def _config(*stanzas: tuple[str, tuple[str, ...]]) -> str:
    return "hostname s1\n!\n" + "".join(
        f"interface {name}\n" + "".join(f" {line}\n" for line in lines) + "!\n"
        for name, lines in stanzas
    )


def _stanzas(output: str) -> dict[str, list[str]]:
    """The lines of each interface of an output, by its name.  A name
    with two stanzas fails: no case here has one."""
    found: dict[str, list[str]] = {}
    name = ""
    for line in output.splitlines():
        if line.startswith("interface "):
            name = line.removeprefix("interface ")
            assert name not in found, name
            found[name] = []
        elif name and line.startswith(" "):
            found[name].append(line.strip())
        else:
            name = ""
    return found


def _declared(text: str, model: str = "C9300-24T", ports: dict | None = None,
              source: str = "C9300-24T", target=None):
    return run_plan_with_models(
        get_codec(CLI), get_codec(CLI), text, _family(source),
        target or _family(model), port_rename_map=ports or {},
    )


def _undeclared(text: str, source: str = "cisco_nxos", ports: dict | None = None):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(CLI), text, port_rename_map=ports or {},
    )


def _notices(job) -> list[str]:
    return [w for w in job.warnings if "On a Catalyst switch" in w]


# ---------------------------------------------------------------------------
# 1. The target device is declared
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_devices()))
def test_every_device_tells_its_management_port(name):
    ports = _devices()[name].ports
    assert ports, name
    management = [port.name for port in ports if port.role == "mgmt"]
    if name in NO_MANAGEMENT_PORT:
        assert not management
        return
    assert management, f"{name} has no port of the role mgmt"
    # And no port of another role has the name of one.
    assert not {
        port.name for port in ports if port.role != "mgmt"
    } & {"GigabitEthernet0/0", "FastEthernet0", "TenGigabitEthernet0/1"}


@pytest.mark.parametrize("lines", [
    (V4,),
    ("ip address dhcp",),
    ("ipv6 address 2001:db8::1/64",),
], ids=["v4", "dhcp", "v6"])
def test_a_port_with_an_address(lines):
    """The source does not say ``no switchport``: a router's config."""
    found = _stanzas(_declared(_config((P1, lines), (P2, ()))).rendered)
    assert found[P1].count(LINE) == 1
    assert found[P1][0] == LINE, "ahead of the address"
    assert LINE not in found[P2]


def test_the_line_is_ahead_of_the_vrf():
    text = "vrf definition RED\n address-family ipv4\n!\n" + _config(
        (P1, ("description up", "vrf forwarding RED", V4)),
    )
    found = _stanzas(_declared(text).rendered)[P1]
    assert found.index(LINE) < found.index("vrf forwarding RED")


def test_the_port_under_a_sub_interface():
    unit = (f"{P1}.100", ("encapsulation dot1Q 100", V4))
    for text in (_config(unit), _config((P1, ()), unit)):
        output = _declared(text).rendered
        found = _stanzas(output)
        assert found[P1] == [LINE]
        assert LINE not in found[f"{P1}.100"]
        assert output.index(f"interface {P1}\n") < output.index(f"interface {P1}.100")


def test_a_port_map_reaches_the_port_under_a_sub_interface():
    text = _config((f"{P1}.100", ("encapsulation dot1Q 100", V4)))
    found = _stanzas(_declared(text, ports={P1: P3}).rendered)
    assert found[P3] == [LINE]
    assert P1 not in found


def test_a_port_channel_and_its_members():
    text = _config(
        ("Port-channel5", (V4,)),
        ("Port-channel6", ("switchport mode trunk",)),
        (P1, ("channel-group 5 mode active",)),
        (P2, ("channel-group 6 mode active",)),
    )
    found = _stanzas(_declared(text).rendered)
    assert LINE in found["Port-channel5"]
    assert found[P1].index(LINE) < found[P1].index("channel-group 5 mode active")
    assert LINE not in found["Port-channel6"]
    assert LINE not in found[P2]


def test_the_management_port_never_has_it():
    text = _config(("GigabitEthernet0/0", ("vrf forwarding Mgmt-vrf", V4)), (P1, ()))
    found = _stanzas(_declared(text).rendered)
    assert V4 in found["GigabitEthernet0/0"]
    assert LINE not in found["GigabitEthernet0/0"]


def test_nor_where_a_port_map_puts_another_port_on_its_name():
    text = _config((P1, (LINE, V4)), (P2, ()))
    found = _stanzas(_declared(text, ports={P1: "GigabitEthernet0/0"}).rendered)
    assert V4 in found["GigabitEthernet0/0"]
    assert LINE not in found["GigabitEthernet0/0"]


def test_what_is_no_port_never_has_it():
    text = _config(
        ("Loopback0", ("ip address 192.0.2.9 255.255.255.255",)),
        ("Vlan10", (V4,)),
        ("Tunnel1", ("ip address 198.51.100.1 255.255.255.0",)),
    )
    found = _stanzas(_declared(text).rendered)
    assert set(found) == {"Loopback0", "Vlan10", "Tunnel1"}
    assert not any(LINE in lines for lines in found.values())


def test_a_switched_port_keeps_its_mode():
    text = _config(
        (P1, ("switchport mode trunk",)),
        (f"{P1}.100", ("encapsulation dot1Q 100", V4)),
    )
    job = _declared(text)
    found = _stanzas(job.rendered)
    assert LINE not in found[P1]
    assert any(line.startswith("! review:") for line in found[f"{P1}.100"])
    assert job.status.value == "partial"


def test_a_port_the_source_says_is_routed():
    """With no address: it is in no VLAN."""
    found = _stanzas(_declared(_config((P1, (LINE,)), (P2, ()))).rendered)
    assert found[P1] == [LINE]
    assert LINE not in found[P2]


@pytest.mark.parametrize("model", [
    "WS-C2960S-24TD-L", "WS-C2960X-24TD-L", "WS-C2960X-24TS-LL",
])
def test_a_model_that_routes_on_vlan_interfaces_only_is_said(model):
    job = _declared(_config((P1, (V4,)), (P2, ())), model)
    found = _stanzas(job.rendered)
    assert LINE not in job.rendered.replace(f"`{LINE}`", "")
    assert V4 in found[P1]
    said = [line for line in found[P1] if line.startswith("! review:")]
    assert len(said) == 1
    assert "VLAN interfaces only" in said[0]
    assert job.status.value == "partial"
    assert not any(line.startswith("!") for line in found[P2])


def test_the_2960_xr_has_routed_ports():
    found = _stanzas(_declared(_config((P1, (V4,))), "WS-C2960XR-24TD-I").rendered)
    assert LINE in found[P1]


@pytest.mark.parametrize("name", sorted(_devices()))
def test_every_shipped_device_is_known_as_a_catalyst(name):
    """A device whose name the pattern misses would have a comment at
    the top instead of its lines."""
    device = _devices()[name]
    first = next(port.name for port in device.ports if port.role != "mgmt")
    job = _declared(_config((P1, (V4,))), target=device, ports={P1: first})
    stanza = _stanzas(job.rendered)[first]
    assert V4 in stanza
    has_it = LINE in stanza
    is_said = any(
        line.startswith("! review:") and "VLAN interfaces only" in line
        for line in stanza
    )
    assert has_it != is_said, stanza
    assert not _notices(job)


def _own_profile(model: str):
    """A profile of an operator's own, under a name of their choosing."""
    return inventory_from_profile(TargetProfile(
        vendor=VENDOR, model=model,
        ports=[
            *(TargetPort(id=f"GigabitEthernet1/0/{n}", kind="physical") for n in (1, 2, 3)),
            TargetPort(id="GigabitEthernet0/0", kind="mgmt"),
        ],
    ))


@pytest.mark.parametrize("model", ["Catalyst 9300", "C1000-24T", "IE-3300", "ISR4331"])
class TestADeclaredDeviceOfAModelThatIsNotKnown:
    def test_the_output_says_which_ports_need_it_on_a_catalyst(self, model):
        job = _declared(
            _config((P1, (V4,)), (P2, ())), target=_own_profile(model),
        )
        assert not any(LINE in lines for lines in _stanzas(job.rendered).values())
        [notice] = _notices(job)
        assert job.rendered.count(f"! {notice}\n") == 1
        assert P1 in notice
        assert P2 not in notice
        assert "not known here as a Catalyst" in notice
        # It is declared: that is no way out here.
        assert "Declare the target device" not in notice
        plain = _declared(
            _config((P1, ()), (P2, ())), target=_own_profile(model),
        )
        assert job.status == plain.status, "it holds nothing"

    def test_what_the_source_says_stays_and_is_not_named(self, model):
        text = _config(
            (P1, (LINE, V4)),
            (P2, ("ip address 198.51.100.1 255.255.255.0",)),
        )
        job = _declared(text, target=_own_profile(model))
        found = _stanzas(job.rendered)
        assert LINE in found[P1]
        assert LINE not in found[P2]
        [notice] = _notices(job)
        assert P1 not in notice
        assert P2 in notice

    def test_the_management_port_is_not_named(self, model):
        text = _config(
            ("GigabitEthernet0/0", ("vrf forwarding Mgmt-vrf", V4)), (P1, ()),
        )
        job = _declared(text, target=_own_profile(model))
        assert V4 in _stanzas(job.rendered)["GigabitEthernet0/0"]
        assert not _notices(job)


def test_a_switch_stacked_with_a_known_one_has_the_line():
    other = "GigabitEthernet2/0/1"
    tree = get_codec(CLI).parse(_config((P1, (V4,)), (other, (V4,))))
    tree._ports_of_target = {P1.lower(): "C9300-24T", other.lower(): "a second one"}
    found = _stanzas(get_codec(CLI).render(tree))
    assert LINE in found[P1]
    assert LINE in found[other]


def test_another_vendors_config_onto_a_declared_catalyst():
    model = REGISTRY.model_keys("cisco_nxos")[0].rpartition("/")[2]
    source = compile_deployment(
        Deployment(vendor="cisco_nxos", members=[MemberSpec(model=model)]), REGISTRY,
    )
    first = next(port.name for port in source.ports if port.role == "access")
    job = run_plan_with_models(
        get_codec("cisco_nxos"), get_codec(CLI),
        f"hostname s1\ninterface {first}\n  no switchport\n  ip address 192.0.2.1/24\n",
        source, _family("C9300-24T"),
    )
    assert LINE in _stanzas(job.rendered)[P1]
    assert not _notices(job)


# ---------------------------------------------------------------------------
# 2. The source is IOS-XE, and no device is declared
# ---------------------------------------------------------------------------


def test_each_port_keeps_what_the_source_said_of_it():
    text = _config(
        (P1, (LINE, V4)),
        (P2, ("ip address 198.51.100.1 255.255.255.0",)),
        (P3, (LINE,)),
        ("Port-channel5", (LINE, "ip address 203.0.113.1 255.255.255.0")),
        ("GigabitEthernet1/0/4", (LINE, "channel-group 5 mode active")),
    )
    job = _undeclared(text, CLI)
    found = _stanzas(job.rendered)
    assert found[P1][0] == LINE
    assert LINE not in found[P2]
    assert found[P3] == [LINE]
    assert LINE in found["Port-channel5"]
    assert LINE in found["GigabitEthernet1/0/4"]
    assert not _notices(job)


def test_a_routers_config_stays_as_it_is():
    text = _config(
        ("GigabitEthernet1", (V4,)),
        ("GigabitEthernet2.100", ("encapsulation dot1Q 100", "ip address 198.51.100.1 255.255.255.0")),
    )
    job = _undeclared(text, CLI)
    assert LINE not in job.rendered
    assert "interface GigabitEthernet2\n" not in job.rendered
    assert not _notices(job)


def test_the_note_follows_a_port_map_and_not_onto_the_management_port():
    text = _config((P1, (LINE, V4)), (P2, ()))
    assert LINE in _stanzas(_undeclared(text, CLI, {P1: P3}).rendered)[P3]
    found = _stanzas(_undeclared(text, CLI, {P1: "GigabitEthernet0/0"}).rendered)
    assert V4 in found["GigabitEthernet0/0"]
    assert LINE not in found["GigabitEthernet0/0"]


def test_a_switch_whose_ports_have_two_numbers():
    """``GigabitEthernet0/0`` is a port like any other there."""
    text = _config(("GigabitEthernet0/0", (LINE, V4)), ("GigabitEthernet0/1", ()))
    assert LINE in _stanzas(_undeclared(text, CLI).rendered)["GigabitEthernet0/0"]


# ---------------------------------------------------------------------------
# 3. Nothing says what the target is
# ---------------------------------------------------------------------------

_ROUTED = "hostname s1\ninterface Ethernet1/1\n  no switchport\n  ip address 192.0.2.1/24\n"
_SWITCHED = "hostname s1\ninterface Ethernet1/1\n  switchport access vlan 1\n"


def test_the_output_says_it_once_and_the_job_is_not_held():
    job = _undeclared(_ROUTED)
    assert not any(LINE in lines for lines in _stanzas(job.rendered).values())
    [notice] = _notices(job)
    assert job.rendered.count(f"! {notice}\n") == 1
    assert job.rendered.index(notice) < job.rendered.index("\ninterface ")
    # The better way out comes first.
    assert notice.index("Declare the target device") < notice.index("or on a Catalyst write")
    assert job.status.value == "completed"


def test_the_port_that_only_its_sub_interface_names():
    job = _undeclared(
        "hostname s1\ninterface Ethernet1/1.100\n  encapsulation dot1q 100\n"
        "  ip address 192.0.2.1/24\n",
    )
    [notice] = _notices(job)
    assert ".100" not in notice
    # No stanza is made for it: a router needs none.
    assert all("." in name for name in _stanzas(job.rendered))


@pytest.mark.parametrize("text", [
    _SWITCHED,
    "hostname s1\ninterface Vlan10\n  ip address 192.0.2.1/24\n",
    "hostname s1\ninterface loopback0\n  ip address 192.0.2.1/32\n",
], ids=["switched", "vlan", "loopback"])
def test_no_such_port_no_comment(text):
    job = _undeclared(text)
    assert "Catalyst" not in job.rendered
    assert not _notices(job)


def test_many_ports_are_a_few_names_and_a_count():
    text = "hostname s1\n" + "".join(
        f"interface Ethernet1/{n}\n  no switchport\n  ip address 10.0.{n}.1/24\n"
        for n in range(1, 41)
    )
    [notice] = _notices(_undeclared(text))
    assert " more." in notice
    assert len(notice) < 700


def test_the_note_of_the_device_is_in_no_answer_of_the_api():
    tree = get_codec(CLI).parse(_config((P1, (V4,))))
    tree._ports_of_target = {P1.lower(): "C9300-24T"}
    assert "C9300" not in tree.model_dump_json()
