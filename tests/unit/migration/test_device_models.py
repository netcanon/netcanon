"""Device models — schema, compiler, loader and the legacy-profile reader.

These tests run on a small synthetic family defined in this file, so
they pin the BEHAVIOUR of :mod:`netcanon.migration.device_models`
without depending on any shipped model data.  The shipped families are
checked against real captures in ``test_device_models_shipped.py``.
"""

from __future__ import annotations

import copy
import inspect
import logging
from pathlib import Path

import pytest
import yaml

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration import device_models as dm
from netcanon.migration.codecs.arista_eos.port_names import fixed_switch_port_name
from netcanon.migration.codecs.aruba_aoscx.port_names import vsf_switch_port_name
from netcanon.migration.codecs.aruba_aoss.port_names import physical_port_name
from netcanon.migration.codecs.cisco_iosxe_cli.port_names import (
    CATALYST_PORT_TYPES,
    catalyst_port_name,
)
from netcanon.migration.codecs.cisco_iosxr.port_names import (
    classify_port_name as classify_iosxr_port_name,
)
from netcanon.migration.codecs.cisco_iosxr.port_names import iosxr_port_name
from netcanon.migration.codecs.cisco_nxos.port_names import nexus_port_name
from netcanon.migration.codecs.dell_os10.port_names import (
    classify_port_name as classify_os10_port_name,
)
from netcanon.migration.codecs.dell_os10.port_names import os10_port_name
from netcanon.migration.codecs.fortigate_cli.port_names import (
    classify_port_name as classify_fortigate_port_name,
)
from netcanon.migration.codecs.fortigate_cli.port_names import fortigate_panel_port_name
from netcanon.migration.codecs.juniper_junos.port_names import (
    classify_port_name as classify_junos_port_name,
)
from netcanon.migration.codecs.juniper_junos.port_names import ex_qfx_port_name
from netcanon.migration.codecs.mikrotik_routeros.port_names import (
    classify_port_name as classify_routeros_port_name,
)
from netcanon.migration.codecs.mikrotik_routeros.port_names import (
    is_factory_port_name as is_routeros_factory_name,
)
from netcanon.migration.codecs.mikrotik_routeros.port_names import routeros_port_name
from netcanon.migration.device_models import (
    SPEED_RANK,
    Deployment,
    DeploymentError,
    DeviceModelLoadError,
    DeviceModelRegistry,
    FamilyDef,
    Grade,
    Inventory,
    MemberSpec,
    NamingRuleSpec,
    check_family,
    compile_deployment,
    inventory_from_profile,
    load_family_file,
    load_model_families_dir,
    weakest_grade,
)
from netcanon.migration.target_profiles import TargetProfile, load_profiles_dir
from netcanon.models.port_inventory import (
    MAX_DECLARED_BAYS,
    MAX_DECLARED_NAME,
    MAX_DEPLOYMENT_MEMBERS,
    DeploymentSpec,
)

pytestmark = pytest.mark.unit


# A made-up family in the AOS-S grammar.  None of this is a claim
# about real hardware.  "Testbox" has a fixed-panel model (TB-8), a
# model with a module bay (TB-4M), a standalone and a stacked mode,
# and ONE capture: a TB-4M with a MOD4, stacked, as member 1.
FAMILY_YAML = """
schema: 1
vendor: aruba_aoss
family: Testbox
display_name: "Testbox"
naming: aoss
default_mode: standalone
modes:
  standalone:
    label: "standalone"
    naming: {grade: vendor-doc, ref: "Testbox guide"}
    bay_naming:
      grade: inferred
      ref: "Testbox guide, by analogy"
      caveat: "Standalone module port names are unverified."
  stacked:
    label: "stacked"
    member_ids: [1, 4]
    naming: {grade: vendor-doc, ref: "Testbox stacking guide"}
    caveat: "Stack links carry no configuration."
modules:
  MOD4:
    description: "4-port uplink module"
    inventory: {grade: vendor-doc, ref: "MOD4 sheet"}
    ports:
      - {role: uplink, count: 4, speed: 10gig, cage: sfp+}
  MOD1:
    description: "1-port uplink module"
    caveat: "Breakout is not modelled."
    inventory:
      grade: inferred
      ref: "a reseller listing"
      caveat: "MOD1 port count is from a listing."
    ports:
      - {role: uplink, count: 1, speed: 40gig, cage: qsfp+}
models:
  TB-8:
    skus: [TB008A, TB008B]
    display_name: "Testbox 8 (TB008A)"
    panel: {grade: vendor-doc, ref: "TB-8 sheet"}
    ports:
      - {role: access, count: 8, speed: gig, cage: rj45, poe: true, notes: "PoE+"}
      - {role: uplink, count: 2, speed: 10gig, cage: sfp+}
  TB-4M:
    skus: [TB004M]
    display_name: "Testbox 4M (TB004M)"
    panel: {grade: vendor-doc, ref: "TB-4M sheet"}
    ports:
      - {role: access, count: 4, speed: gig}
    bays:
      A: {accepts: [MOD4, MOD1]}
captures:
  - fixture: tests/fixtures/real/x.cfg
    marker: "testbox 4m"
    mode: stacked
    members: [{model: TB-4M, id: 1, modules: {A: MOD4}}]
"""

#: The synthetic claim, as the trust table lists a shipped one.
TESTBOX_CLAIM = (
    "aruba_aoss/Testbox", "tests/fixtures/real/x.cfg", "stacked",
    (("TB-4M", 1, (("A", "MOD4"),)),),
)

OTHER_FAMILY_YAML = """
schema: 1
vendor: aruba_aoss
family: Otherbox
naming: aoss
default_mode: only
modes:
  only: {label: "only", naming: {grade: vendor-doc}}
models:
  OB-2:
    panel: {grade: vendor-doc}
    ports:
      - {role: access, count: 2}
"""


def _data(text: str = FAMILY_YAML) -> dict:
    return yaml.safe_load(text)


def _family(data: dict | str = FAMILY_YAML) -> FamilyDef:
    raw = copy.deepcopy(data) if isinstance(data, dict) else _data(data)
    for section, field in (("models", "model"), ("modules", "sku")):
        for key, entry in (raw.get(section) or {}).items():
            entry.setdefault(field, key)
    return FamilyDef(**raw)


@pytest.fixture(autouse=True)
def _the_testbox_claim_is_proven(monkeypatch: pytest.MonkeyPatch) -> None:
    """A capture claim grants its grade only when it is one the
    shipped-data test re-proves (``PROVEN_CAPTURE_CLAIMS``).  These
    tests are about what a proven claim grants, so the synthetic one
    is listed; ``TestUnprovenClaims`` takes it out again."""
    monkeypatch.setattr(
        dm, "PROVEN_CAPTURE_CLAIMS", dm.PROVEN_CAPTURE_CLAIMS | {TESTBOX_CLAIM},
    )


@pytest.fixture(autouse=True)
def _the_loader_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are the loader's own, and look
    ``dm.load_model_families`` up when they run.  An app a test starts
    is given a copy of one read of the shipped families under that
    name (``_shipped_loads_read_once`` in ``tests/conftest.py``), and a
    test of the loader given the copy reads nothing: the loader is
    what the name wraps."""
    monkeypatch.setattr(
        dm, "load_model_families", inspect.unwrap(dm.load_model_families),
    )


@pytest.fixture()
def registry() -> DeviceModelRegistry:
    return DeviceModelRegistry([_family(), _family(OTHER_FAMILY_YAML)])


def _compile(
    registry: DeviceModelRegistry, mode: str | None, *members: dict,
) -> Inventory:
    return compile_deployment(
        Deployment(
            vendor="aruba_aoss", mode=mode,
            members=[MemberSpec(**m) for m in members],
        ),
        registry,
    )


# ---------------------------------------------------------------------------
# The AOS-S naming rule
# ---------------------------------------------------------------------------


class TestAossPhysicalPortName:
    @pytest.mark.parametrize(
        ("member", "slot", "port", "expected"),
        [
            (None, "", 24, "24"),       # standalone fixed port
            (None, "A", 1, "A1"),       # standalone module port
            (1, "", 24, "1/24"),        # stacked fixed port
            (1, "A", 1, "1/A1"),        # stacked module port
            (2, "b", 8, "2/B8"),        # slot letter is upper-cased
        ],
    )
    def test_the_four_shapes(self, member, slot, port, expected):
        assert physical_port_name(member=member, slot=slot, port=port) == expected

    @pytest.mark.parametrize(
        ("member", "slot", "port", "expected"),
        [
            # HPE's own printed examples, none of them member 1:
            (3, "", 10, "3/10"),    # Basic Operation Guide 16.06, stacking chapter
            (2, "", 24, "2/24"),    # Management and Configuration Guide, VSF naming
            (3, "", 25, "3/25"),    # MCG VSF example, a lone commander numbered 3
            # 2930M stack, Advanced Traffic Management Guide 16.11 p.291:
            (3, "A", 1, "3/A1"),
            (5, "A", 4, "5/A4"),
        ],
    )
    def test_the_vendors_printed_examples(self, member, slot, port, expected):
        assert physical_port_name(member=member, slot=slot, port=port) == expected

    def test_an_absent_member_is_not_member_one(self):
        """The whole reason the mode is an input: ``24`` and ``1/24``
        are different names for the same port in different states."""
        assert physical_port_name(member=None, slot="", port=24) != (
            physical_port_name(member=1, slot="", port=24)
        )

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"member": None, "slot": "", "port": 0},
            {"member": 0, "slot": "", "port": 1},
            {"member": None, "slot": "AB", "port": 1},
            {"member": None, "slot": "1", "port": 1},
            # A letter, but not an ASCII one: its upper case is "SS".
            {"member": None, "slot": "\u00df", "port": 1},
        ],
    )
    def test_out_of_grammar_inputs_are_refused(self, kwargs):
        with pytest.raises(ValueError):
            physical_port_name(**kwargs)


# ---------------------------------------------------------------------------
# The Catalyst naming rule
# ---------------------------------------------------------------------------


class TestCatalystPortName:
    @pytest.mark.parametrize(
        ("port_type", "member", "module", "port", "printed"),
        [
            # Cisco IOS XE 17.12 Interface and Hardware Components
            # Configuration Guide (Catalyst 9300), Interface
            # Configuration Mode: "GigabitEthernet1/0/1", and an uplink
            # module's "GigabitEthernet1/1/1 through GigabitEthernet1/1/4
            # or TenGigabitEthernet1/1/1 through TenGigabitEthernet1/1/4".
            ("GigabitEthernet", 1, 0, 1, "GigabitEthernet1/0/1"),
            ("GigabitEthernet", 1, 1, 4, "GigabitEthernet1/1/4"),
            ("TenGigabitEthernet", 1, 1, 1, "TenGigabitEthernet1/1/1"),
            # Cisco IOS XE 17.12 Layer 2 Configuration Guide (Catalyst
            # 9300), Configuring EtherChannels, as typed there, none of
            # them switch 1: "interface range gigabitethernet2/0/1 -2",
            # "... gigabitethernet2/0/4 -5", "interface
            # gigabitethernet3/0/3".
            ("GigabitEthernet", 2, 0, 1, "gigabitethernet2/0/1"),
            ("GigabitEthernet", 2, 0, 5, "gigabitethernet2/0/5"),
            ("GigabitEthernet", 3, 0, 3, "gigabitethernet3/0/3"),
        ],
    )
    def test_the_vendors_printed_examples(self, port_type, member, module, port, printed):
        name = catalyst_port_name(
            port_type=port_type, member=member, module=module, port=port,
        )
        assert name.lower() == printed.lower()
        assert name.startswith(port_type)

    def test_the_switch_number_is_never_absent(self):
        """A switch in no stack is switch 1, and says so in every
        name; there is no member-less form to fall back to."""
        with pytest.raises(TypeError):
            catalyst_port_name(port_type="GigabitEthernet", module=0, port=1)  # type: ignore[call-arg]

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"port_type": "GigabitEthernet", "member": 0, "module": 0, "port": 1},
            {"port_type": "GigabitEthernet", "member": 1, "module": -1, "port": 1},
            {"port_type": "GigabitEthernet", "member": 1, "module": 0, "port": 0},
            # The internal app-hosting interface is not a port.
            {"port_type": "AppGigabitEthernet", "member": 1, "module": 0, "port": 1},
            # The word as the device prints it, and no other spelling.
            {"port_type": "gigabitethernet", "member": 1, "module": 0, "port": 1},
            {"port_type": "Gi", "member": 1, "module": 0, "port": 1},
            {"port_type": "TwentyFiveGigabitEthernet", "member": 1, "module": 1, "port": 1},
        ],
    )
    def test_out_of_grammar_inputs_are_refused(self, kwargs):
        with pytest.raises(ValueError):
            catalyst_port_name(**kwargs)

    def test_the_types_are_the_ones_the_rule_accepts(self):
        assert dm._naming_rules()["catalyst"].prefixes == CATALYST_PORT_TYPES


class TestAoscxPortName:
    @pytest.mark.parametrize(
        ("member", "port", "printed"),
        [
            # HPE AOS-CX 10.18 VSF Guide (6200, 6300), Identifying switch
            # ports and interfaces: "the logical interface 1/1/4 in
            # software is associated with physical port 4 on member 1".
            (1, 4, "1/1/4"),
            # The same guide's "One Virtual Device" running-config, of
            # member 2: "link 1 2/1/25", "interface 2/1/1"; and of
            # member 1, "link 1 1/1/26".
            (2, 25, "2/1/25"),
            (2, 1, "2/1/1"),
            (1, 26, "1/1/26"),
        ],
    )
    def test_the_vendors_printed_examples(self, member, port, printed):
        assert vsf_switch_port_name(member=member, port=port) == printed

    @pytest.mark.parametrize(("member", "port"), [(0, 1), (1, 0), (-1, 1)])
    def test_out_of_grammar_inputs_are_refused(self, member, port):
        with pytest.raises(ValueError):
            vsf_switch_port_name(member=member, port=port)

    def test_the_rule_names_a_port_by_its_member(self):
        group = dm.PortGroup(role="uplink", count=4)
        request = dm.PortNameRequest(mode="vsf", member_id=2, slot="", index0=24, group=group)
        assert dm._naming_rules()["aoscx"].render(request) == "2/1/25"

    def test_a_switch_that_is_alone_is_member_1_and_says_so(self):
        """"If the switch is not a member of a VSF stack, then member
        is 1": no mode names a port without its member."""
        group = dm.PortGroup(role="access", count=1)
        request = dm.PortNameRequest(mode="vsf", member_id=None, slot="", index0=0, group=group)
        with pytest.raises(ValueError, match="member number"):
            dm._naming_rules()["aoscx"].render(request)

    def test_a_bay_is_a_slot_these_switches_do_not_have(self):
        group = dm.PortGroup(role="uplink", count=1)
        request = dm.PortNameRequest(mode="vsf", member_id=1, slot="A", index0=0, group=group)
        with pytest.raises(ValueError, match="no slot but 1"):
            dm._naming_rules()["aoscx"].render(request)

    def test_the_management_interface_is_not_a_members(self):
        rule = dm._naming_rules()["aoscx"]
        assert rule.roles == frozenset({"access", "uplink"})
        assert "`mgmt`" in rule.why_not


# ---------------------------------------------------------------------------
# The EOS naming rule
# ---------------------------------------------------------------------------


def _eos_request(index0: int, *, multi_lane: bool, member_id=None, slot="") -> dm.PortNameRequest:
    group = dm.PortGroup(role="uplink", count=1, multi_lane=multi_lane)
    return dm.PortNameRequest(
        mode="standalone", member_id=member_id, slot=slot, index0=index0, group=group,
    )


class TestEosPortName:
    @pytest.mark.parametrize(
        ("port", "multi_lane", "printed"),
        [
            # Arista EOS User Manual, Ethernet Ports, Referencing
            # Multi-lane Ports: a single-lane port of a fixed switch is
            # "Ethernet <port #>".
            (3, False, "Ethernet3"),
            # Arista 7050X Q&A, the 40GbE example on a 7050QX-32: "use
            # the following command on lane 1 of the physical port",
            # `interface ethernet 3/1`, prompt `config-if-Et3/1`.
            (3, True, "Ethernet3/1"),
        ],
    )
    def test_the_vendors_printed_examples(self, port, multi_lane, printed):
        assert fixed_switch_port_name(port=port, multi_lane=multi_lane) == printed

    @pytest.mark.parametrize("port", [0, -1])
    def test_a_port_number_counts_from_1(self, port):
        with pytest.raises(ValueError, match="counts from 1"):
            fixed_switch_port_name(port=port, multi_lane=False)

    def test_the_rule_names_a_multi_lane_port_by_its_first_lane(self):
        rule = dm._naming_rules()["eos"]
        assert rule.render(_eos_request(48, multi_lane=True)) == "Ethernet49/1"
        assert rule.render(_eos_request(32, multi_lane=False)) == "Ethernet33"

    def test_a_fixed_switch_names_no_member(self):
        """Two switches of an MLAG pair are two devices; a mode that
        gives a member a number is not one of theirs."""
        with pytest.raises(ValueError, match="without a member number"):
            dm._naming_rules()["eos"].render(_eos_request(0, multi_lane=False, member_id=1))

    def test_a_bay_is_a_module_these_switches_do_not_have(self):
        with pytest.raises(ValueError, match="has no module"):
            dm._naming_rules()["eos"].render(_eos_request(0, multi_lane=False, slot="A"))

    def test_the_management_interface_is_not_a_numbered_port(self):
        rule = dm._naming_rules()["eos"]
        assert rule.roles == frozenset({"access", "uplink"})
        assert "`Management1`" in rule.why_not

    def test_only_the_eos_and_routeros_rules_name_lanes(self):
        """A RouterOS QSFP port is named by its first lane as well
        (``qsfp28-1-1``)."""
        assert {name for name, rule in dm._naming_rules().items() if rule.lanes} == {
            "eos", "routeros",
        }

    def test_a_rule_that_names_no_lane_refuses_a_multi_lane_group(self):
        """An AOS-S name has no lane in it, so a group that says its
        ports are named by lane is a mistake in the file, not a port."""
        data = _data()
        data["models"]["TB-8"]["ports"][1]["multi_lane"] = True
        with pytest.raises(ValueError, match="puts no lane in a name"):
            _family(data)

    def test_multi_lane_is_a_yes_or_a_no(self):
        with pytest.raises(ValueError):
            dm.PortGroup(role="uplink", count=1, multi_lane="yes")


# ---------------------------------------------------------------------------
# The NX-OS naming rule
# ---------------------------------------------------------------------------


def _nxos_request(index0: int, *, slot="", member_id=None) -> dm.PortNameRequest:
    group = dm.PortGroup(role="uplink", count=1)
    return dm.PortNameRequest(
        mode="standalone", member_id=member_id, slot=slot, index0=index0, group=group,
    )


class TestNxosPortName:
    @pytest.mark.parametrize(
        ("module", "port", "printed"),
        [
            # Cisco Nexus 9000 Series NX-OS Interfaces Configuration
            # Guide, Release 9.3(x), Configuring Basic Interface
            # Parameters: an Ethernet port is `ethernet slot/port`, and
            # the port speed groups of a 937xPX/TX are 1/49-54.
            (1, 49, "Ethernet1/49"),
            # The same guide, Release 7.x, Example: Configuring QSA on
            # Cisco Nexus 9396PX switch: `interface ethernet 2/7`, a port
            # of the uplink module.
            (2, 7, "Ethernet2/7"),
        ],
    )
    def test_the_vendors_printed_examples(self, module, port, printed):
        assert nexus_port_name(module=module, port=port) == printed

    @pytest.mark.parametrize(("module", "port"), [(0, 1), (1, 0), (-1, 1), (1, -1)])
    def test_module_and_port_count_from_1(self, module, port):
        with pytest.raises(ValueError, match="counts from 1"):
            nexus_port_name(module=module, port=port)

    def test_the_panel_is_module_1_and_a_bay_its_number(self):
        rule = dm._naming_rules()["nxos"]
        assert rule.render(_nxos_request(48)) == "Ethernet1/49"
        assert rule.render(_nxos_request(6, slot="2")) == "Ethernet2/7"

    # chr(0xFF12) is a full-width 2: a digit to `str.isdigit`, and not
    # one NX-OS prints.
    @pytest.mark.parametrize("slot", ["1", "0", "A", "02x", chr(0xFF12)])
    def test_a_bay_is_numbered_from_2(self, slot):
        """Module 1 is the switch's own panel: a bay named 1 would give
        two ports one name."""
        with pytest.raises(ValueError, match="numbered from 2"):
            dm._naming_rules()["nxos"].render(_nxos_request(0, slot=slot))

    def test_a_fixed_switch_names_no_member(self):
        """Two switches of a vPC pair are two devices; a mode that gives
        a member a number is not one of theirs."""
        with pytest.raises(ValueError, match="without a member number"):
            dm._naming_rules()["nxos"].render(_nxos_request(0, member_id=1))

    def test_the_management_interface_is_not_a_numbered_port(self):
        rule = dm._naming_rules()["nxos"]
        assert rule.roles == frozenset({"access", "uplink"})
        assert "`mgmt0`" in rule.why_not


# ---------------------------------------------------------------------------
# The Junos naming rule
# ---------------------------------------------------------------------------


def _junos_request(
    index0: int, *, prefix="xe", slot="", member_id: int | None = 0,
) -> dm.PortNameRequest:
    group = dm.PortGroup(role="uplink", count=1, prefix=prefix)
    return dm.PortNameRequest(
        mode="virtual-chassis", member_id=member_id, slot=slot, index0=index0, group=group,
    )


class TestJunosPortName:
    @pytest.mark.parametrize(
        ("media", "fpc", "pic", "port", "printed"),
        [
            # Juniper, Example: Configuring Aggregated Ethernet
            # High-Speed Uplinks Between an EX4200 Virtual Chassis Access
            # Switch and an EX4200 Virtual Chassis Distribution Switch
            # (Junos OS 13.1): the uplinks of member 1, PIC 1.
            ("xe", 1, 1, 0, "xe-1/1/0"),
            # Juniper, Virtual Chassis User Guide for Switches
            # (2026-09-21): "if the switch was previously member 1, its
            # interfaces are named ge-1/0/0 and so on".
            ("ge", 1, 0, 0, "ge-1/0/0"),
            # Juniper, EX2300 Switch Hardware Guide (2025-08-12): uplink
            # ports "listed as ge-0/1/0 to ge-0/1/3 and xe-0/1/0 to
            # xe-0/1/3".
            ("xe", 0, 1, 0, "xe-0/1/0"),
            # Juniper, EX3400 Switch Hardware Guide (2026-01-09): the four
            # uplink ports "listed as ge-0/2/0 through ge-0/2/3 and
            # xe-0/2/0 through xe-0/2/3".
            ("xe", 0, 2, 3, "xe-0/2/3"),
            # Juniper, EX4400 Switch Hardware Guide (2026-07-22): the
            # EX4400-24P's factory default names the extension module's
            # ports et-0/2/0 to et-0/2/3.
            ("et", 0, 2, 0, "et-0/2/0"),
            # Juniper, Interfaces User Guide for Switches (2026-06-21):
            # the EX4400's multigigabit ports, mge-0/0/0 on.
            ("mge", 0, 0, 0, "mge-0/0/0"),
            # The same guide, Table 34: port 48 of an EX4650-48Y at 40G
            # or 100G is et-0/0/48.
            ("et", 0, 0, 48, "et-0/0/48"),
            # Juniper, Understanding Interface Naming Conventions on EX
            # Series Switches (Junos OS 13.2): ge-0/0/10.0, whose unit
            # is not part of the port's name.
            ("ge", 0, 0, 10, "ge-0/0/10"),
            # Juniper, EX4300 Switch Hardware Guide (2025-08-12): the
            # EX4300-32F's SFP+ uplink ports are "numbered 32 through
            # 35" in the CLI.
            ("xe", 0, 0, 32, "xe-0/0/32"),
        ],
    )
    def test_the_vendors_printed_examples(self, media, fpc, pic, port, printed):
        assert ex_qfx_port_name(media=media, fpc=fpc, pic=pic, port=port) == printed
        # And the codec reads it back as the same member, PIC and port.
        identity = classify_junos_port_name(printed)
        assert (identity.kind, identity.stack, identity.module, identity.port) == (
            "physical", fpc, pic, port,
        )

    @pytest.mark.parametrize("media", ["xle", "fte", "vcp", "Xe", "ae", ""])
    def test_only_a_port_prefix_names_a_port(self, media):
        """`xle` and `fte` are names of a switch in a QFabric system,
        which no family here models, a VCP is not a network interface,
        and `ae` is an aggregate: none is a port of these inventories."""
        with pytest.raises(ValueError, match="is not the prefix"):
            ex_qfx_port_name(media=media, fpc=0, pic=0, port=0)

    @pytest.mark.parametrize("fpc", [-1, 10])
    def test_the_fpc_is_a_member_id(self, fpc):
        with pytest.raises(ValueError, match="0 to 9"):
            ex_qfx_port_name(media="ge", fpc=fpc, pic=0, port=0)

    @pytest.mark.parametrize("pic", [-1, 3])
    def test_a_switch_has_three_pics(self, pic):
        with pytest.raises(ValueError, match="PICs 0, 1 and 2"):
            ex_qfx_port_name(media="ge", fpc=0, pic=pic, port=0)

    def test_a_port_counts_from_0(self):
        with pytest.raises(ValueError, match="counts from 0"):
            ex_qfx_port_name(media="ge", fpc=0, pic=0, port=-1)

    def test_the_panel_is_pic_0_and_a_bay_its_pic(self):
        rule = dm._naming_rules()["junos"]
        assert rule.render(_junos_request(10, prefix="ge")) == "ge-0/0/10"
        assert rule.render(_junos_request(3, slot="2")) == "xe-0/2/3"
        assert rule.render(_junos_request(0, slot="1", prefix="et")) == "et-0/1/0"

    def test_the_fpc_is_the_member_id(self):
        """A member that is not the first, and a switch alone that kept
        the id it had in a Virtual Chassis."""
        rule = dm._naming_rules()["junos"]
        assert rule.render(_junos_request(0, member_id=1)) == "xe-1/0/0"
        assert rule.render(_junos_request(3, slot="2", member_id=3)) == "xe-3/2/3"
        with pytest.raises(ValueError, match="0 to 9"):
            rule.render(_junos_request(0, member_id=10))

    def test_a_name_always_carries_the_fpc(self):
        with pytest.raises(ValueError, match="always carries the FPC"):
            dm._naming_rules()["junos"].render(_junos_request(0, member_id=None))

    # chr(0xFF12) is a full-width 2: a digit to `str.isdigit`, and not
    # one Junos prints.  PIC 0 is the panel's own ports, which state no
    # slot.
    @pytest.mark.parametrize("slot", ["0", "A", "02x", "-1", chr(0xFF12)])
    def test_a_bay_is_pic_1_or_2(self, slot):
        with pytest.raises(ValueError, match="is not PIC 1 or 2"):
            dm._naming_rules()["junos"].render(_junos_request(0, slot=slot))

    def test_a_pic_past_2_is_refused(self):
        with pytest.raises(ValueError, match="PICs 0, 1 and 2"):
            dm._naming_rules()["junos"].render(_junos_request(0, slot="3"))

    def test_the_management_interface_is_not_a_numbered_port(self):
        rule = dm._naming_rules()["junos"]
        assert rule.roles == frozenset({"access", "uplink"})
        assert "`me0`" in rule.why_not and "`em0`" in rule.why_not
        assert rule.prefixes == frozenset({"ge", "mge", "xe", "et"})


# ---------------------------------------------------------------------------
# The OS10 naming rule
# ---------------------------------------------------------------------------


def _os10_request(index0: int, *, slot="", member_id=None) -> dm.PortNameRequest:
    group = dm.PortGroup(role="uplink", count=1)
    return dm.PortNameRequest(
        mode="standalone", member_id=member_id, slot=slot, index0=index0, group=group,
    )


#: A made-up family in the OS10 grammar, whose ports 3 and 4 are off, as
#: an S4148's 27 and 28 are in its default profile.  None of this is a
#: claim about real hardware.
GAPBOX_YAML = """
schema: 1
vendor: dell_os10
family: Gapbox
naming: os10
default_mode: standalone
modes:
  standalone: {label: "standalone", naming: {grade: vendor-doc}}
models:
  GB-6:
    panel: {grade: vendor-doc}
    ports:
      - {role: access, count: 2}
      - {role: uplink, count: 2, skip: 2}
      - {role: access, count: 2}
"""


class TestOs10PortName:
    @pytest.mark.parametrize(
        ("port", "printed"),
        [
            # Dell SmartFabric OS10 User Guide, Release 10.5.6,
            # Interfaces, the auto-negotiation notes: `show
            # configuration` prints `interface ethernet1/1/50`.
            (50, "ethernet1/1/50"),
            # The same guide, Sample Multi-hop FSB configuration:
            # `interface ethernet1/1/33`.
            (33, "ethernet1/1/33"),
            # The same guide, QoS VXLAN examples, QoS configurations:
            # `show running-configuration interface ethernet 1/1/25`
            # prints `interface ethernet1/1/25`.
            (25, "ethernet1/1/25"),
        ],
    )
    def test_the_vendors_printed_examples(self, port, printed):
        assert os10_port_name(port=port) == printed
        # And the codec reads it back as node 1, slot 1 and the port.
        identity = classify_os10_port_name(printed)
        assert (identity.kind, identity.stack, identity.module, identity.port) == (
            "physical", 1, 1, port,
        )

    @pytest.mark.parametrize("port", [0, -1])
    def test_a_port_counts_from_1(self, port):
        with pytest.raises(ValueError, match="counts from 1"):
            os10_port_name(port=port)

    def test_the_rule_names_a_port_by_its_number(self):
        rule = dm._naming_rules()["os10"]
        assert rule.render(_os10_request(0)) == "ethernet1/1/1"
        assert rule.render(_os10_request(49)) == "ethernet1/1/50"

    @pytest.mark.parametrize("member_id", [1, 2])
    def test_a_switch_names_no_member(self, member_id):
        """OS10 has no stacking: the switches of a VLT pair are two
        devices, each node 1, so a member number -- the first or any
        other -- is refused rather than dropped from the name."""
        with pytest.raises(ValueError, match="without a member number"):
            dm._naming_rules()["os10"].render(_os10_request(0, member_id=member_id))

    def test_a_mode_that_numbers_members_fails_at_load(self):
        data = _data(GAPBOX_YAML)
        data["modes"]["standalone"]["member_ids"] = [1, 2]
        with pytest.raises(DeviceModelLoadError, match="without a member number"):
            DeviceModelRegistry([_family(data)])

    @pytest.mark.parametrize("slot", ["1", "2"])
    def test_a_fixed_switch_has_no_bay(self, slot):
        with pytest.raises(ValueError, match="all in slot 1"):
            dm._naming_rules()["os10"].render(_os10_request(0, slot=slot))

    def test_the_management_interface_is_not_a_numbered_port(self):
        rule = dm._naming_rules()["os10"]
        assert rule.roles == frozenset({"access", "uplink"})
        assert "`mgmt1/1/1`" in rule.why_not


class TestAGroupThatSkipsPortNumbers:
    def _inventory(self) -> Inventory:
        return compile_deployment(
            Deployment(vendor="dell_os10", members=[MemberSpec(model="GB-6")]),
            DeviceModelRegistry([_family(GAPBOX_YAML)]),
        )

    def test_the_numbers_passed_over_are_no_port(self):
        inv = self._inventory()
        assert inv.names() == [f"ethernet1/1/{n}" for n in (1, 2, 5, 6, 7, 8)]
        assert inv.names(role="uplink") == ["ethernet1/1/5", "ethernet1/1/6"]

    def test_index_counts_the_gap_and_ordinal_does_not(self):
        """``index`` is the port's number less one, so the gap is in it;
        ``ordinal`` is the port's place among its role, so it is not."""
        inv = self._inventory()
        assert [p.index for p in inv.ports] == [0, 1, 4, 5, 6, 7]
        assert [p.ordinal for p in inv.ports if p.role == "access"] == [0, 1, 2, 3]
        assert [p.ordinal for p in inv.ports if p.role == "uplink"] == [0, 1]

    def test_a_skip_below_0_is_refused(self):
        data = _data(GAPBOX_YAML)
        data["models"]["GB-6"]["ports"][1]["skip"] = -1
        with pytest.raises(ValueError, match="skip"):
            _family(data)

    def test_no_skip_is_no_gap(self):
        data = _data(GAPBOX_YAML)
        del data["models"]["GB-6"]["ports"][1]["skip"]
        inv = compile_deployment(
            Deployment(vendor="dell_os10", members=[MemberSpec(model="GB-6")]),
            DeviceModelRegistry([_family(data)]),
        )
        assert inv.names() == [f"ethernet1/1/{n}" for n in range(1, 7)]


# ---------------------------------------------------------------------------
# The IOS XR naming rule
# ---------------------------------------------------------------------------


def _iosxr_request(
    index0: int, *, prefix: str = "TenGigE", slot: str = "", member_id=None,
) -> dm.PortNameRequest:
    group = dm.PortGroup(role="uplink", count=1, prefix=prefix)
    return dm.PortNameRequest(
        mode="standalone", member_id=member_id, slot=slot, index0=index0, group=group,
    )


#: A made-up family in the IOS XR grammar: four ports on the panel, and
#: two on module 1.  None of this is a claim about real hardware.
XRBOX_YAML = """
schema: 1
vendor: cisco_iosxr
family: Xrbox
naming: iosxr
default_mode: standalone
modes:
  standalone: {label: "standalone", naming: {grade: vendor-doc}}
models:
  XB-6:
    panel: {grade: vendor-doc}
    ports:
      - {role: access, count: 4, prefix: TenGigE}
      - {role: uplink, count: 2, slot: "1", prefix: HundredGigE}
"""


class TestIosXrPortName:
    @pytest.mark.parametrize(
        ("port_type", "module", "port", "printed"),
        [
            # Cisco NCS 540 Router Hardware Installation Guide, Interface
            # Naming, of an N540-24Z8Q2C-SYS: its first SFP+ port, and
            # the second of the two QSFP28 ports of its module 1
            # (`HundredGigE0/0/1/0-1`).
            ("TenGigE", 0, 0, "TenGigE0/0/0/0"),
            ("HundredGigE", 1, 1, "HundredGigE0/0/1/1"),
            # Cisco's published Agile Metro design configuration of an
            # N540X-16Z4G8Q2C-A (github.com/ios-xr/design, directory
            # Agile-Metro): its first copper port and its first SFP28
            # port.
            ("GigabitEthernet", 0, 0, "GigabitEthernet0/0/0/0"),
            ("TwentyFiveGigE", 0, 20, "TwentyFiveGigE0/0/0/20"),
            # Cisco's published Converged SDN Transport configurations
            # (github.com/ios-xr/design, directory
            # Converged-SDN-Transport/v5): the last QSFP-DD port of an
            # 8201, and the last QSFP28 port of a router whose QSFP28
            # ports are module 1.
            ("FourHundredGigE", 0, 23, "FourHundredGigE0/0/0/23"),
            ("HundredGigE", 1, 3, "HundredGigE0/0/1/3"),
        ],
    )
    def test_the_vendors_printed_examples(self, port_type, module, port, printed):
        assert iosxr_port_name(port_type=port_type, module=module, port=port) == printed
        # And the codec reads it back: the slot (0) as the stack, the
        # module and the port.
        identity = classify_iosxr_port_name(printed)
        assert (identity.kind, identity.stack, identity.module, identity.port) == (
            "physical", 0, module, port,
        )

    @pytest.mark.parametrize("port_type", ["Ethernet", "MgmtEth", "tengige", ""])
    def test_a_type_that_is_not_a_port_type_is_refused(self, port_type):
        with pytest.raises(ValueError, match="is not an IOS XR port type"):
            iosxr_port_name(port_type=port_type, module=0, port=0)

    @pytest.mark.parametrize("module", [-1, 10])
    def test_a_module_is_0_to_9(self, module):
        with pytest.raises(ValueError, match="from 0 to 9"):
            iosxr_port_name(port_type="TenGigE", module=module, port=0)

    def test_a_port_counts_from_0(self):
        with pytest.raises(ValueError, match="counts from 0"):
            iosxr_port_name(port_type="TenGigE", module=0, port=-1)

    def test_the_rule_names_a_port_by_its_type_module_and_number(self):
        rule = dm._naming_rules()["iosxr"]
        assert rule.render(_iosxr_request(0)) == "TenGigE0/0/0/0"
        assert rule.render(_iosxr_request(39)) == "TenGigE0/0/0/39"
        assert rule.render(_iosxr_request(3, prefix="HundredGigE", slot="1")) == (
            "HundredGigE0/0/1/3"
        )

    @pytest.mark.parametrize("member_id", [0, 1, 2])
    def test_a_router_names_no_member(self, member_id):
        """A fixed router stands alone, as rack 0, slot 0: a member
        number -- the first or any other -- is refused rather than
        dropped from the name."""
        with pytest.raises(ValueError, match="with no member number"):
            dm._naming_rules()["iosxr"].render(_iosxr_request(0, member_id=member_id))

    def test_a_mode_that_numbers_members_fails_at_load(self):
        data = _data(XRBOX_YAML)
        data["modes"]["standalone"]["member_ids"] = [1, 2]
        with pytest.raises(DeviceModelLoadError, match="with no member number"):
            DeviceModelRegistry([_family(data)])

    @pytest.mark.parametrize("slot", ["0", "a", "1a", "-1", chr(0xFF11)])
    def test_a_module_is_numbered_from_1(self, slot):
        """Module 0 is the panel's own run of ports, which states no
        slot; a slot is module 1 or above, in ASCII digits."""
        with pytest.raises(ValueError, match="is not module 1 or above"):
            dm._naming_rules()["iosxr"].render(_iosxr_request(0, slot=slot))

    def test_a_group_with_module_0_fails_at_load(self):
        data = _data(XRBOX_YAML)
        data["models"]["XB-6"]["ports"][1]["slot"] = "0"
        with pytest.raises(DeviceModelLoadError, match="is not module 1 or above"):
            DeviceModelRegistry([_family(data)])

    @pytest.mark.parametrize("prefix", ["Ethernet", None])
    def test_every_group_states_a_port_type(self, prefix):
        data = _data(XRBOX_YAML)
        if prefix is None:
            del data["models"]["XB-6"]["ports"][0]["prefix"]
        else:
            data["models"]["XB-6"]["ports"][0]["prefix"] = prefix
        with pytest.raises(ValueError, match="every group states"):
            _family(data)

    def test_a_family_compiles_module_by_module(self):
        inv = compile_deployment(
            Deployment(vendor="cisco_iosxr", members=[MemberSpec(model="XB-6")]),
            DeviceModelRegistry([_family(XRBOX_YAML)]),
        )
        assert inv.names() == [
            "TenGigE0/0/0/0", "TenGigE0/0/0/1", "TenGigE0/0/0/2", "TenGigE0/0/0/3",
            "HundredGigE0/0/1/0", "HundredGigE0/0/1/1",
        ]
        assert inv.names(role="uplink") == ["HundredGigE0/0/1/0", "HundredGigE0/0/1/1"]

    def test_the_management_interface_is_not_a_numbered_port(self):
        rule = dm._naming_rules()["iosxr"]
        assert rule.roles == frozenset({"access", "uplink"})
        assert "`MgmtEth0/RP0/CPU0/0`" in rule.why_not
        assert rule.prefixes == frozenset({
            "FastEthernet", "GigabitEthernet", "TenGigE", "TwentyFiveGigE",
            "FortyGigE", "HundredGigE", "TwoHundredGigE", "FourHundredGigE",
        })


# ---------------------------------------------------------------------------
# The RouterOS naming rule
# ---------------------------------------------------------------------------


def _routeros_request(
    index0: int, *, prefix: str = "ether", multi_lane: bool = False, slot: str = "",
    member_id=None,
) -> dm.PortNameRequest:
    group = dm.PortGroup(role="access", count=1, prefix=prefix, multi_lane=multi_lane)
    return dm.PortNameRequest(
        mode="standalone", member_id=member_id, slot=slot, index0=index0, group=group,
    )


#: A made-up family in the RouterOS grammar: four copper ports, a
#: copper management port, two SFP+ ports and two QSFP28 ports.  None
#: of this is a claim about real hardware.
ROSBOX_YAML = """
schema: 1
vendor: mikrotik_routeros
family: Rosbox
naming: routeros
default_mode: standalone
modes:
  standalone: {label: "standalone", naming: {grade: vendor-doc}}
models:
  RB-9:
    panel: {grade: vendor-doc}
    ports:
      - {role: access, count: 4, prefix: ether}
      - {role: mgmt, count: 1, prefix: ether}
      - {role: access, count: 2, prefix: sfp-sfpplus}
      - {role: uplink, count: 2, prefix: qsfp28-, multi_lane: true}
"""


def _rosbox(data: dict | str = ROSBOX_YAML, model: str = "RB-9") -> Inventory:
    return compile_deployment(
        Deployment(vendor="mikrotik_routeros", members=[MemberSpec(model=model)]),
        DeviceModelRegistry([_family(data)]),
    )


class TestRouterOsPortName:
    @pytest.mark.parametrize(
        ("port_type", "number", "lane", "printed"),
        [
            # MikroTik's table of each model's interfaces ("MTU in
            # RouterOS"): the CRS305-1G-4S+'s copper port; the last
            # copper switch port of a CRS328-24P-4S+ (whose product page
            # gives "PoE-out ports Ether1-Ether24") and of a CRS354,
            # and the CRS354's 10/100 port after them.
            ("ether", 1, False, "ether1"),
            ("ether", 24, False, "ether24"),
            ("ether", 48, False, "ether48"),
            ("ether", 49, False, "ether49"),
            # The same table: the SFP+ ports of a CRS317-1G-16S+, the
            # SFP and combo ports of a CRS328-4C-20S-4S+, and the SFP28
            # ports of a CCR2216-1G-12XS-2XQ.
            ("sfp-sfpplus", 1, False, "sfp-sfpplus1"),
            ("sfp-sfpplus", 16, False, "sfp-sfpplus16"),
            ("sfp", 1, False, "sfp1"),
            ("sfp", 20, False, "sfp20"),
            ("combo", 1, False, "combo1"),
            ("combo", 4, False, "combo4"),
            ("sfp28-", 1, False, "sfp28-1"),
            ("sfp28-", 12, False, "sfp28-12"),
            # And the first lane of a QSFP port: qsfpplus1-1 to
            # qsfpplus2-4 on a CRS326-24S+2Q+, qsfp28-1-1 to qsfp28-4-4
            # on a CRS504-4XQ.
            ("qsfpplus", 1, True, "qsfpplus1-1"),
            ("qsfpplus", 2, True, "qsfpplus2-1"),
            ("qsfp28-", 1, True, "qsfp28-1-1"),
            ("qsfp28-", 4, True, "qsfp28-4-1"),
        ],
    )
    def test_the_vendors_printed_examples(self, port_type, number, lane, printed):
        assert routeros_port_name(port_type=port_type, number=number, lane=lane) == printed
        # A factory name, and the codec reads it back: the port's
        # number, and the first lane of a port named by lane.
        assert is_routeros_factory_name(printed)
        identity = classify_routeros_port_name(printed)
        assert (identity.kind, identity.port, identity.breakout_lane) == (
            ("breakout", number, 1) if lane else ("physical", number, None)
        )
        assert identity.stack is None

    @pytest.mark.parametrize("port_type", ["Ether", "sfpplus", "qsfp56-", "sfp28", "eth", ""])
    def test_a_type_that_is_not_a_port_type_is_refused(self, port_type):
        with pytest.raises(ValueError, match="is not a RouterOS port type"):
            routeros_port_name(port_type=port_type, number=1, lane=False)

    @pytest.mark.parametrize("number", [0, -1])
    def test_a_port_counts_from_1(self, number):
        with pytest.raises(ValueError, match="counts from 1"):
            routeros_port_name(port_type="ether", number=number, lane=False)

    def test_a_qsfp_port_is_named_by_its_first_lane(self):
        with pytest.raises(ValueError, match="is named by its first lane"):
            routeros_port_name(port_type="qsfp28-", number=1, lane=False)
        with pytest.raises(ValueError, match="has no lane in its name"):
            routeros_port_name(port_type="sfp-sfpplus", number=1, lane=True)

    def test_the_rule_names_a_port_by_its_type_and_number(self):
        rule = dm._naming_rules()["routeros"]
        assert rule.render(_routeros_request(0)) == "ether1"
        assert rule.render(_routeros_request(48)) == "ether49"
        assert rule.render(_routeros_request(3, prefix="sfp-sfpplus")) == "sfp-sfpplus4"
        assert rule.render(_routeros_request(1, prefix="qsfp28-", multi_lane=True)) == (
            "qsfp28-2-1"
        )

    @pytest.mark.parametrize("member_id", [0, 1, 2])
    def test_a_device_names_no_member(self, member_id):
        """A RouterOS device stands alone: a member number -- the first
        or any other -- is refused rather than dropped from the name."""
        with pytest.raises(ValueError, match="with no member number"):
            dm._naming_rules()["routeros"].render(_routeros_request(0, member_id=member_id))

    def test_a_mode_that_numbers_members_fails_at_load(self):
        data = _data(ROSBOX_YAML)
        data["models"]["RB-9"]["ports"].pop(1)
        data["modes"]["standalone"]["member_ids"] = [1, 2]
        with pytest.raises(DeviceModelLoadError, match="with no member number"):
            DeviceModelRegistry([_family(data)])

    @pytest.mark.parametrize("slot", ["0", "1", "A"])
    def test_a_port_has_no_slot(self, slot):
        with pytest.raises(ValueError, match="with no slot"):
            dm._naming_rules()["routeros"].render(_routeros_request(0, slot=slot))

    def test_a_group_with_a_slot_fails_at_load(self):
        data = _data(ROSBOX_YAML)
        data["models"]["RB-9"]["ports"][2]["slot"] = "1"
        with pytest.raises(DeviceModelLoadError, match="with no slot"):
            DeviceModelRegistry([_family(data)])

    @pytest.mark.parametrize("prefix", ["sfpplus", "Ether", None])
    def test_every_group_states_a_port_type(self, prefix):
        data = _data(ROSBOX_YAML)
        if prefix is None:
            del data["models"]["RB-9"]["ports"][0]["prefix"]
        else:
            data["models"]["RB-9"]["ports"][0]["prefix"] = prefix
        with pytest.raises(ValueError, match="every group states"):
            _family(data)

    def test_each_type_counts_from_1_on_its_own(self):
        """The management port is the fifth copper port, ether5, and
        does not move the count of the SFP+ ports."""
        inv = _rosbox()
        assert inv.names() == [
            "ether1", "ether2", "ether3", "ether4", "ether5",
            "sfp-sfpplus1", "sfp-sfpplus2", "qsfp28-1-1", "qsfp28-2-1",
        ]
        assert inv.names(role="access") == [
            "ether1", "ether2", "ether3", "ether4", "sfp-sfpplus1", "sfp-sfpplus2",
        ]
        assert inv.names(role="mgmt") == ["ether5"]
        assert inv.names(role="uplink") == ["qsfp28-1-1", "qsfp28-2-1"]
        # ``index`` is the port's number less one, within its type.
        assert [p.index for p in inv.ports] == [0, 1, 2, 3, 4, 0, 1, 0, 1]

    def test_a_skip_passes_over_numbers_of_its_own_type(self):
        data = _data(ROSBOX_YAML)
        data["models"]["RB-9"]["ports"][2]["skip"] = 1
        inv = _rosbox(data)
        assert inv.names(role="access") == [
            "ether1", "ether2", "ether3", "ether4", "sfp-sfpplus2", "sfp-sfpplus3",
        ]
        assert inv.names(role="mgmt") == ["ether5"]

    def test_the_rule_counts_by_type_and_no_other_does(self):
        assert {
            name for name, rule in dm._naming_rules().items() if rule.counts_by_type
        } == {"routeros", "fortios"}

    def test_the_rule_can_name_a_management_port(self):
        rule = dm._naming_rules()["routeros"]
        assert rule.roles == frozenset({"access", "uplink", "mgmt"})
        assert rule.prefixes == frozenset({
            "ether", "combo", "sfp", "sfp-sfpplus", "sfp28-", "qsfpplus", "qsfp28-",
        })

# ---------------------------------------------------------------------------
# The FortiOS naming rule
# ---------------------------------------------------------------------------


def _fortios_request(
    index0: int, *, prefix: str = "port", count: int = 2, slot: str = "", member_id=None,
) -> dm.PortNameRequest:
    group = dm.PortGroup(role="access", count=count, prefix=prefix)
    return dm.PortNameRequest(
        mode="standalone", member_id=member_id, slot=slot, index0=index0, group=group,
    )


#: A made-up family in the FortiOS grammar: one WAN port, a DMZ port,
#: three ports, a management port and two ports more of the first
#: three's word.  None of this is a claim about real hardware.
FGBOX_YAML = """
schema: 1
vendor: fortigate
family: Fgbox
naming: fortios
default_mode: standalone
modes:
  standalone: {label: "standalone", naming: {grade: vendor-doc}}
models:
  FG-9:
    panel: {grade: vendor-doc}
    ports:
      - {role: uplink, count: 1, prefix: wan}
      - {role: access, count: 1, prefix: dmz}
      - {role: access, count: 3, prefix: port}
      - {role: mgmt, count: 1, prefix: mgmt}
      - {role: uplink, count: 2, prefix: port}
"""


def _fgbox(data: dict | str = FGBOX_YAML) -> Inventory:
    return compile_deployment(
        Deployment(vendor="fortigate", members=[MemberSpec(model="FG-9")]),
        DeviceModelRegistry([_family(data)]),
    )


class TestFortiOsPortName:
    @pytest.mark.parametrize(
        ("port_type", "number", "alone", "printed"),
        [
            # The port-list each model prints, in Fortinet's Hardware
            # Acceleration guide ("fast path architecture"): a 40F's
            # wan, lan1 to lan3 and a; a 60F's wan1, wan2, dmz,
            # internal1 to internal5, a and b; a 100E's mgmt, ha1, ha2
            # and port1 to port16.
            ("wan", 1, True, "wan"),
            ("lan", 1, False, "lan1"),
            ("lan", 3, False, "lan3"),
            ("a", 1, True, "a"),
            ("wan", 1, False, "wan1"),
            ("wan", 2, False, "wan2"),
            ("dmz", 1, True, "dmz"),
            ("internal", 5, False, "internal5"),
            ("b", 1, True, "b"),
            ("mgmt", 1, True, "mgmt"),
            ("ha", 2, False, "ha2"),
            ("port", 1, False, "port1"),
            ("port", 16, False, "port16"),
        ],
    )
    def test_the_vendors_printed_examples(self, port_type, number, alone, printed):
        assert fortigate_panel_port_name(
            port_type=port_type, number=number, alone=alone,
        ) == printed
        # The codec reads each back as a port of its word: the word is
        # its role, and a FortiLink port is read by its letter.
        identity = classify_fortigate_port_name(printed)
        assert identity.kind == ("mgmt" if port_type == "mgmt" else "physical")
        assert identity.stack is None
        if port_type in ("a", "b"):
            assert identity.meta == {
                "fortigate_role": "fortilink", "fortigate_fortilink_letter": port_type,
            }
        else:
            assert identity.meta["fortigate_role"] == port_type
            assert identity.port == number

    @pytest.mark.parametrize("port_type", ["Port", "internal1", "ethernet", "fortilink", ""])
    def test_a_type_that_is_not_a_port_type_is_refused(self, port_type):
        with pytest.raises(ValueError, match="is not a FortiGate port type"):
            fortigate_panel_port_name(port_type=port_type, number=1, alone=False)

    @pytest.mark.parametrize("number", [0, -1])
    def test_a_port_counts_from_1(self, number):
        with pytest.raises(ValueError, match="counts from 1"):
            fortigate_panel_port_name(port_type="port", number=number, alone=False)

    def test_a_port_alone_is_number_1(self):
        with pytest.raises(ValueError, match="is number 1, not 2"):
            fortigate_panel_port_name(port_type="wan", number=2, alone=True)

    @pytest.mark.parametrize("letter", ["a", "b"])
    def test_a_fortilink_letter_is_alone(self, letter):
        with pytest.raises(ValueError, match="named by its letter alone"):
            fortigate_panel_port_name(port_type=letter, number=1, alone=False)

    def test_the_rule_names_a_lone_port_by_its_word(self):
        rule = dm._naming_rules()["fortios"]
        assert rule.render(_fortios_request(0, prefix="wan", count=1)) == "wan"
        assert rule.render(_fortios_request(0, prefix="wan", count=2)) == "wan1"
        assert rule.render(_fortios_request(1, prefix="wan", count=2)) == "wan2"
        # A group of one after the first place of its word is numbered.
        assert rule.render(_fortios_request(14, prefix="port", count=1)) == "port15"

    @pytest.mark.parametrize("member_id", [0, 1, 2])
    def test_a_device_names_no_member(self, member_id):
        """A FortiGate stands alone, and an HA cluster's units each
        have the same names: a member number is refused rather than
        dropped from the name."""
        with pytest.raises(ValueError, match="with no member number"):
            dm._naming_rules()["fortios"].render(_fortios_request(0, member_id=member_id))

    @pytest.mark.parametrize("slot", ["0", "1", "A"])
    def test_a_port_has_no_slot(self, slot):
        with pytest.raises(ValueError, match="with no slot"):
            dm._naming_rules()["fortios"].render(_fortios_request(0, slot=slot))

    def test_a_mode_that_numbers_members_fails_at_load(self):
        data = _data(FGBOX_YAML)
        data["models"]["FG-9"]["ports"].pop(3)
        data["modes"]["standalone"]["member_ids"] = [1, 2]
        with pytest.raises(DeviceModelLoadError, match="with no member number"):
            DeviceModelRegistry([_family(data)])

    def test_each_word_counts_from_1_on_its_own(self):
        """The two ports after the management port carry on the count
        of their word, and a word with one port is the word alone."""
        inv = _fgbox()
        assert inv.names() == [
            "wan", "dmz", "port1", "port2", "port3", "mgmt", "port4", "port5",
        ]
        assert inv.names(role="uplink") == ["wan", "port4", "port5"]
        assert inv.names(role="mgmt") == ["mgmt"]

    def test_a_words_first_group_of_one_with_another_after_it_fails_at_load(self):
        """Named a group at a time, the first port would be the word
        alone and the next one numbered: ``port``, then ``port2``."""
        data = _data(FGBOX_YAML)
        data["models"]["FG-9"]["ports"][2]["count"] = 1
        with pytest.raises(ValueError, match="the first group of 'port' cannot be one port"):
            _family(data)

    def test_a_group_of_one_passed_over_to_is_numbered(self):
        """A first group of one that passes over a number is not the
        word's only port, and the check lets it be."""
        data = _data(FGBOX_YAML)
        data["models"]["FG-9"]["ports"][2].update(count=1, skip=1)
        assert _fgbox(data).names(role="access") == ["dmz", "port2"]

    def test_the_only_rule_that_names_a_port_by_its_word_alone(self):
        assert {
            name for name, rule in dm._naming_rules().items() if rule.lone_port_by_its_word
        } == {"fortios"}

    def test_the_rule_can_name_a_management_port(self):
        rule = dm._naming_rules()["fortios"]
        assert rule.roles == frozenset({"access", "uplink", "mgmt"})
        assert rule.prefixes == frozenset({
            "wan", "dmz", "mgmt", "ha", "lan", "internal", "port", "a", "b",
        })
        assert not rule.lanes



class TestAManagementPortOnThePanel:
    """A management port a naming rule names on a model's panel (RouterOS
    ``ether1``) belongs to the deployment as a whole, as a typed
    ``deployment_ports`` one does: it has no member rank, and it pairs
    with the management port of the other side, never with an access
    port."""

    def test_it_has_no_member_rank(self):
        inv = _rosbox()
        assert [p.member_rank for p in inv.ports if p.role == "mgmt"] == [None]
        assert {p.member_rank for p in inv.ports if p.role != "mgmt"} == {0}

    def test_it_pairs_with_a_flat_profiles_management_port(self):
        from netcanon.migration.port_mapping import plan_port_mapping

        profile = TargetProfile(
            vendor="x", model="y",
            ports=[
                {"id": "1", "kind": "physical"}, {"id": "2", "kind": "physical"},
                {"id": "mgmt0", "kind": "mgmt"},
            ],
        )
        plan = plan_port_mapping(_rosbox(), inventory_from_profile(profile), ["ether1", "ether5"])
        assert plan.rename_map == {"ether1": "1", "ether5": "mgmt0"}

    def test_it_pairs_with_a_typed_management_port(self):
        """From a RouterOS panel to a Catalyst, whose management port is
        typed whole under ``deployment_ports``."""
        from netcanon.migration.port_mapping import plan_port_mapping

        target = _catbox_compile(_catbox(), {"model": "CB-12"})
        plan = plan_port_mapping(_rosbox(), target, ["ether1", "ether5"])
        assert plan.rename_map == {
            "ether1": "TwoGigabitEthernet1/0/1", "ether5": "GigabitEthernet0/0",
        }

    def test_a_module_cannot_have_one(self):
        data = _data(ROSBOX_YAML)
        data["models"]["RB-9"]["bays"] = {"A": {"accepts": ["M1"]}}
        data["modules"] = {
            "M1": {
                "inventory": {"grade": "vendor-doc"},
                "ports": [{"role": "mgmt", "count": 1, "prefix": "ether"}],
            },
        }
        with pytest.raises(ValueError, match="a module cannot have one"):
            _family(data)

    def test_a_mode_that_numbers_members_cannot_have_one(self):
        data = _data(ROSBOX_YAML)
        data["modes"]["stacked"] = {
            "label": "stacked", "naming": {"grade": "vendor-doc"}, "member_ids": [1, 2],
        }
        with pytest.raises(ValueError, match="mode 'stacked' numbers its members"):
            _family(data)

    def test_a_numbered_mode_the_model_does_not_take_is_no_objection(self):
        data = _data(ROSBOX_YAML)
        data["modes"]["stacked"] = {
            "label": "stacked", "naming": {"grade": "vendor-doc"}, "member_ids": [1, 2],
        }
        data["models"]["RB-9"]["modes"] = ["standalone"]
        assert _family(data).models["RB-9"].modes == ["standalone"]

    def test_it_is_stated_in_one_place(self):
        data = _data(ROSBOX_YAML)
        data["deployment_ports"] = [
            {"name": "mgmt0", "role": "mgmt", "naming": {"grade": "vendor-doc"}},
        ]
        with pytest.raises(ValueError, match="stated in one place"):
            _family(data)


# ---------------------------------------------------------------------------
# Compiling a deployment
# ---------------------------------------------------------------------------


class TestCompileStandalone:
    def test_fixed_panel_numbers_run_on_through_the_uplinks(self, registry):
        inv = _compile(registry, None, {"model": "TB-8"})
        assert inv.names() == [str(n) for n in range(1, 11)]
        assert inv.names(role="access") == [str(n) for n in range(1, 9)]
        assert inv.names(role="uplink") == ["9", "10"]

    def test_roles_ordinals_and_positions(self, registry):
        inv = _compile(registry, None, {"model": "TB-8"})
        first_uplink = inv.port("9")
        assert first_uplink is not None
        assert (first_uplink.role, first_uplink.ordinal) == ("uplink", 0)
        assert (first_uplink.slot, first_uplink.index, first_uplink.module) == ("", 8, "")
        assert (inv.port("10").role, inv.port("10").ordinal) == ("uplink", 1)
        assert [p.ordinal for p in inv.ports if p.role == "access"] == list(range(8))
        assert [p.index for p in inv.ports] == list(range(10))
        assert {p.member_rank for p in inv.ports} == {0}
        assert {p.member_id for p in inv.ports} == {None}

    def test_port_attributes_carry_through(self, registry):
        inv = _compile(registry, None, {"model": "TB-8"})
        access, uplink = inv.port("1"), inv.port("9")
        assert (access.speed, access.cage, access.poe, access.notes) == (
            "gig", "rj45", True, "PoE+",
        )
        assert (uplink.speed, uplink.cage, uplink.poe, uplink.notes) == (
            "10gig", "sfp+", False, "",
        )

    def test_a_sku_resolves_to_its_model_in_any_case(self, registry):
        by_key = _compile(registry, None, {"model": "TB-8"})
        for spelling in ("TB008A", "tb008b", " TB-8 "):
            inv = _compile(registry, None, {"model": spelling})
            assert inv.names() == by_key.names()
            # ...and the inventory says which model that was.
            assert inv.members[0].model == "TB-8"


class TestCompileStacked:
    def test_every_port_takes_the_member_id_uplinks_included(self, registry):
        inv = _compile(registry, "stacked", {"model": "TB-8"})
        assert inv.names() == [f"1/{n}" for n in range(1, 11)]
        assert {p.member_id for p in inv.ports} == {1}

    def test_members_without_ids_take_the_lowest_free_ones(self, registry):
        inv = _compile(
            registry, "stacked",
            {"model": "TB-8"}, {"model": "TB-8"}, {"model": "TB-8"},
        )
        assert inv.member_count == 3
        assert [m.member_id for m in inv.members] == [1, 2, 3]
        assert inv.names(member_rank=0)[0] == "1/1"
        assert inv.names(member_rank=1)[0] == "2/1"
        assert inv.names(member_rank=2)[-1] == "3/10"

    def test_a_lone_member_need_not_be_member_one(self, registry):
        """Rank is 0 whatever the vendor id — pairing must not care
        that this unit calls itself 3."""
        inv = _compile(registry, "stacked", {"model": "TB-8", "id": 3})
        assert inv.names()[0] == "3/1"
        assert {p.member_rank for p in inv.ports} == {0}
        assert {p.member_id for p in inv.ports} == {3}
        assert (inv.members[0].rank, inv.members[0].member_id) == (0, 3)

    def test_declared_ids_are_kept_and_the_rest_fill_around_them(self, registry):
        inv = _compile(
            registry, "stacked",
            {"model": "TB-8"}, {"model": "TB-8", "id": 1}, {"model": "TB-8"},
        )
        assert [inv.names(member_rank=r)[0] for r in range(3)] == [
            "2/1", "1/1", "3/1",
        ]

    def test_ordinals_restart_for_each_member(self, registry):
        inv = _compile(registry, "stacked", {"model": "TB-8"}, {"model": "TB-8"})
        second = [p for p in inv.ports if p.member_rank == 1]
        assert [p.ordinal for p in second if p.role == "access"] == list(range(8))
        assert [p.ordinal for p in second if p.role == "uplink"] == [0, 1]

    def test_members_of_one_family_may_differ_in_model(self, registry):
        inv = _compile(
            registry, "stacked",
            {"model": "TB-8"}, {"model": "TB-4M", "modules": {"A": "MOD4"}},
        )
        assert inv.names(member_rank=1) == [
            "2/1", "2/2", "2/3", "2/4", "2/A1", "2/A2", "2/A3", "2/A4",
        ]
        assert [m.model for m in inv.members] == ["TB-8", "TB-4M"]


class TestCompileModules:
    def test_an_empty_bay_contributes_nothing(self, registry):
        """No module is a real configuration, not an error."""
        for modules in ({}, {"A": None}, {"A": ""}):
            inv = _compile(registry, None, {"model": "TB-4M", "modules": modules})
            assert inv.names() == ["1", "2", "3", "4"]
            assert inv.members[0].modules == {}

    def test_not_stated_is_kept_apart_from_stated_empty(self, registry):
        """A source config often cannot say which module is fitted.
        Both compile as empty; only one of them is a known fact."""
        unstated = _compile(registry, None, {"model": "TB-4M"})
        stated = _compile(registry, None, {"model": "TB-4M", "modules": {"A": None}})
        assert unstated.members[0].unstated_bays == ["A"]
        assert stated.members[0].unstated_bays == []
        note = "Testbox 4M (TB004M): bay A was not stated and is assumed empty."
        assert note in unstated.caveats
        assert note not in stated.caveats

    def test_module_ports_restart_at_one_inside_the_bay(self, registry):
        inv = _compile(registry, None, {"model": "TB-4M", "modules": {"A": "MOD4"}})
        assert inv.names(role="uplink") == ["A1", "A2", "A3", "A4"]
        port = inv.port("A1")
        assert (port.slot, port.index, port.module, port.ordinal) == ("A", 0, "MOD4", 0)
        assert inv.members[0].modules == {"A": "MOD4"}

    def test_stacked_module_ports_carry_member_and_letter(self, registry):
        inv = _compile(
            registry, "stacked", {"model": "TB-4M", "modules": {"A": "MOD1"}},
        )
        assert inv.names(role="uplink") == ["1/A1"]

    def test_bay_and_module_match_in_any_case(self, registry):
        inv = _compile(registry, None, {"model": "TB-4M", "modules": {"a": "mod4"}})
        assert inv.names(role="uplink") == ["A1", "A2", "A3", "A4"]
        assert inv.members[0].modules == {"A": "MOD4"}

    def test_a_fitted_modules_note_reaches_the_inventory(self, registry):
        with_one = _compile(registry, None, {"model": "TB-4M", "modules": {"A": "MOD1"}})
        with_four = _compile(registry, None, {"model": "TB-4M", "modules": {"A": "MOD4"}})
        assert "Breakout is not modelled." in with_one.caveats
        assert "Breakout is not modelled." not in with_four.caveats


class TestFixedPanelSlots:
    def test_each_slot_counts_from_one(self):
        data = _data()
        data["models"]["TB-BANK"] = {
            "panel": {"grade": "vendor-doc"},
            "ports": [
                {"role": "access", "count": 2},
                {"role": "access", "count": 2},
                {"role": "uplink", "count": 2, "slot": "B"},
            ],
        }
        inv = _compile(DeviceModelRegistry([_family(data)]), None, {"model": "TB-BANK"})
        assert inv.names() == ["1", "2", "3", "4", "B1", "B2"]
        assert [(p.slot, p.index) for p in inv.ports][-2:] == [("B", 0), ("B", 1)]

    def test_a_later_group_in_a_slot_carries_on_where_it_stopped(self):
        """Numbering is per slot, not per run of groups: going back
        to a slot resumes it."""
        data = _data()
        data["models"]["TB-BANK"] = {
            "panel": {"grade": "vendor-doc"},
            "ports": [
                {"role": "access", "count": 4},
                {"role": "uplink", "count": 2, "slot": "C"},
                {"role": "access", "count": 2},
                {"role": "uplink", "count": 1, "slot": "C"},
            ],
        }
        inv = _compile(DeviceModelRegistry([_family(data)]), None, {"model": "TB-BANK"})
        assert inv.names() == ["1", "2", "3", "4", "C1", "C2", "5", "6", "C3"]


# A made-up family in the Catalyst grammar.  Nothing here is a claim
# about real hardware: "Catbox" has a panel of two port types, one
# numbered bay and a stack-wide management port.
CATBOX_YAML = """
schema: 1
vendor: cisco_iosxe
family: Catbox
naming: catalyst
default_mode: stack
modes:
  stack:
    label: "stack"
    member_ids: [1, 8]
    naming: {grade: vendor-doc, ref: "Catbox guide"}
modules:
  NM-2:
    inventory: {grade: vendor-doc, ref: "NM-2 sheet"}
    ports:
      - {role: uplink, count: 2, prefix: TenGigabitEthernet, speed: 10gig}
deployment_ports:
  - name: GigabitEthernet0/0
    role: mgmt
    speed: gig
    naming: {grade: vendor-doc, ref: "Catbox guide, management port"}
models:
  CB-12:
    panel: {grade: vendor-doc, ref: "CB-12 sheet"}
    ports:
      - {role: access, count: 8, prefix: TwoGigabitEthernet, speed: 2.5gig}
      - {role: access, count: 4, prefix: TenGigabitEthernet, speed: 10gig}
    bays:
      "1": {accepts: [NM-2]}
"""


def _catbox(data: dict | None = None) -> DeviceModelRegistry:
    return DeviceModelRegistry([_family(data if data is not None else _data(CATBOX_YAML))])


def _catbox_compile(registry: DeviceModelRegistry, *members: dict) -> Inventory:
    return compile_deployment(
        Deployment(
            vendor="cisco_iosxe", mode="stack",
            members=[MemberSpec(**m) for m in members],
        ),
        registry,
    )


class TestCatalystFamilies:
    def test_the_panel_is_numbered_straight_through_whatever_the_type(self):
        inv = _catbox_compile(_catbox(), {"model": "CB-12"})
        assert inv.names(role="access") == [
            *(f"TwoGigabitEthernet1/0/{n}" for n in range(1, 9)),
            *(f"TenGigabitEthernet1/0/{n}" for n in range(9, 13)),
        ]

    def test_a_module_is_its_bays_number_and_restarts_at_one(self):
        inv = _catbox_compile(_catbox(), {"model": "CB-12", "id": 3, "modules": {"1": "NM-2"}})
        assert inv.names(role="uplink") == [
            "TenGigabitEthernet3/1/1", "TenGigabitEthernet3/1/2",
        ]
        assert {(p.slot, p.module) for p in inv.ports if p.role == "uplink"} == {("1", "NM-2")}

    def test_a_bay_that_is_not_a_number_fails_at_load(self):
        data = _data(CATBOX_YAML)
        data["models"]["CB-12"]["bays"] = {"A": {"accepts": ["NM-2"]}}
        with pytest.raises(DeviceModelLoadError, match="not a number"):
            _catbox(data)

    def test_a_mode_without_member_ids_fails_at_load(self):
        """Every Catalyst name carries the switch number."""
        data = _data(CATBOX_YAML)
        del data["modes"]["stack"]["member_ids"]
        with pytest.raises(DeviceModelLoadError, match="switch number"):
            _catbox(data)

    def test_every_group_states_its_type(self):
        data = _data(CATBOX_YAML)
        del data["models"]["CB-12"]["ports"][1]["prefix"]
        with pytest.raises(ValueError, match="every group states `prefix`"):
            _family(data)

    @pytest.mark.parametrize("prefix", ["AppGigabitEthernet", "Te", "tengigabitethernet"])
    def test_a_type_the_grammar_does_not_name_ports_with_is_refused(self, prefix):
        data = _data(CATBOX_YAML)
        data["modules"]["NM-2"]["ports"][0]["prefix"] = prefix
        with pytest.raises(ValueError, match="every group states `prefix`"):
            _family(data)

    def test_a_grammar_with_no_type_refuses_one(self):
        data = _data()
        data["models"]["TB-8"]["ports"][0]["prefix"] = "GigabitEthernet"
        with pytest.raises(ValueError, match="puts no interface type in a name"):
            _family(data)


class TestDeploymentPorts:
    """A stack's one management interface: no naming rule renders it
    and no member owns it."""

    def test_it_is_named_once_after_every_members_ports(self):
        inv = _catbox_compile(
            _catbox(), {"model": "CB-12"}, {"model": "CB-12"}, {"model": "CB-12"},
        )
        assert inv.names(role="mgmt") == ["GigabitEthernet0/0"]
        port = inv.ports[-1]
        assert port.name == "GigabitEthernet0/0"
        assert (port.member_rank, port.member_id, port.ordinal) == (None, None, 0)
        assert (port.role, port.speed, port.evidence) == ("mgmt", "gig", "vendor-doc")
        assert "Catbox guide, management port" in inv.evidence_refs
        assert len(inv.ports) == 3 * 12 + 1

    def test_it_is_in_no_members_summary(self):
        inv = _catbox_compile(_catbox(), {"model": "CB-12"})
        (member,) = inv.members
        assert member.rank == 0
        assert inv.names(role="mgmt", member_rank=0) == []
        assert inv.names(member_rank=0)[-1] == "TenGigabitEthernet1/0/12"

    def test_its_grade_is_its_own(self):
        data = _data(CATBOX_YAML)
        data["deployment_ports"][0]["naming"] = {
            "grade": "inferred", "caveat": "The management port's name is a guess.",
        }
        inv = _catbox_compile(_catbox(data), {"model": "CB-12"})
        assert inv.port("GigabitEthernet0/0").evidence == "inferred"
        assert inv.evidence == "inferred"
        assert "The management port's name is a guess." in inv.caveats

    _CLAIM = ("cisco_iosxe/Catbox", "tests/fixtures/real/cb.cfg", "stack", (("CB-12", 1, ()),))
    _ONE = {"model": "CB-12", "id": 1, "modules": {"1": None}}

    def _claimed(self, monkeypatch: pytest.MonkeyPatch, *, proven: bool = True) -> DeviceModelRegistry:
        """Catbox with a claim of ONE CB-12 as member 1, its bay empty."""
        data = _data(CATBOX_YAML)
        data["captures"] = [{
            "fixture": "tests/fixtures/real/cb.cfg", "marker": "switch 1 provision cb-12",
            "mode": "stack", "members": [self._ONE],
        }]
        if proven:
            monkeypatch.setattr(dm, "PROVEN_CAPTURE_CLAIMS", dm.PROVEN_CAPTURE_CLAIMS | {self._CLAIM})
        return _catbox(data)

    def test_a_capture_of_the_whole_deployment_shows_it(self, monkeypatch):
        inv = _catbox_compile(self._claimed(monkeypatch), self._ONE)
        assert inv.port("GigabitEthernet0/0").evidence == "capture"
        assert inv.evidence == "capture"
        assert "tests/fixtures/real/cb.cfg" in inv.evidence_refs
        assert "Catbox guide, management port" not in inv.evidence_refs

    def test_a_capture_of_one_member_does_not_show_the_stacks(self, monkeypatch):
        """The claim is member 1 alone.  In a stack of two, member 1's
        own ports are what the capture shows; the stack's management
        port is not, since the capture is not of that stack."""
        inv = _catbox_compile(
            self._claimed(monkeypatch), self._ONE, {**self._ONE, "id": 2},
        )
        assert inv.port("TwoGigabitEthernet1/0/1").evidence == "capture"
        assert inv.port("TwoGigabitEthernet2/0/1").evidence == "vendor-doc"
        assert inv.port("GigabitEthernet0/0").evidence == "vendor-doc"
        assert "Catbox guide, management port" in inv.evidence_refs

    def test_a_claim_nothing_re_proves_shows_nothing(self, monkeypatch):
        inv = _catbox_compile(self._claimed(monkeypatch, proven=False), self._ONE)
        assert inv.port("GigabitEthernet0/0").evidence == "vendor-doc"
        assert "tests/fixtures/real/cb.cfg" not in inv.evidence_refs

    def test_it_cannot_repeat_a_members_name(self):
        data = _data(CATBOX_YAML)
        data["deployment_ports"][0]["name"] = "TwoGigabitEthernet1/0/1"
        with pytest.raises(DeviceModelLoadError, match="names a port twice"):
            _catbox(data)

    @pytest.mark.parametrize("name", ["", "Gi 0/0", "GigabitEthernet0/0\n"])
    def test_its_name_is_one_token(self, name):
        data = _data(CATBOX_YAML)
        data["deployment_ports"][0]["name"] = name
        with pytest.raises(ValueError):
            _family(data)

    def test_it_pairs_with_a_flat_profiles_management_port(self):
        """A flat profile's management port is the deployment's too."""
        from netcanon.migration.port_mapping import plan_port_mapping

        profile = TargetProfile(
            vendor="x", model="y",
            ports=[{"id": "1", "kind": "physical"}, {"id": "mgmt0", "kind": "mgmt"}],
        )
        target = inventory_from_profile(profile)
        source = _catbox_compile(_catbox(), {"model": "CB-12"})
        plan = plan_port_mapping(source, target, ["TwoGigabitEthernet1/0/1", "GigabitEthernet0/0"])
        assert plan.rename_map == {"TwoGigabitEthernet1/0/1": "1", "GigabitEthernet0/0": "mgmt0"}


class TestResolvedDeployment:
    def test_the_inventory_says_what_it_compiled(self, registry):
        inv = _compile(
            registry, "stacked", {"model": "tb004m", "modules": {"A": "MOD4"}},
        )
        assert inv.origin == "family"
        assert inv.family == "aruba_aoss/Testbox"
        assert (inv.mode, inv.mode_label, inv.mode_defaulted) == ("stacked", "stacked", False)
        assert inv.description == "Testbox 4M (TB004M) + MOD4 as member 1 — stacked"
        member = inv.members[0]
        assert (member.rank, member.member_id, member.model) == (0, 1, "TB-4M")
        assert member.display_name == "Testbox 4M (TB004M)"

    def test_a_defaulted_mode_is_reported(self, registry):
        """The mode decides every name; an operator who left it out
        must be told which one they got."""
        inv = _compile(registry, None, {"model": "TB-8"})
        assert (inv.mode, inv.mode_defaulted) == ("standalone", True)
        assert any("No deployment mode was stated" in c for c in inv.caveats)
        stated = _compile(registry, "standalone", {"model": "TB-8"})
        assert not stated.mode_defaulted
        assert not any("No deployment mode was stated" in c for c in stated.caveats)
        assert stated.names() == inv.names()

    @pytest.mark.parametrize("mode", ["", "   "])
    def test_an_empty_mode_is_not_a_stated_one(self, registry, mode):
        """A picker with an empty first option posts ``""``.  That is
        the family default being taken, and has to be said just as
        for an absent mode."""
        inv = _compile(registry, mode, {"model": "TB-8"})
        assert (inv.mode, inv.mode_defaulted) == ("standalone", True)
        assert any("No deployment mode was stated" in c for c in inv.caveats)

    def test_a_mode_name_matches_in_any_case(self, registry):
        """As a model key, a SKU, a bay name and a module SKU do."""
        inv = _compile(registry, " STACKED ", {"model": "TB-8"})
        assert (inv.mode, inv.mode_defaulted) == ("stacked", False)
        assert inv.names()[0] == "1/1"

    def test_a_family_with_one_mode_has_nothing_to_report(self, registry):
        inv = _compile(registry, None, {"model": "OB-2"})
        assert inv.mode_defaulted
        assert not any("No deployment mode was stated" in c for c in inv.caveats)

    def test_the_modes_own_note_applies_to_every_deployment_in_it(self, registry):
        inv = _compile(registry, "stacked", {"model": "TB-8"})
        assert "Stack links carry no configuration." in inv.caveats
        assert "Stack links carry no configuration." not in (
            _compile(registry, None, {"model": "TB-8"}).caveats
        )


class TestCompileRefusals:
    @pytest.mark.parametrize(
        ("mode", "members", "needle"),
        [
            (None, [{"model": "TB-99"}], "no device model 'TB-99'"),
            ("vsf", [{"model": "TB-8"}], "has no mode 'vsf'"),
            (None, [{"model": "TB-8"}, {"model": "TB-8"}], "is a single device"),
            (None, [{"model": "TB-8", "id": 1}], "without a member id"),
            ("stacked", [{"model": "TB-8", "id": 5}], "outside 1-4"),
            ("stacked", [{"model": "TB-8", "id": 2}, {"model": "TB-8", "id": 2}],
             "declared twice"),
            ("stacked", [{"model": "TB-8"}] * 5, "at most 4 members"),
            (None, [{"model": "TB-8", "modules": {"A": "MOD4"}}], "has no bay 'A'"),
            (None, [{"model": "TB-4M", "modules": {"B": "MOD4"}}], "has no bay 'B'"),
            (None, [{"model": "TB-4M", "modules": {"A": "MOD9"}}],
             "does not take 'MOD9'"),
            (None, [{"model": "TB-4M", "modules": {"A": "MOD4", "a": "MOD1"}}],
             "stated twice"),
        ],
    )
    def test_each_refusal_says_what_is_allowed(self, registry, mode, members, needle):
        with pytest.raises(DeploymentError) as exc:
            _compile(registry, mode, *members)
        assert needle in str(exc.value)

    @pytest.mark.parametrize(
        ("modules", "needle"),
        [
            ({"A": "MOD9"}, "member 3: Testbox 4M (TB004M) bay A does not take 'MOD9'"),
            ({"B": "MOD4"}, "member 3: Testbox 4M (TB004M) has no bay 'B'"),
            ({"A": "MOD4", "a": "MOD1"}, "member 3: Testbox 4M (TB004M): bay A is stated twice"),
        ],
    )
    def test_a_refused_module_names_its_member(self, registry, modules, needle):
        # Three members of one model: the model alone does not say
        # which of them the operator has to put right.
        with pytest.raises(DeploymentError) as exc:
            _compile(
                registry, "stacked",
                {"model": "TB-4M", "id": 1, "modules": {"A": "MOD4"}},
                {"model": "TB-4M", "id": 2},
                {"model": "TB-4M", "id": 3, "modules": modules},
            )
        assert str(exc.value).startswith(needle), str(exc.value)

    def test_a_single_device_has_no_member_to_name(self, registry):
        with pytest.raises(DeploymentError) as exc:
            _compile(registry, None, {"model": "TB-4M", "modules": {"A": "MOD9"}})
        assert not str(exc.value).startswith("member"), str(exc.value)

    def test_models_of_different_families_cannot_share_a_deployment(self, registry):
        with pytest.raises(DeploymentError, match="cannot share a deployment"):
            _compile(registry, "stacked", {"model": "TB-8"}, {"model": "OB-2"})

    def test_a_vendor_is_part_of_the_lookup(self, registry):
        with pytest.raises(DeploymentError, match="no device model"):
            compile_deployment(
                Deployment(vendor="cisco_iosxe", members=[MemberSpec(model="TB-8")]),
                registry,
            )

    def test_a_model_may_be_limited_to_some_modes(self):
        data = _data()
        data["models"]["TB-8"]["modes"] = ["standalone"]
        registry = DeviceModelRegistry([_family(data)])
        assert _compile(registry, "standalone", {"model": "TB-8"}).names()[0] == "1"
        with pytest.raises(DeploymentError, match="does not support mode 'stacked'"):
            _compile(registry, "stacked", {"model": "TB-8"})

    def test_a_deployment_needs_a_member(self):
        with pytest.raises(ValueError):
            Deployment(vendor="aruba_aoss", members=[])

    def test_a_rule_error_is_a_deployment_error_not_a_crash(self, registry, monkeypatch):
        """A naming rule raises ValueError for coordinates outside its
        grammar.  That must reach an API caller as a refusal, not as an
        unhandled exception."""
        def refuse(_request):
            raise ValueError("no such port")

        monkeypatch.setattr(dm, "_naming_rules", lambda: {
            "aoss": NamingRuleSpec(render=refuse, roles=frozenset({"access", "uplink"})),
        })
        with pytest.raises(DeploymentError, match="cannot name port 1"):
            _compile(registry, None, {"model": "TB-8"})

    def test_a_naming_defect_is_reported_as_one(self, registry, monkeypatch):
        """If the model data and the rule ever produce one name twice,
        the inventory must not quietly carry a duplicate."""
        monkeypatch.setattr(dm, "_naming_rules", lambda: {
            "aoss": NamingRuleSpec(
                render=lambda _req: "1", roles=frozenset({"access", "uplink"}),
            ),
        })
        with pytest.raises(DeploymentError, match="names a port twice"):
            _compile(registry, None, {"model": "TB-8"})


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


class TestEvidence:
    """A port's grade is the weakest of the facts that produced it, and
    ``capture`` is granted only where a claim matches exactly."""

    def test_the_captured_deployment_is_capture_graded(self, registry):
        inv = _compile(registry, "stacked", {"model": "TB-4M", "modules": {"A": "MOD4"}})
        assert inv.evidence == "capture"
        assert {p.evidence for p in inv.ports} == {"capture"}
        # The fixture, and what establishes each part -- a capture
        # proves the names, not what each port is.
        assert inv.evidence_refs == [
            "tests/fixtures/real/x.cfg", "TB-4M sheet", "MOD4 sheet",
        ]
        assert inv.members[0].evidence == "capture"

    def test_a_sibling_model_does_not_inherit_the_capture(self, registry):
        """The capture is of a TB-4M.  A TB-8 in the same mode is only
        as good as its documents."""
        inv = _compile(registry, "stacked", {"model": "TB-8"})
        assert inv.evidence == "vendor-doc"
        assert inv.evidence_refs == ["Testbox stacking guide", "TB-8 sheet"]

    def test_another_member_id_does_not_inherit_the_capture(self, registry):
        """The capture shows member 1.  The same model as member 2 has
        names no capture shows."""
        inv = _compile(
            registry, "stacked", {"model": "TB-4M", "id": 2, "modules": {"A": "MOD4"}},
        )
        assert inv.evidence == "vendor-doc"
        assert "capture" not in {p.evidence for p in inv.ports}

    def test_another_mode_does_not_inherit_the_capture(self):
        """The capture is of the stacked mode.  A second mode that
        also carries member ids names these ports identically -- and
        is still a deployment no capture shows."""
        data = _data()
        data["modes"]["ring"] = dict(data["modes"]["stacked"], label="ring")
        registry = DeviceModelRegistry([_family(data)])
        member = {"model": "TB-4M", "id": 1, "modules": {"A": "MOD4"}}
        stacked = _compile(registry, "stacked", member)
        ring = _compile(registry, "ring", member)
        assert ring.names() == stacked.names()
        assert (stacked.evidence, ring.evidence) == ("capture", "vendor-doc")

    def test_a_module_the_capture_does_not_show_is_graded_on_its_own(self, registry):
        """Fixed panel: captured.  A MOD1 in the bay: not in the
        capture, and its port count is only inferred."""
        inv = _compile(registry, "stacked", {"model": "TB-4M", "modules": {"A": "MOD1"}})
        assert {p.evidence for p in inv.ports if not p.module} == {"capture"}
        assert inv.port("1/A1").evidence == "inferred"
        assert inv.evidence == "inferred"
        assert "MOD1 port count is from a listing." in inv.caveats

    def test_a_stack_is_as_good_as_its_weakest_member(self, registry):
        inv = _compile(
            registry, "stacked",
            {"model": "TB-4M", "modules": {"A": "MOD4"}}, {"model": "TB-8"},
        )
        assert [m.evidence for m in inv.members] == ["capture", "vendor-doc"]
        assert inv.evidence == "vendor-doc"

    def test_an_empty_bay_does_not_drag_in_the_bays_doubt(self, registry):
        """Standalone module-port names are inferred — but a standalone
        unit with NOTHING in the bay has no such port, so nothing
        inferred was compiled in."""
        inv = _compile(registry, "standalone", {"model": "TB-4M", "modules": {"A": None}})
        assert inv.evidence == "vendor-doc"
        assert "Standalone module port names are unverified." not in inv.caveats

    def test_a_fitted_bay_takes_the_bay_naming_grade(self, registry):
        inv = _compile(registry, "standalone", {"model": "TB-4M", "modules": {"A": "MOD4"}})
        assert {p.evidence for p in inv.ports if not p.module} == {"vendor-doc"}
        assert {p.evidence for p in inv.ports if p.module} == {"inferred"}
        assert inv.evidence == "inferred"
        assert "Standalone module port names are unverified." in inv.caveats

    def test_a_part_cannot_grade_itself_capture(self):
        with pytest.raises(ValueError, match="cannot be graded `capture`"):
            Grade(grade="capture")

    def test_an_inferred_grade_must_say_what_is_unverified(self):
        with pytest.raises(ValueError, match="what is unverified"):
            Grade(grade="inferred", caveat="  ")
        assert Grade(grade="inferred", caveat="Unchecked.").grade == "inferred"

    def test_weakest_grade(self):
        assert weakest_grade(["capture", "vendor-doc"]) == "vendor-doc"
        assert weakest_grade(["capture", "inferred", "vendor-doc"]) == "inferred"
        assert weakest_grade(["capture", None]) is None
        assert weakest_grade([]) is None


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


class TestFamilySchema:
    def test_a_misspelt_field_is_an_error_not_a_silent_default(self):
        """A typo'd ``evidence`` on a target profile is ignored by
        pydantic and the profile loses its grade unnoticed.  The
        family schema forbids unknown keys instead."""
        data = _data()
        data["models"]["TB-8"]["pannel"] = {"grade": "vendor-doc"}
        with pytest.raises(ValueError, match="pannel"):
            _family(data)

    def test_the_schema_version_is_required_and_checked(self):
        data = _data()
        del data["schema"]
        with pytest.raises(ValueError, match="schema"):
            _family(data)
        data["schema"] = 2
        with pytest.raises(ValueError, match="schema"):
            _family(data)

    @pytest.mark.parametrize(
        ("field", "value", "needle"),
        [("naming", "nope", "unknown naming rule"), ("default_mode", "nope", "default_mode")],
    )
    def test_top_level_references_must_resolve(self, field, value, needle):
        data = _data()
        data[field] = value
        with pytest.raises(ValueError, match=needle):
            _family(data)

    def test_a_role_is_required_on_every_group(self):
        """A group that silently defaulted to ``access`` would turn a
        model's uplinks into access ports with every name intact."""
        data = _data()
        del data["models"]["TB-8"]["ports"][1]["role"]
        with pytest.raises(ValueError, match="role"):
            _family(data)

    def test_a_role_the_rule_cannot_name_is_refused(self):
        """AOS-S out-of-band management is the ``oobm`` context, not a
        numbered port.  A counted ``mgmt`` group would be handed the
        next free number and become port 5 of a 4-port switch."""
        data = _data()
        data["models"]["TB-4M"]["ports"].append({"role": "mgmt", "count": 1})
        with pytest.raises(ValueError, match="cannot name a 'mgmt' port"):
            _family(data)
        data = _data()
        data["modules"]["MOD4"]["ports"].append({"role": "mgmt", "count": 1})
        with pytest.raises(ValueError, match="oobm"):
            _family(data)

    @pytest.mark.parametrize(
        ("field", "value"), [("speed", "10g"), ("cage", "sfpp"), ("speed", "fast-ish")],
    )
    def test_speed_and_cage_are_closed_vocabularies(self, field, value):
        """A misspelt speed would otherwise compare as "unknown" and
        silently switch off the slower-port warning."""
        data = _data()
        data["models"]["TB-8"]["ports"][1][field] = value
        with pytest.raises(ValueError, match=field):
            _family(data)

    def test_every_speed_in_the_vocabulary_is_ranked(self):
        speeds = set(dm.PortSpeed.__args__) - {""}
        assert set(SPEED_RANK) == speeds
        assert SPEED_RANK["gig"] < SPEED_RANK["10gig"] < SPEED_RANK["40gig"]

    def test_a_bay_may_only_accept_modules_the_family_defines(self):
        data = _data()
        data["models"]["TB-4M"]["bays"]["A"]["accepts"].append("MOD99")
        with pytest.raises(ValueError, match="MOD99"):
            _family(data)

    def test_a_bay_cannot_share_a_fixed_slots_name(self):
        data = _data()
        data["models"]["TB-4M"]["ports"].append({"role": "access", "count": 2, "slot": "A"})
        with pytest.raises(ValueError, match="collide"):
            _family(data)

    def test_two_bays_cannot_differ_only_in_case(self):
        data = _data()
        data["models"]["TB-4M"]["bays"]["a"] = {"accepts": ["MOD4"]}
        with pytest.raises(ValueError, match="differs only in case"):
            _family(data)

    def test_a_module_group_cannot_choose_its_own_slot(self):
        data = _data()
        data["modules"]["MOD4"]["ports"][0]["slot"] = "B"
        with pytest.raises(ValueError, match="named by the bay"):
            _family(data)

    def test_a_model_cannot_list_a_mode_the_family_lacks(self):
        data = _data()
        data["models"]["TB-8"]["modes"] = ["vsf"]
        with pytest.raises(ValueError, match="does not define"):
            _family(data)

    def test_a_capture_must_name_a_mode_the_family_defines(self):
        data = _data()
        data["captures"][0]["mode"] = "vsf"
        with pytest.raises(ValueError, match="does not define"):
            _family(data)

    @pytest.mark.parametrize(
        "member_ids", [[4, 1], [-1, 2], [1, MAX_DEPLOYMENT_MEMBERS + 1]],
    )
    def test_incoherent_member_ranges_are_refused(self, member_ids):
        data = _data()
        data["modes"]["stacked"]["member_ids"] = member_ids
        with pytest.raises(ValueError):
            _family(data)

    def test_a_member_range_may_span_exactly_the_cap(self):
        data = _data()
        data["modes"]["stacked"]["member_ids"] = [1, MAX_DEPLOYMENT_MEMBERS]
        assert _family(data).modes["stacked"].member_limit == MAX_DEPLOYMENT_MEMBERS

    @pytest.mark.parametrize("count", [0, -1, dm._MAX_GROUP_PORTS + 1])
    def test_a_port_group_count_is_bounded(self, count):
        data = _data()
        data["models"]["TB-8"]["ports"][0]["count"] = count
        with pytest.raises(ValueError):
            _family(data)

    def test_a_port_group_may_hold_exactly_the_cap(self):
        data = _data()
        data["models"]["TB-8"]["ports"][0]["count"] = dm._MAX_GROUP_PORTS
        assert _family(data).models["TB-8"].ports[0].count == dm._MAX_GROUP_PORTS

    @pytest.mark.parametrize("member_ids", [["1", "4"], [True, 4], [1.0, 4.0]])
    def test_a_member_range_is_two_integers_and_nothing_else(self, member_ids):
        data = _data()
        data["modes"]["stacked"]["member_ids"] = member_ids
        with pytest.raises(ValueError, match="member_ids"):
            _family(data)

    @pytest.mark.parametrize("sku", ["a/b", "TB 8", "", "-x"])
    def test_a_part_number_is_a_plain_token(self, sku):
        data = _data()
        data["models"]["TB-8"]["skus"] = [sku]
        with pytest.raises(ValueError, match="must be a plain name"):
            _family(data)

    @pytest.mark.parametrize("count", ["4", 4.0, True])
    def test_a_count_is_an_integer_and_nothing_else(self, count):
        data = _data()
        data["models"]["TB-8"]["ports"][0]["count"] = count
        with pytest.raises(ValueError, match="count"):
            _family(data)

    @pytest.mark.parametrize("owner", ["models", "modules"])
    def test_the_groups_of_one_panel_or_module_are_bounded(self, owner):
        key = "TB-8" if owner == "models" else "MOD4"
        group = {"role": "uplink", "count": 1}
        data = _data()
        data[owner][key]["ports"] = [group] * dm._MAX_PORT_GROUPS
        assert len(getattr(_family(data), owner)[key].ports) == dm._MAX_PORT_GROUPS
        data[owner][key]["ports"] = [group] * (dm._MAX_PORT_GROUPS + 1)
        with pytest.raises(ValueError, match="ports"):
            _family(data)

    @pytest.mark.parametrize("value", [True, 1.0, "1"])
    def test_the_schema_number_is_the_integer(self, value):
        data = _data()
        data["schema"] = value
        with pytest.raises(ValueError, match="schema"):
            _family(data)

    @pytest.mark.parametrize(
        ("field", "value"),
        [("family", "a/b"), ("family", ""), ("vendor", "Aruba_AOSS"), ("vendor", "a/b")],
    )
    def test_a_vendor_and_a_family_are_plain_tokens(self, field, value):
        data = _data()
        data[field] = value
        with pytest.raises(ValueError, match=field):
            _family(data)

    def test_a_claim_in_a_mode_with_member_ids_must_state_them(self):
        """A default would grant ``capture`` to whichever id happened
        to be free -- an id the capture never shows."""
        data = _data()
        del data["captures"][0]["members"][0]["id"]
        with pytest.raises(ValueError, match="must state the `id`"):
            _family(data)


class TestCheckFamily:
    """Every combination a family allows is compiled when it is
    registered, so a defect is found at load and not when an operator
    first picks that combination."""

    def test_a_bay_name_the_rule_refuses_fails_at_load(self):
        data = _data()
        data["models"]["TB-4M"]["bays"] = {"AA": {"accepts": ["MOD4"]}}
        data["captures"] = []
        family = _family(data)
        with pytest.raises(DeploymentError, match="single letter"):
            check_family(family)
        with pytest.raises(DeviceModelLoadError, match="single letter"):
            DeviceModelRegistry([family])

    def test_the_combinations_compiled_at_load_are_bounded(self, monkeypatch):
        """Every bay-and-module combination of a model is compiled
        when the family loads.  That product is capped, so a file
        cannot make a start take minutes."""
        family = _family()
        check_family(family)                      # TB-4M: one bay, three choices
        monkeypatch.setattr(dm, "_MAX_BAY_COMBINATIONS", 3)
        check_family(family)
        monkeypatch.setattr(dm, "_MAX_BAY_COMBINATIONS", 2)
        with pytest.raises(DeploymentError, match="3 bay-and-module combinations"):
            check_family(family)

    def test_a_claim_in_a_mode_none_of_its_models_supports_fails_at_load(self):
        """Claims are compiled at load in their own right.  One in a
        mode no model of the family supports is never reached by
        compiling the models, and would otherwise sit in the file
        granting nothing and saying nothing."""
        data = _data()
        for model in data["models"].values():
            model["modes"] = ["standalone"]
        with pytest.raises(DeviceModelLoadError, match="does not support mode 'stacked'"):
            DeviceModelRegistry([_family(data)])

    def test_a_capture_of_a_model_the_family_lacks_fails_at_load(self):
        data = _data()
        data["captures"][0]["members"] = [{"model": "TB-404", "id": 1}]
        with pytest.raises(DeviceModelLoadError, match="no model 'TB-404'"):
            DeviceModelRegistry([_family(data)])

    def test_a_capture_with_a_module_the_bay_refuses_fails_at_load(self):
        data = _data()
        data["captures"][0]["members"] = [
            {"model": "TB-4M", "id": 1, "modules": {"A": "MOD9"}},
        ]
        with pytest.raises(DeviceModelLoadError, match="does not take 'MOD9'"):
            DeviceModelRegistry([_family(data)])

    def test_a_refused_family_leaves_the_registry_untouched(self):
        data = _data()
        data["captures"][0]["members"] = [{"model": "TB-404", "id": 1}]
        registry = DeviceModelRegistry([_family(OTHER_FAMILY_YAML)])
        with pytest.raises(DeviceModelLoadError):
            registry.add(_family(data))
        assert list(registry.families) == ["aruba_aoss/Otherbox"]
        assert registry.resolve("aruba_aoss", "TB-8") is None


class TestRegistry:
    def test_a_model_key_is_unique_across_a_vendors_families(self):
        registry = DeviceModelRegistry([_family()])
        data = _data()
        data["family"] = "Clone"
        with pytest.raises(DeviceModelLoadError, match="identifies both"):
            registry.add(_family(data))
        assert list(registry.families) == ["aruba_aoss/Testbox"]

    def test_a_sku_cannot_belong_to_two_models(self):
        data = _data()
        data["models"]["TB-4M"]["skus"].append("tb008a")
        with pytest.raises(DeviceModelLoadError, match="identifies both"):
            DeviceModelRegistry([_family(data)])

    def test_a_model_key_cannot_be_another_models_sku(self):
        """Lookup accepts a key or a SKU, so the two share one
        namespace: ``TB-8`` as some other model's part number would
        make the lookup depend on load order."""
        data = _data()
        data["models"]["TB-4M"]["skus"].append("TB-8")
        with pytest.raises(DeviceModelLoadError, match="identifies both"):
            DeviceModelRegistry([_family(data)])

    def test_the_same_family_cannot_load_twice(self):
        registry = DeviceModelRegistry([_family()])
        with pytest.raises(DeviceModelLoadError, match="already loaded and is not replaced"):
            registry.add(_family())

    def test_lookup(self, registry):
        assert registry.resolve("aruba_aoss", "TB-8")[1].model == "TB-8"
        assert registry.resolve("aruba_aoss", " tb004m ")[1].model == "TB-4M"
        assert registry.resolve("aruba_aoss", "nope") is None
        assert registry.resolve("cisco_iosxe", "TB-8") is None
        assert registry.model_keys("aruba_aoss") == ["TB-8", "TB-4M", "OB-2"]
        assert len(registry) == 2


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------


class TestLoader:
    def test_keys_are_backfilled(self, tmp_path: Path):
        path = tmp_path / "testbox.yaml"
        path.write_text(FAMILY_YAML, encoding="utf-8")
        family = load_family_file(path)
        assert family.key == "aruba_aoss/Testbox"
        assert family.models["TB-8"].model == "TB-8"
        assert family.modules["MOD4"].sku == "MOD4"

    @pytest.mark.parametrize(
        "text",
        [
            "- just\n- a list\n",
            "vendor: [unclosed",
            FAMILY_YAML.replace("models:", "models: [1, 2]\nignored:", 1),
            FAMILY_YAML.replace("naming: aoss", "naming: aoss\nnamming: aoss", 1),
        ],
    )
    def test_a_bad_file_raises_with_its_path(self, tmp_path: Path, text: str):
        path = tmp_path / "bad.yaml"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(DeviceModelLoadError, match="bad.yaml"):
            load_family_file(path)

    def test_a_repeated_key_is_an_error_not_last_one_wins(self, tmp_path: Path):
        """Plain YAML loading keeps the LAST of two equal keys.  A
        model block pasted twice — a merge artefact — would silently
        replace the first with whatever the second says."""
        duplicate = FAMILY_YAML.replace(
            "captures:",
            "  TB-8:\n"
            "    panel: {grade: vendor-doc}\n"
            "    ports:\n"
            "      - {role: access, count: 2}\n"
            "captures:",
        )
        path = tmp_path / "dup.yaml"
        path.write_text(duplicate, encoding="utf-8")
        with pytest.raises(DeviceModelLoadError, match="duplicate key 'TB-8'"):
            load_family_file(path)

    @pytest.mark.parametrize(
        ("content", "needle"),
        [
            (FAMILY_YAML.encode("utf-16"), "cannot be read as UTF-8"),
            (FAMILY_YAML.encode("utf-8") + b"# caf\xe9\n", "cannot be read as UTF-8"),
            (b"1: x\n" + FAMILY_YAML.encode("utf-8"), "schema validation failed"),
            (b"models: &m {x: *m}\n", "aliases"),
            (b"a: &a [1]\nb: *a\n", "aliases"),
            (FAMILY_YAML.replace("  TB-8:", "  yes:", 1).encode(), "must be a plain name"),
            (FAMILY_YAML.replace("  TB-8:", "  0755:", 1).encode(), "must be a plain name"),
            (FAMILY_YAML.replace("  TB-8:", "  'a/b':", 1).encode(), "must be a plain name"),
            (FAMILY_YAML.replace("  MOD1:", "  ~:", 1).encode(), "must be a plain name"),
        ],
    )
    def test_every_kind_of_bad_file_is_the_one_load_error(
        self, tmp_path: Path, content: bytes, needle: str,
    ):
        """A caller that skips a bad file catches ``DeviceModelLoadError``
        and nothing else, so nothing else may escape: not a decode
        error, not a ``TypeError`` for a non-string key, not the
        recursion of a self-referential alias."""
        path = tmp_path / "bad.yaml"
        path.write_bytes(content)
        with pytest.raises(DeviceModelLoadError, match=needle):
            load_family_file(path)

    def test_a_directory_named_like_a_file_is_a_load_error(self, tmp_path: Path):
        (tmp_path / "folder.yaml").mkdir()
        with pytest.raises(DeviceModelLoadError, match="cannot be read"):
            load_family_file(tmp_path / "folder.yaml")

    def test_no_bad_file_can_stop_the_directory_loading(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """The contract the application start relies on.  The files
        here are ones an operator can produce by accident (Notepad's
        "Unicode" is UTF-16) plus a failure nobody listed."""
        (tmp_path / "a_good.yaml").write_text(FAMILY_YAML, encoding="utf-8")
        (tmp_path / "b_utf16.yaml").write_bytes(OTHER_FAMILY_YAML.encode("utf-16"))
        (tmp_path / "c_latin1.yaml").write_bytes(b"# caf\xe9\n")
        (tmp_path / "d_folder.yaml").mkdir()
        (tmp_path / "e_intkey.yaml").write_bytes(b"1: x\n")
        (tmp_path / "f_alias.yaml").write_bytes(b"models: &m {x: *m}\n")
        (tmp_path / "z_other.yaml").write_text(OTHER_FAMILY_YAML, encoding="utf-8")
        real = dm.load_family_file

        def flaky(path: Path) -> FamilyDef:
            if path.name == "z_other.yaml":
                raise RuntimeError("something nobody listed")
            return real(path)

        monkeypatch.setattr(dm, "load_family_file", flaky)
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            registry = load_model_families_dir(tmp_path)
        assert list(registry.families) == ["aruba_aoss/Testbox"]
        text = caplog.text
        for name in ("b_utf16", "c_latin1", "d_folder", "e_intkey", "f_alias"):
            assert f"skip {name}.yaml" in text
        assert "skip z_other.yaml: RuntimeError: something nobody listed" in text

    def test_the_directory_loader_skips_a_bad_file_and_says_so(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ):
        (tmp_path / "a_good.yaml").write_text(FAMILY_YAML, encoding="utf-8")
        (tmp_path / "b_bad.yaml").write_text("vendor: [unclosed", encoding="utf-8")
        # The same family key with different contents: a conflict.
        (tmp_path / "c_dup.yaml").write_text(
            FAMILY_YAML.replace("count: 8,", "count: 6,"), encoding="utf-8",
        )
        (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            registry = load_model_families_dir(tmp_path)
        assert list(registry.families) == ["aruba_aoss/Testbox"]
        skipped = [r.getMessage() for r in caplog.records]
        assert any("b_bad.yaml" in m for m in skipped)
        assert any(
            "c_dup.yaml" in m and "already loaded and is not replaced" in m
            for m in skipped
        )

    def test_a_family_saved_as_yml_is_said_to_be_ignored(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ):
        """The loader and the wheel both match ``*.yaml``.  Loading
        nothing and logging "0 new family file(s)" would read as
        "there is no such family"."""
        (tmp_path / "testbox.yml").write_text(FAMILY_YAML, encoding="utf-8")
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            registry = load_model_families_dir(tmp_path)
        assert len(registry) == 0
        assert "ignored testbox.yml" in caplog.text

    def test_a_missing_directory_is_an_empty_registry(self, tmp_path: Path):
        registry = load_model_families_dir(tmp_path / "absent")
        assert len(registry) == 0


class TestATextIsReadOnce:
    """Each start of the application loads every shipped family, and
    the integration tier starts one for each test: read anew each
    time, the shipped library ran that tier past its time limit.  The
    YAML of a text is read once; nothing else about a load changes."""

    @staticmethod
    def _counting(monkeypatch: pytest.MonkeyPatch) -> list[str]:
        dm._read_family_yaml.cache_clear()
        reads: list[str] = []
        real = dm.yaml.compose

        def compose(raw, *args, **kwargs):
            reads.append(raw)
            return real(raw, *args, **kwargs)

        monkeypatch.setattr(dm.yaml, "compose", compose)
        return reads

    def test_the_same_text_is_read_once(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        reads = self._counting(monkeypatch)
        (tmp_path / "a.yaml").write_text(FAMILY_YAML, encoding="utf-8")
        (tmp_path / "b").mkdir()
        (tmp_path / "b" / "same.yaml").write_text(FAMILY_YAML, encoding="utf-8")
        first = load_family_file(tmp_path / "a.yaml")
        again = load_family_file(tmp_path / "a.yaml")
        elsewhere = load_family_file(tmp_path / "b" / "same.yaml")
        assert reads == [FAMILY_YAML]
        assert first == again == elsewhere

    def test_a_changed_text_is_read_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ):
        """Keyed by the text, not the path or its time: a file
        rewritten within one tick of the clock is not served stale."""
        reads = self._counting(monkeypatch)
        path = tmp_path / "testbox.yaml"
        path.write_text(FAMILY_YAML, encoding="utf-8")
        before = load_family_file(path)
        changed = FAMILY_YAML.replace("count: 8,", "count: 6,", 1)
        assert changed != FAMILY_YAML
        path.write_text(changed, encoding="utf-8")
        after = load_family_file(path)
        assert reads == [FAMILY_YAML, changed]
        assert before != after

    def test_no_load_shares_data_with_another(self, tmp_path: Path):
        """The kept data is copied before it is changed: what one load
        is given, another is not."""
        dm._read_family_yaml.cache_clear()
        path = tmp_path / "testbox.yaml"
        path.write_text(FAMILY_YAML, encoding="utf-8")
        load_family_file(path)
        load_family_file(path)
        # The loader writes each model's key into its entry; on the
        # kept data itself, that would be seen here.
        assert dm._read_family_yaml(FAMILY_YAML)[1] == yaml.safe_load(FAMILY_YAML)

    @pytest.mark.parametrize(
        ("content", "needle"),
        [
            ("models: &m {x: *m}\n", "aliases"),
            ("vendor: [unclosed", "YAML parse error"),
            (FAMILY_YAML.replace("captures:", "  TB-8: {}\ncaptures:"), "duplicate key"),
        ],
    )
    def test_a_bad_text_is_refused_every_time(
        self, tmp_path: Path, content: str, needle: str,
    ):
        """Nothing is kept for a text that fails, and the second load
        is refused as the first was, with its own path."""
        dm._read_family_yaml.cache_clear()
        for name in ("one.yaml", "two.yaml"):
            path = tmp_path / name
            path.write_text(content, encoding="utf-8")
            with pytest.raises(DeviceModelLoadError, match=needle) as caught:
                load_family_file(path)
            assert name in str(caught.value)

    def test_the_shipped_library_is_read_once_a_process(
        self, monkeypatch: pytest.MonkeyPatch,
    ):
        """What the integration tier needs: a second registry costs no
        YAML reading at all."""
        dm.load_model_families(Path("no-such-definitions-dir"))
        reads = self._counting(monkeypatch)
        dm.load_model_families(Path("no-such-definitions-dir"))
        first = len(reads)
        assert first > 0
        dm.load_model_families(Path("no-such-definitions-dir"))
        assert len(reads) == first


class TestOverlay:
    """An operator's own families are laid over the shipped ones.  An
    overlay can ADD; it can never silently replace."""

    def _dirs(self, tmp_path: Path) -> tuple[Path, Path]:
        shipped, custom = tmp_path / "shipped", tmp_path / "custom"
        shipped.mkdir()
        custom.mkdir()
        (shipped / "testbox.yaml").write_text(FAMILY_YAML, encoding="utf-8")
        return shipped, custom

    def test_an_overlay_adds_a_family(self, tmp_path: Path):
        shipped, custom = self._dirs(tmp_path)
        (custom / "otherbox.yaml").write_text(OTHER_FAMILY_YAML, encoding="utf-8")
        registry = load_model_families_dir(shipped)
        assert load_model_families_dir(custom, into=registry) is registry
        assert list(registry.families) == [
            "aruba_aoss/Testbox", "aruba_aoss/Otherbox",
        ]

    def test_an_identical_copy_is_skipped_without_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ):
        """A desktop install keeps a copy of the shipped library beside
        the executable; that must not log a refusal per family on every
        start."""
        shipped, custom = self._dirs(tmp_path)
        (custom / "testbox.yaml").write_text(FAMILY_YAML, encoding="utf-8")
        registry = load_model_families_dir(shipped)
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            load_model_families_dir(custom, into=registry)
        assert list(registry.families) == ["aruba_aoss/Testbox"]
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_a_changed_copy_cannot_replace_the_shipped_family(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ):
        shipped, custom = self._dirs(tmp_path)
        (custom / "testbox.yaml").write_text(
            FAMILY_YAML.replace("count: 8,", "count: 6,"), encoding="utf-8",
        )
        registry = load_model_families_dir(shipped)
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            load_model_families_dir(custom, into=registry)
        assert "is already loaded and is not replaced" in caplog.text
        inv = _compile(registry, None, {"model": "TB-8"})
        assert len(inv.names(role="access")) == 8

    def test_an_overlay_cannot_add_a_model_to_a_shipped_family(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ):
        """An overlay adds FAMILIES.  A copy of a shipped family with
        one model appended is the same family key with other
        contents: refused whole, and the new model does not resolve."""
        shipped, custom = self._dirs(tmp_path)
        (custom / "testbox.yaml").write_text(
            FAMILY_YAML.replace(
                "captures:",
                "  TB-NEW:\n"
                "    panel: {grade: vendor-doc}\n"
                "    ports:\n"
                "      - {role: access, count: 2}\n"
                "captures:",
            ),
            encoding="utf-8",
        )
        registry = load_model_families_dir(shipped)
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            load_model_families_dir(custom, into=registry)
        assert "is already loaded and is not replaced" in caplog.text
        assert registry.resolve("aruba_aoss", "TB-NEW") is None

    def test_a_missing_shipped_directory_is_a_warning_not_a_shrug(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ):
        """The shipped families are package data: their directory not
        being there is a packaging fault, and must not look like the
        optional operator directory being absent."""
        import netcanon.definitions as definitions

        monkeypatch.setattr(definitions, "LIBRARY_DIR", tmp_path / "no-library")
        custom = tmp_path / "defs"
        (custom / "model_families").mkdir(parents=True)
        (custom / "model_families" / "testbox.yaml").write_text(
            FAMILY_YAML, encoding="utf-8",
        )
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            registry = dm.load_model_families(custom)
        assert list(registry.families) == ["aruba_aoss/Testbox"]
        assert "shipped with netcanon were not found" in caplog.text

    def test_the_application_registry_always_has_the_shipped_families(
        self, tmp_path: Path,
    ):
        """An operator who points the definitions directory somewhere
        else — to keep their own backup definitions — has no
        ``model_families/`` there.  They keep the shipped ones."""
        registry = dm.load_model_families(tmp_path)
        assert "aruba_aoss/2930F" in registry.families
        (tmp_path / "model_families").mkdir()
        (tmp_path / "model_families" / "testbox.yaml").write_text(
            FAMILY_YAML, encoding="utf-8",
        )
        overlaid = dm.load_model_families(tmp_path)
        assert {"aruba_aoss/2930F", "aruba_aoss/Testbox"} <= set(overlaid.families)

    def test_the_shipped_directory_is_not_laid_over_itself(
        self, caplog: pytest.LogCaptureFixture,
    ):
        with caplog.at_level(logging.DEBUG, logger=dm.logger.name):
            dm.load_model_families(LIBRARY_DIR)
        assert "already loaded" not in caplog.text


# ---------------------------------------------------------------------------
# Legacy target profiles, read as inventories
# ---------------------------------------------------------------------------


class TestInventoryFromProfile:
    PROFILES = load_profiles_dir(LIBRARY_DIR / "target_profiles")

    def test_names_are_verbatim_and_roles_come_from_kind(self):
        profile = self.PROFILES["aruba_aoss/2930F-48G"]
        inv = inventory_from_profile(profile)
        assert inv.names() == profile.port_ids()
        assert inv.names(role="access") == [str(n) for n in range(1, 49)]
        assert inv.names(role="uplink") == ["49", "50", "51", "52"]
        assert [p.ordinal for p in inv.ports if p.role == "uplink"] == [0, 1, 2, 3]
        assert {p.member_rank for p in inv.ports} == {0}

    def test_it_says_it_is_a_legacy_read(self):
        """The order is the profile's YAML list order, which nobody has
        vouched for as faceplate order, and the member id is not known
        separately from the name."""
        profile = self.PROFILES["aruba_aoss/3810M-48G-PoEP"]
        inv = inventory_from_profile(profile)
        assert inv.origin == "legacy-profile"
        assert inv.family == "" and inv.mode == ""
        assert inv.mode_label == profile.deployment_state
        assert {p.member_id for p in inv.ports} == {None}
        assert inv.members[0].model == "3810M-48G-PoEP"

    def test_provenance_is_the_profiles_own(self):
        profile = self.PROFILES["aruba_aoss/2930F-48G"]
        inv = inventory_from_profile(profile)
        assert inv.vendor == "aruba_aoss"
        assert inv.evidence == profile.evidence == "capture"
        assert {p.evidence for p in inv.ports} == {"capture"}
        assert inv.evidence_refs == [profile.evidence_ref]
        assert inv.caveats == [profile.caveat]
        assert profile.deployment_state in inv.description

    def test_an_ungraded_profile_stays_ungraded(self):
        ungraded = next(p for p in self.PROFILES.values() if p.evidence is None)
        inv = inventory_from_profile(ungraded)
        assert inv.evidence is None
        assert inv.caveats == []

    def test_the_cage_is_not_invented_from_the_sfp_flag(self):
        """``sfp: true`` on a profile means "a pluggable cage of some
        kind" — this one is a QSFP+.  Saying ``sfp`` would be a made-up
        fact."""
        profile = self.PROFILES["aruba_aoss/3810M-24G-PoEP"]
        port = inventory_from_profile(profile, "JL078A").port("1/A1")
        assert (port.speed, port.cage) == ("40gig", "")
        assert "QSFP+" in port.notes

    def test_module_choice_follows_effective_ports(self):
        """Same semantics as the profile API: no choice means the
        default module, an unknown SKU means chassis only."""
        profile = self.PROFILES["aruba_aoss/3810M-48G-PoEP"]
        default = inventory_from_profile(profile)
        assert default.names() == profile.port_ids()
        assert default.names(role="uplink") == ["1/A1", "1/A2", "1/A3", "1/A4"]
        assert default.port("1/A1").module == "JL083A"
        qsfp = inventory_from_profile(profile, "JL078A")
        assert qsfp.names(role="uplink") == ["1/A1"]
        assert qsfp.names() == profile.port_ids(module_sku="JL078A")
        bare = inventory_from_profile(profile, "NOT-A-MODULE")
        assert bare.names(role="uplink") == []
        assert bare.names() == [p.id for p in profile.ports]

    def test_a_console_port_is_not_an_inventory_port(self):
        profile = TargetProfile(
            vendor="x", model="y",
            ports=[
                {"id": "1", "kind": "physical"},
                {"id": "con0", "kind": "console"},
                {"id": "mgmt0", "kind": "mgmt"},
            ],
        )
        inv = inventory_from_profile(profile)
        assert inv.names() == ["1", "mgmt0"]
        assert inv.port("mgmt0").role == "mgmt"
        assert [p.index for p in inv.ports] == [0, 2]
        # No member owns a management port, as no member of a stack
        # owns its one management interface: the two pair.
        assert [p.member_rank for p in inv.ports] == [0, None]

    def test_a_profile_with_no_ports_is_an_empty_ungraded_inventory(self):
        """``opnsense/Generic`` lists no ports.  That means "not
        modelled", and must not read as a graded, zero-port device."""
        profile = TargetProfile(vendor="x", model="y", evidence="vendor-doc")
        inv = inventory_from_profile(profile)
        assert inv.ports == []
        assert inv.evidence is None

    def test_every_shipped_profile_reads_without_a_duplicate_name(self):
        for key, profile in self.PROFILES.items():
            for sku in [None, *profile.module_skus()]:
                names = inventory_from_profile(profile, sku).names()
                assert len(names) == len(set(names)), (key, sku)


class TestUnprovenClaims:
    """``capture`` means a test re-proves the claim against a committed
    fixture on every run.  A claim nothing re-proves -- any claim in an
    operator's own family file -- names a fixture nobody reads, so it
    grants nothing."""

    @pytest.fixture(autouse=True)
    def _not_proven(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            dm, "PROVEN_CAPTURE_CLAIMS", dm.PROVEN_CAPTURE_CLAIMS - {TESTBOX_CLAIM},
        )

    def test_it_grants_no_capture_grade(self, registry):
        inv = _compile(registry, "stacked", {"model": "TB-4M", "modules": {"A": "MOD4"}})
        assert inv.evidence == "vendor-doc"
        assert "capture" not in {p.evidence for p in inv.ports}
        assert "tests/fixtures/real/x.cfg" not in inv.evidence_refs

    def test_it_cannot_retire_an_inferred_caveat(self):
        data = _data()
        data["models"]["TB-4M"]["panel"] = {
            "grade": "inferred", "caveat": "TB-4M panel is a guess.",
        }
        registry = DeviceModelRegistry([_family(data)])
        inv = _compile(registry, "stacked", {"model": "TB-4M", "modules": {"A": "MOD4"}})
        assert inv.evidence == "inferred"
        assert "TB-4M panel is a guess." in inv.caveats

    def test_the_directory_loader_says_which_claims_grant_nothing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture,
    ):
        (tmp_path / "testbox.yaml").write_text(FAMILY_YAML, encoding="utf-8")
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            registry = load_model_families_dir(tmp_path)
        assert list(registry.families) == ["aruba_aoss/Testbox"]
        assert "1 capture claim(s) are not re-proven" in caplog.text
        assert "tests/fixtures/real/x.cfg" in caplog.text


class TestAClaimIsTheWholeClaim:
    """What is trusted is one claim in full: this fixture, this
    mode, these members with these modules."""

    def test_the_same_members_cited_from_another_fixture_grant_nothing(self):
        data = _data()
        data["captures"][0]["fixture"] = "tests/fixtures/real/another.cfg"
        registry = DeviceModelRegistry([_family(data)])
        inv = _compile(registry, "stacked", {"model": "TB-4M", "id": 1, "modules": {"A": "MOD4"}})
        assert inv.evidence == "vendor-doc"
        assert "tests/fixtures/real/another.cfg" not in inv.evidence_refs

    def test_a_bay_the_capture_shows_empty_proves_nothing_about_a_module(self, monkeypatch):
        """A claim for the chassis with the bay empty.  The panel is
        proven; a module fitted to the bay is not, although the
        model and member match."""
        data = _data()
        data["captures"][0]["members"] = [{"model": "TB-4M", "id": 1, "modules": {"A": None}}]
        claim = ("aruba_aoss/Testbox", "tests/fixtures/real/x.cfg", "stacked", (("TB-4M", 1, ()),))
        monkeypatch.setattr(dm, "PROVEN_CAPTURE_CLAIMS", dm.PROVEN_CAPTURE_CLAIMS | {claim})
        registry = DeviceModelRegistry([_family(data)])
        inv = _compile(registry, "stacked", {"model": "TB-4M", "id": 1, "modules": {"A": "MOD4"}})
        grades = {port.name: port.evidence for port in inv.ports}
        assert grades["1/1"] == "capture" and grades["1/A1"] == "vendor-doc"

    def test_a_claim_that_does_not_compile_fails_the_family(self):
        """A claim is compiled when its family loads, so one that
        names a member number outside the mode is found then, not
        when somebody declares that deployment."""
        data = _data()
        data["captures"][0]["members"] = [{"model": "TB-4M", "id": 9, "modules": {"A": "MOD4"}}]
        with pytest.raises(Exception, match="9"):
            check_family(_family(data))


class TestWhatACaptureProves:
    """Names, and nothing else: it retires the caveat of the naming fact
    and keeps the caveat of the panel or module fact."""

    def _registry(self) -> DeviceModelRegistry:
        data = _data()
        data["modes"]["stacked"]["naming"]["caveat"] = "Stacked names are taken on trust."
        data["models"]["TB-4M"]["panel"] = {
            "grade": "inferred", "caveat": "TB-4M port roles are a guess.",
        }
        return DeviceModelRegistry([_family(data)])

    def test_the_names_are_proven_and_the_naming_caveat_goes(self):
        inv = _compile(self._registry(), "stacked", {"model": "TB-4M", "modules": {"A": "MOD4"}})
        assert inv.evidence == "capture"
        assert "Stacked names are taken on trust." not in inv.caveats

    def test_the_panel_caveat_stays(self):
        """That a port is an access port is a fact about the panel; no
        config shows it."""
        inv = _compile(self._registry(), "stacked", {"model": "TB-4M", "modules": {"A": "MOD4"}})
        assert "TB-4M port roles are a guess." in inv.caveats

    def test_a_deployment_the_claim_does_not_cover_keeps_both(self):
        inv = _compile(self._registry(), "stacked", {"model": "TB-8"})
        assert "Stacked names are taken on trust." in inv.caveats


class TestDeclarationsAreBounded:
    """What a request carries selects from loaded data.  It is typed
    strictly and bounded, so a declaration cannot be read as something
    the client did not say, nor made arbitrarily large."""

    @pytest.mark.parametrize("member_id", ["2", 2.0, True])
    def test_a_member_id_is_an_integer_and_nothing_else(self, member_id):
        with pytest.raises(ValueError, match="id"):
            MemberSpec(model="TB-8", id=member_id)
        assert MemberSpec(model="TB-8", id=2).id == 2

    def test_a_deployment_holds_at_most_the_member_cap(self):
        member = {"model": "TB-8"}
        full = DeploymentSpec(members=[member] * MAX_DEPLOYMENT_MEMBERS)
        assert len(full.members) == MAX_DEPLOYMENT_MEMBERS
        with pytest.raises(ValueError, match="members"):
            DeploymentSpec(members=[member] * (MAX_DEPLOYMENT_MEMBERS + 1))

    def test_names_and_bays_are_bounded(self):
        assert MemberSpec(model="m" * MAX_DECLARED_NAME).model
        with pytest.raises(ValueError, match="model"):
            MemberSpec(model="m" * (MAX_DECLARED_NAME + 1))
        bays = {f"B{n}": "MOD4" for n in range(MAX_DECLARED_BAYS + 1)}
        with pytest.raises(ValueError, match="modules"):
            MemberSpec(model="TB-8", modules=bays)
        with pytest.raises(ValueError, match="mode"):
            DeploymentSpec(mode="m" * (MAX_DECLARED_NAME + 1), members=[{"model": "TB-8"}])
