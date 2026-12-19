"""Source-device detection — what a config says it came from, and the proposal built on it.

Two layers, tested apart:

* a vendor's **detector** reads the lines that state the hardware --
  AOS-S's, AOS-CX's, the Catalyst's (IOS-XE), EOS's and RouterOS's.  Each is pinned
  on short configs written for the purpose (every stanza form the
  vendor's guides and real captures show) and on the committed captures;
* :func:`propose_deployment` resolves a detection against the model
  registry and checks it against the port names the config uses.

The detector must agree with the capture claims.  A claim says, by
hand, which deployment a committed capture is of; the detector says
the same thing by reading the capture.  If the two ever differ, one of
them is wrong about a real device.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import pytest

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration import deployment_detect
from netcanon.migration.canonical import port_names as port_names_module
from netcanon.migration.codecs.arista_eos import deployment_detect as eos_detect
from netcanon.migration.codecs.aruba_aoscx import deployment_detect as aoscx_detect
from netcanon.migration.codecs.aruba_aoss import deployment_detect as aoss_deployment_detect
from netcanon.migration.codecs.aruba_aoss.deployment_detect import detect_deployment
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.cisco_iosxe_cli import deployment_detect as catalyst_detect
from netcanon.migration.codecs.fortigate_cli import deployment_detect as fortigate_detect
from netcanon.migration.codecs.mikrotik_routeros import deployment_detect as routeros_detect
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.deployment_detect import (
    MAX_EVIDENCE_LINES,
    MAX_MISSING_PORTS,
    MAX_NOTE_LENGTH,
    MAX_NOTES,
    NO_MODEL_STATED,
    detection_vendors,
    propose_deployment,
)
from netcanon.migration.device_models import (
    Deployment,
    DeviceModelRegistry,
    FamilyDef,
    compile_deployment,
    load_model_families_dir,
)
from netcanon.models.migration import MigrationJobStatus
from netcanon.models.port_inventory import (
    MAX_DECLARED_BAYS,
    MAX_DEPLOYMENT_MEMBERS,
    DeploymentProposal,
    DetectedDeployment,
    DetectedMember,
)
from netcanon.services.migration_pipeline import run_plan_with_models

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
REGISTRY = load_model_families_dir(LIBRARY_DIR / "model_families")
AOSS = get_codec("aruba_aoss")
FIXTURES = REPO_ROOT / "tests/fixtures/real/aruba_aoss"


def _capture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


CAPTURE_2930F_48 = _capture("hpe_community_2930f_wc1607_intervlan.cfg")
CAPTURE_2930F_8 = _capture("hpe_community_2930f_wc1610_dhcp_server.cfg")
CAPTURE_2930M = _capture("user_contrib_2930m_wc1611.cfg")

# None of the addresses below is a real device's: aabbcc-... is a
# placeholder in the AOS-S MAC notation.
STANDALONE = """; JL322A Configuration Editor; Created on release #WC.16.07.0003
; Ver #14:01.4f.f8.1d.9b.3f.bf.bb.ef.7c.59.fc.6b.fb.9f.fc.ff.ff.37.ef:02
hostname "sw"
module 1 type jl322a
flexible-module A type JL083A
vlan 1
   name "DEFAULT_VLAN"
   untagged 1-48,A1-A4
   exit
"""

STACKED = """; hpStack_WC Configuration Editor; Created on release #WC.16.07.0003
hostname "stack"
stacking
   member 1 type "JL322A" mac-address aabbcc-000001
   member 1 priority 200
   member 1 flexible-module A type JL083A
   member 2 type "R0M67A" mac-address aabbcc-000002
   member 2 flexible-module A type JL078A
   exit
vlan 1
   name "DEFAULT_VLAN"
   untagged 1/1-1/48,1/A1-1/A4,2/1-2/48,2/A1
   exit
"""

VSF = """; hpStack_WC Configuration Editor; Created on release #WC.16.06.0006
hostname "fabric"
vsf
   enable domain 1
   member 1
      type "JL557A" mac-address aabbcc-000011
      priority 200
      link 1 1/1-1/4
      exit
   member 3
      type "JL262A" mac-address aabbcc-000013
      link 1 3/49
      exit
   port-speed 1g
   exit
vlan 1
   name "DEFAULT_VLAN"
   untagged 1/5-1/52,3/1-3/48,3/50-3/52
   exit
"""


#: Which codec reads a vendor's configs.  A vendor that gains a
#: detector has to be named here: the tests that walk every detector
#: fail until it is.
_CODEC_OF = {
    "aruba_aoss": "aruba_aoss", "aruba_aoscx": "aruba_aoscx",
    "cisco_iosxe": "cisco_iosxe_cli", "arista_eos": "arista_eos",
    "mikrotik_routeros": "mikrotik_routeros",
    "fortigate": "fortigate_cli",
}

#: The words a vendor's detector reports as ``fabric``: its configs'
#: own names for the stanza a stack's members are in.
_STANZA_WORDS = {
    "aruba_aoss": ("stacking", "vsf"), "aruba_aoscx": ("vsf",),
    "cisco_iosxe": ("switch",),
    # An Arista fixed switch stands alone: no stanza, no member number.
    "arista_eos": (),
    # RouterOS names no member and no slot.
    "mikrotik_routeros": (),
    # Nor does FortiOS: an HA cluster's units have the same names.
    "fortigate": (),
}

_T = TypeVar("_T")


def _members(detected: DetectedDeployment) -> list[tuple[int | None, str, dict[str, str]]]:
    return [(m.id, m.part, m.modules) for m in detected.members]


def _within(seconds: float, call: Callable[[], _T]) -> _T:
    """Run *call*, and fail if it is slow twice.

    The clock is the wall's, on a machine doing other things: one slow
    reading is the machine, two are the code.  A reading several times
    over is not asked for again -- work that grows with the square of
    the text takes minutes, and a second run of it holds the job.
    """
    took = 0.0
    for _ in range(2):
        started = time.perf_counter()
        result = call()
        took = time.perf_counter() - started
        if took < seconds:
            return result
        if took >= 4 * seconds:
            break
    raise AssertionError(f"took {took:.1f} s; work that fits the length of this text is milliseconds")


# ---------------------------------------------------------------------------
# The AOS-S detector
# ---------------------------------------------------------------------------


class TestAossDetector:
    def test_a_switch_that_is_not_stacked(self) -> None:
        """The banner and the ``module 1`` line carry the chassis part
        number; the bay is a top-level line."""
        detected = detect_deployment(STANDALONE)
        assert detected.fabric == ""
        assert _members(detected) == [(None, "JL322A", {"A": "JL083A"})]
        assert detected.evidence == [
            "; JL322A Configuration Editor",
            "module 1 type jl322a",
            "flexible-module A type JL083A",
        ]

    def test_backplane_stacking(self) -> None:
        """Each member's model and module are in the ``stacking``
        stanza; the banner names no model at all."""
        detected = detect_deployment(STACKED)
        assert detected.fabric == "stacking"
        assert _members(detected) == [
            (1, "JL322A", {"A": "JL083A"}),
            (2, "R0M67A", {"A": "JL078A"}),
        ]

    def test_vsf_nests_each_member(self) -> None:
        """A member's type is on its own line inside a ``member N``
        block, and member ids need not be consecutive."""
        detected = detect_deployment(VSF)
        assert detected.fabric == "vsf"
        assert _members(detected) == [(1, "JL557A", {}), (3, "JL262A", {})]
        # A nested type line does not say whose it is; the evidence does.
        assert detected.evidence == [
            "; hpStack_WC Configuration Editor", "vsf",
            'member 1: type "JL557A"', 'member 3: type "JL262A"',
        ]

    def test_a_part_number_need_not_start_with_j(self) -> None:
        """R0M67A and R0M68A are 2930M chassis.  Each way a part is
        read has to take one: the banner alone, the ``module 1`` line,
        and a member line of a stanza."""
        banner_only = '; R0M68A Configuration Editor; Created on release #WC.16.07.0003\nhostname "sw"\n'
        assert _members(detect_deployment(banner_only)) == [(None, "R0M68A", {})]
        module_line = STANDALONE.replace("JL322A", "R0M68A").replace("jl322a", "r0m68a")
        assert _members(detect_deployment(module_line))[0][1] == "R0M68A"
        assert _members(detect_deployment(STACKED))[1][:2] == (2, "R0M67A")

    def test_the_banner_alone_is_enough_for_a_standalone_switch(self) -> None:
        text = STANDALONE.replace("module 1 type jl322a\n", "")
        assert _members(detect_deployment(text)) == [(None, "JL322A", {"A": "JL083A"})]

    @pytest.mark.parametrize("banner", ["hpStack_WC", "Stack_WC"])
    def test_both_spellings_of_the_stack_banner(self, banner: str) -> None:
        """The committed stacked capture says ``hpStack_WC``; HPE's
        guides print ``Stack_WC`` in places.  Neither is a part number."""
        text = STACKED.replace("hpStack_WC", banner)
        assert _members(detect_deployment(text))[0] == (1, "JL322A", {"A": "JL083A"})

    @pytest.mark.parametrize("banner", ["hpStack_WC", "Stack_WC", "hpStack_KB", "HPSTACK_WC"])
    def test_a_stack_banner_with_the_stanza_cut_off_states_nothing(self, banner: str) -> None:
        """The stack banner carries no model.  Without the stanza the
        text does not say what it came from.  That is reported as a
        detection with no members and the reason, not as "this config
        states nothing"."""
        text = f"; {banner} Configuration Editor; Created on release #WC.16.10.0015\nvlan 1\n   exit\n"
        detected = detect_deployment(text)
        assert detected.members == []
        assert "names no model" in detected.notes[0]

    def test_a_fabric_stanza_that_names_no_member(self) -> None:
        detected = detect_deployment("vsf\n   enable domain 1\n   exit\n")
        assert (detected.fabric, detected.members) == ("vsf", [])
        assert "no line in it names a member" in detected.notes[0]

    @pytest.mark.parametrize("text", ["", "hostname x\n", "vlan 1\n   untagged 1-48\n   exit\n"])
    def test_text_that_states_no_device(self, text: str) -> None:
        assert detect_deployment(text) is None

    def test_windows_line_endings(self) -> None:
        for text in (STANDALONE, STACKED, VSF):
            assert _members(detect_deployment(text.replace("\n", "\r\n"))) == (
                _members(detect_deployment(text))
            )

    def test_a_mac_address_never_reaches_the_evidence(self) -> None:
        """A member's MAC identifies one physical device.  The evidence
        lines are shown to an operator and may be logged."""
        for text in (STACKED, VSF, CAPTURE_2930M):
            detected = detect_deployment(text)
            assert detected.evidence
            assert not [line for line in detected.evidence if "mac-address" in line]
            assert not [line for line in detected.evidence if "aabbcc" in line]
            assert not [line for line in detected.evidence if _MAC_SHAPE.search(line)]

    def test_the_notes_say_what_the_lines_do_not_prove(self) -> None:
        stacked = detect_deployment(STACKED).notes
        assert any("provisioned for" in n and "member" in n for n in stacked)
        assert any("does not show that a module is fitted" in n for n in stacked)
        assert detect_deployment(STANDALONE.replace("flexible-module A type JL083A\n", "")).notes == []

    def test_a_modular_chassis_is_said_to_be_one(self) -> None:
        detected = detect_deployment(_capture("hpe_community_5406rzl2_kb1515.cfg"))
        assert _members(detected) == [(None, "J9850A", {})]
        assert any("modular chassis" in n for n in detected.notes)

    def test_a_banner_that_disagrees_with_the_module_line(self) -> None:
        text = STANDALONE.replace("module 1 type jl322a", "module 1 type jl321a")
        detected = detect_deployment(text)
        assert _members(detected)[0][1] == "JL321A"
        assert "banner says JL322A" in detected.notes[0]

    def test_a_member_block_of_another_stanza_is_not_a_stack_member(self) -> None:
        """A stacked config nests ``member N`` blocks under ``oobm`` too.
        Only the ``stacking`` / ``vsf`` stanza names members."""
        assert _members(detect_deployment(CAPTURE_2930M)) == [(1, "JL323A", {"A": "JL083A"})]

    def test_a_stanza_pasted_without_its_indentation(self) -> None:
        """A stanza's body is its lines up to its ``exit`` (a VSF
        member's block has its own first), as the parser reads one: a
        stack pasted with its indentation lost states its members all
        the same."""
        for text in (STANDALONE, STACKED, VSF, CAPTURE_2930M):
            flat = "\n".join(line.lstrip() for line in text.splitlines()) + "\n"
            assert _members(detect_deployment(flat)) == _members(detect_deployment(text))
        # With no ``exit``, a line of the top ends the stanza.
        text = 'stacking\nmember 1 type "JL322A"\nhostname "sw"\nmember 2 type "JL322A"\n'
        assert _members(detect_deployment(text)) == [(1, "JL322A", {})]
        # So does an ``end``, in any letter case, and a module line the
        # detector reads at the top: the stanza's own begin ``member N``.
        for after in ("END\n", "flexible-module A type JL083A\n", "module 1 type jl322a\n"):
            text = 'stacking\n   member 1 type "JL322A"\n' + after + '   member 2 type "JL322A"\n'
            detection = detect_deployment(text)
            assert _members(detection) == [(1, "JL322A", {})], after
            assert not any("could not be read" in note for note in detection.notes), after


# ---------------------------------------------------------------------------
# The proposal
# ---------------------------------------------------------------------------


class TestProposal:
    def test_a_standalone_capture(self) -> None:
        proposal = propose_deployment(AOSS, CAPTURE_2930F_48, REGISTRY)
        assert proposal.stated and proposal.consistent
        assert (proposal.family, proposal.mode) == ("aruba_aoss/2930F", "standalone")
        assert proposal.deployment.model_dump() == {
            "mode": "standalone",
            "members": [{"model": "2930F-48G-4SFP", "id": None, "modules": {}}],
        }
        assert (proposal.used_port_count, proposal.missing_ports) == (52, [])
        assert proposal.inventory.port_count == 52

    def test_a_stacked_capture(self) -> None:
        proposal = propose_deployment(AOSS, CAPTURE_2930M, REGISTRY)
        assert proposal.consistent
        assert proposal.deployment.model_dump() == {
            "mode": "stacked",
            "members": [
                {"model": "2930M-40G-8SR-PoEP", "id": 1, "modules": {"A": "JL083A"}},
            ],
        }
        assert proposal.members == [
            DetectedMember(part="JL323A", id=1, modules={"A": "JL083A"},
                           model="2930M-40G-8SR-PoEP"),
        ]

    def test_a_two_member_stack_of_different_models(self) -> None:
        proposal = propose_deployment(AOSS, STACKED, REGISTRY)
        assert proposal.consistent, proposal.missing_ports
        assert [m.model for m in proposal.deployment.members] == [
            "2930M-48G-PoEP", "2930M-40G-8SR-PoE-Class6",
        ]
        assert [m.id for m in proposal.deployment.members] == [1, 2]

    def test_a_vsf_fabric_keeps_its_member_ids(self) -> None:
        proposal = propose_deployment(AOSS, VSF, REGISTRY)
        assert proposal.mode == "vsf" and proposal.consistent
        assert [(m.model, m.id) for m in proposal.deployment.members] == [
            ("2930F-48G-740W-PoEP-4SFP", 1), ("2930F-48G-PoEP-4SFP", 3),
        ]

    def test_the_mode_follows_the_stanza_not_the_family_default(self) -> None:
        """A 2930M's default mode is stacked.  A config with no
        ``stacking`` stanza is not stacked, whatever the default."""
        proposal = propose_deployment(AOSS, STANDALONE, REGISTRY)
        assert proposal.mode == "standalone"
        assert proposal.deployment.members[0].id is None
        assert proposal.consistent
        assert not proposal.inventory.mode_defaulted

    def test_every_proven_capture_claim_is_what_the_detector_reads(self) -> None:
        """A capture claim is written by hand; the detector reads the
        same capture.  They are two statements about one real device
        and must compile to the same ports."""
        # A family of a vendor with no detector has no second
        # statement to compare, and is passed over.
        assert set(_CODEC_OF) == set(detection_vendors())
        checked = 0
        for family in REGISTRY.families.values():
            if family.vendor not in _CODEC_OF:
                continue
            for claim in family.captures:
                raw = (REPO_ROOT / claim.fixture).read_text(encoding="utf-8")
                proposal = propose_deployment(get_codec(_CODEC_OF[family.vendor]), raw, REGISTRY)
                claimed = compile_deployment(
                    Deployment(vendor=family.vendor, mode=claim.mode, members=claim.members),
                    REGISTRY,
                )
                assert proposal.deployment is not None, claim.fixture
                assert proposal.mode == claim.mode, claim.fixture
                assert proposal.inventory == claimed.summary(), claim.fixture
                assert proposal.consistent, claim.fixture
                checked += 1
        assert checked

    def test_the_proposal_is_plain_data(self) -> None:
        proposal = propose_deployment(AOSS, CAPTURE_2930M, REGISTRY)
        assert DeploymentProposal.model_validate(proposal.model_dump()) == proposal


class TestProposalsThatStopShort:
    """Each way a config can fail to yield a deployment, with the
    reason said."""

    def test_a_part_number_no_family_describes(self) -> None:
        """A ProCurve 2848 (J4904A): a part the detector reads and no
        shipped family describes."""
        text = (
            "; J4904A Configuration Editor; Created on release #I.10.107\n"
            "\n"
            'hostname "x"\n'
            "module 1 type j4904a\n"
            "vlan 1\n"
            '   name "DEFAULT_VLAN"\n'
            "   untagged 1-48\n"
            "   exit\n"
        )
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.stated
        assert proposal.deployment is None and proposal.consistent is None
        assert proposal.unknown_parts == ["J4904A"]
        assert proposal.members[0].model == ""
        assert any("No model family describes J4904A" in n for n in proposal.notes)

    def test_a_config_that_states_nothing(self) -> None:
        proposal = propose_deployment(AOSS, "hostname x\n", REGISTRY)
        assert not proposal.stated and proposal.deployment is None
        assert "does not say which device" in proposal.notes[0]

    def test_a_vendor_whose_configs_state_no_model(self) -> None:
        proposal = propose_deployment(get_codec("cisco_nxos"), "hostname x\n", REGISTRY)
        assert not proposal.stated and proposal.deployment is None
        assert proposal.notes == [
            "A cisco_nxos configuration does not state the model of its device, "
            "so no device is read from it; declare the device yourself."
        ]

    def test_a_vendor_with_no_detector(self) -> None:
        proposal = propose_deployment(get_codec("vyos"), "set system host-name x\n", REGISTRY)
        assert not proposal.stated and proposal.deployment is None
        assert proposal.notes == [
            "No detector reads the hardware lines of vyos configurations yet; "
            "declare the device yourself."
        ]

    def test_members_of_two_families(self) -> None:
        text = STACKED.replace('member 2 type "R0M67A"', 'member 2 type "JL260A"')
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment is None
        assert any("different model families" in n for n in proposal.notes)

    def test_a_module_the_bay_does_not_take(self) -> None:
        """JL079A is a 3810M module.  What the config states is passed
        on as stated, and the registry's refusal is the note."""
        text = STANDALONE.replace("flexible-module A type JL083A", "flexible-module A type JL079A")
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment is None
        assert any("does not compile" in n and "JL079A" in n for n in proposal.notes)

    def test_a_stacking_stanza_that_names_a_2930f_is_its_one_stacking_mode(self) -> None:
        """A 2930F stacks by VSF only.  A ``stacking`` stanza naming one
        is taken as stated — it maps to the one mode with member ids."""
        text = STACKED.replace("JL322A", "JL260A").replace("R0M67A", "JL260A").replace(
            "   member 1 flexible-module A type JL083A\n", "",
        ).replace("   member 2 flexible-module A type JL078A\n", "")
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.mode == "vsf"

    def test_two_modes_of_the_kind_and_no_way_to_choose(self) -> None:
        family = REGISTRY.families["aruba_aoss/2930F"]
        data = family.model_dump(by_alias=True)
        data["modes"]["ring"] = dict(data["modes"]["vsf"], label="ring")
        data["captures"] = []
        registry = DeviceModelRegistry([FamilyDef.model_validate(data)])
        chosen = propose_deployment(AOSS, VSF, registry)
        assert chosen.mode == "vsf"          # the config's own word names a mode
        ambiguous = propose_deployment(AOSS, VSF.replace("vsf\n", "stacking\n"), registry)
        assert ambiguous.deployment is None
        assert any("more than one such mode (vsf, ring)" in n for n in ambiguous.notes)

    @pytest.mark.parametrize("raised", [ValueError("no"), ParseError("no"), RecursionError()])
    def test_a_config_that_cannot_be_parsed_is_proposed_unchecked(self, monkeypatch, raised) -> None:
        """``ParseError`` is what a parser is documented to raise; the
        others are what one may raise anyway."""
        def boom(_raw: str):
            raise raised

        monkeypatch.setattr(AOSS, "parse", boom)
        proposal = propose_deployment(AOSS, CAPTURE_2930F_48, REGISTRY)
        assert proposal.deployment is not None
        assert proposal.consistent is None
        assert any("could not be parsed" in n for n in proposal.notes)

    def test_text_the_parser_itself_refuses(self) -> None:
        """Nothing put in the parser's place: a paste that begins like
        JSON is refused by the AOS-S parser, and states a device."""
        text = '{"a": 1}\n' + _JL322A_TOP + "vlan 1\n   untagged 1-4\n   exit\n"
        with pytest.raises(ParseError):
            AOSS.parse(text)
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment is not None and proposal.consistent is None
        assert proposal.notes[-1].startswith("The config could not be parsed")


class TestTheCheckAgainstTheConfig:
    """What makes a proposal worth more than a regex: the ports the
    config uses should all be ports of the device it says it is."""

    def test_a_module_the_config_does_not_state(self) -> None:
        """The config uses ``A1``-``A4`` and has no ``flexible-module``
        line.  The proposal is a 2930M with an empty bay — and says
        four names do not fit it."""
        text = STANDALONE.replace("flexible-module A type JL083A\n", "")
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment.members[0].modules == {}
        assert proposal.consistent is False
        assert proposal.missing_ports == ["A1", "A2", "A3", "A4"]
        assert any("a module is fitted that the config does not state" in n for n in proposal.notes)
        assert any("bay A was not stated" in c for c in proposal.inventory.caveats)

    def test_port_names_from_the_other_mode(self) -> None:
        """A standalone banner over stacked port names: two texts
        pasted together, or a stanza cut off."""
        text = STANDALONE.replace("untagged 1-48,A1-A4", "untagged 1/1-1/48")
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.consistent is False
        assert len(proposal.missing_ports) == 48
        assert any("and 40 more" in n for n in proposal.notes)

    def test_a_lag_and_an_svi_are_not_missing_ports(self) -> None:
        text = STANDALONE.replace(
            "vlan 1\n", "trunk 47-48 trk1 lacp\nvlan 1\n   ip address 192.0.2.1 255.255.255.0\n",
        ).replace("untagged 1-48,A1-A4", "untagged 1-46,A1-A4\n   tagged Trk1")
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.consistent, proposal.missing_ports


# ---------------------------------------------------------------------------
# Text nobody vouches for
# ---------------------------------------------------------------------------

_STACK_BANNER = "; hpStack_WC Configuration Editor; Created on release #WC.16.07.0003\n"
_JL322A_TOP = (
    "; JL322A Configuration Editor; Created on release #WC.16.07.0003\n"
    'hostname "sw"\nmodule 1 type jl322a\n'
)
#: Far longer than any id, number or part a device prints.
_LONG = "J" * 100_000
_MAC_SHAPE = re.compile(r"[0-9a-f]{6}-[0-9a-f]{6}", re.IGNORECASE)


def _stanza(*lines: str) -> str:
    return _STACK_BANNER + "stacking\n" + "".join(f"   {line}\n" for line in lines) + "   exit\n"


class TestWhatHostileTextCannotDo:
    """The route hands this code whatever was pasted.  It answers in
    time that grows with the text and no faster, never raises, and
    what it hands back is capped."""

    def test_a_run_of_spaces_inside_a_hardware_line_costs_nothing(self) -> None:
        """A pattern applied to each matched fragment once took time
        that grew with the SQUARE of a run of spaces in it: a quarter
        of a megabyte held the server for a minute.  The fragment is
        now collapsed, not searched."""
        text = _STACK_BANNER + "stacking\n   member" + " " * 400_000 + '1 type "JL322A"\n   exit\n'
        # Linear work on this text is a few milliseconds; the old
        # pattern needed minutes.  The margin is for a loaded machine.
        detected = _within(5.0, lambda: detect_deployment(text))
        assert _members(detected) == [(1, "JL322A", {})]
        assert detected.evidence[-1] == 'member 1 type "JL322A"'

    def test_evidence_is_the_line_as_far_as_the_part_number(self) -> None:
        """Runs of space collapsed, and nothing after the part: the MAC
        address of a member line comes after it and is never read."""
        detected = detect_deployment(_stanza('member  1\ttype   "JL322A"   mac-address aabbcc-000001'))
        assert detected.evidence == [
            "; hpStack_WC Configuration Editor", "stacking", 'member 1 type "JL322A"',
        ]

    @pytest.mark.parametrize("text", [STACKED, VSF, CAPTURE_2930M], ids=["stacked", "vsf", "capture"])
    def test_nothing_shaped_like_a_mac_address_is_in_a_proposal(self, text: str) -> None:
        """Not the word ``mac-address``: the SHAPE, anywhere in what a
        client is sent."""
        assert _MAC_SHAPE.search(text)
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert not _MAC_SHAPE.search(proposal.model_dump_json())

    def test_more_devices_than_a_declaration_may_list(self) -> None:
        text = _stanza(*(f'member {n} type "JL322A"' for n in range(1, MAX_DEPLOYMENT_MEMBERS + 2)))
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.stated and proposal.deployment is None and proposal.members == []
        assert any("states 65 devices" in n and "at most 64" in n for n in proposal.notes)
        assert len(proposal.evidence) <= MAX_EVIDENCE_LINES

    def test_the_evidence_is_capped(self) -> None:
        text = _stanza(*(f'member {n} type "JL322A"' for n in range(1, 201)))
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert len(detect_deployment(text).evidence) == 202
        assert len(proposal.evidence) == MAX_EVIDENCE_LINES
        assert proposal.evidence[:3] == [
            "; hpStack_WC Configuration Editor", "stacking", 'member 1 type "JL322A"',
        ]
        # A list that was cut says so.
        assert "The config has 202 hardware lines; the first 136 are listed." in proposal.notes

    def test_a_detection_no_declaration_could_hold_is_an_answer(self, monkeypatch) -> None:
        """No AOS-S text reaches this: its detector's patterns are
        tighter than a declaration's bounds.  The next detector's may
        not be, and the proposer is what answers for it."""
        bays = {f"B{n}": "JL083A" for n in range(MAX_DECLARED_BAYS + 1)}
        detected = DetectedDeployment(
            members=[DetectedMember(part="JL322A", modules=bays)], notes=["a remark of the detector's"],
        )
        monkeypatch.setattr(deployment_detect, "_detectors", lambda: {"aruba_aoss": lambda _raw: detected})
        proposal = propose_deployment(AOSS, STANDALONE, REGISTRY)
        assert proposal.deployment is None and proposal.consistent is None
        assert (proposal.family, proposal.mode) == ("aruba_aoss/2930M", "standalone")
        note, remark = proposal.notes
        assert note.startswith("What the config states cannot be a deployment of Aruba 2930M: 1 member(s) stated;")
        assert remark == "a remark of the detector's"
        assert "JL083A" not in note

    def test_the_most_a_declaration_may_list_is_still_answered_in_words(self) -> None:
        """Sixty-four members is a declaration; ten is the most this
        mode allows, and that is the registry's to say."""
        text = _stanza(*(f'member {n} type "JL322A"' for n in range(1, MAX_DEPLOYMENT_MEMBERS + 1)))
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment is None and len(proposal.members) == MAX_DEPLOYMENT_MEMBERS
        assert proposal.mode == "stacked" and proposal.family == "aruba_aoss/2930M"
        assert any("does not compile as a deployment of" in n for n in proposal.notes)

    @pytest.mark.parametrize(
        "line",
        ['member 1 type "' + "J" * 200 + '"', "member " + "9" * 5000 + ' type "JL322A"'],
        ids=["a part of 200 characters", "a member number of 5,000 digits"],
    )
    def test_a_line_no_device_prints_is_not_a_member(self, line: str) -> None:
        proposal = propose_deployment(AOSS, _stanza(line), REGISTRY)
        assert not proposal.stated and proposal.deployment is None
        assert any("no line in it names a member" in n for n in proposal.notes)
        assert any(n.startswith("1 line(s) of the stanza begin") for n in proposal.notes)
        assert max(len(entry) for entry in proposal.evidence) < 64
        assert max(len(note) for note in proposal.notes) < 400

    def test_a_detector_that_raises_is_an_answer(self, monkeypatch, caplog) -> None:
        def broken(_text: str) -> None:
            raise RuntimeError("hostname core-sw-01 was in the text")

        monkeypatch.setattr(deployment_detect, "_detectors", lambda: {"aruba_aoss": broken})
        with caplog.at_level(logging.WARNING, logger="netcanon.migration.deployment_detect"):
            proposal = propose_deployment(AOSS, STANDALONE, REGISTRY)
        assert proposal.deployment is None and not proposal.stated
        (note,) = proposal.notes
        assert "could not be read" in note and "core-sw-01" not in note
        # The log says that it happened and what kind of error it was.
        # The message of the error can quote the config, and is not in it.
        (record,) = caplog.records
        assert record.getMessage() == "deployment detector for aruba_aoss raised RuntimeError"
        assert "core-sw-01" not in caplog.text

    def test_a_part_stated_for_many_members_is_listed_once(self) -> None:
        proposal = propose_deployment(
            AOSS, _stanza(*(f'member {n} type "ZZ999A"' for n in (1, 2, 3))), REGISTRY,
        )
        assert proposal.unknown_parts == ["ZZ999A"]
        assert len(proposal.members) == 3

    def test_the_list_of_missing_ports_is_capped_and_counted(self) -> None:
        """Eleven short ranges are 480 names the device does not have."""
        ranges = ",".join(f"{member}/1-{member}/48" for member in range(1, 11))
        text = _JL322A_TOP + f"vlan 1\n   untagged 1-48,{ranges}\n   exit\n"
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert (proposal.used_port_count, proposal.missing_port_count) == (528, 480)
        assert len(proposal.missing_ports) == MAX_MISSING_PORTS
        assert len(set(proposal.missing_ports)) == MAX_MISSING_PORTS
        assert proposal.consistent is False
        assert any("uses 480 port name(s)" in n and "and 472 more" in n for n in proposal.notes)


class TestTheFirstNoteSaysWhyNothingWasProposed:
    """A client should not have to search prose for the reason.  What
    the detector says about the lines it read comes after it."""

    @pytest.mark.parametrize(
        ("text", "why"),
        [
            (_stanza(*(f'member {n} type "JL322A"' for n in range(1, 66))), "The config states 65 devices"),
            (_stanza('member 1 type "ZZ999A"'), "No model family describes ZZ999A"),
            (
                _stanza('member 1 type "JL322A"', 'member 2 type "JL260A"'),
                "The members belong to different model families",
            ),
            (
                _stanza('member 1 type "JL322A"', "member 1 flexible-module A type JL079A"),
                "does not compile as a deployment of",
            ),
            (_stanza('member 0 type "JL322A"'), "does not compile as a deployment of"),
            (_stanza(*(f'member {n} type "JL322A"' for n in range(1, 12))), "does not compile as a deployment of"),
            (_stanza('member 1 type "' + "J" * 200 + '"'), "no line in it names a member"),
            (_stanza("member 1 priority 200") + "vsf\n   exit\n", "no line in it names a member"),
            (_stanza("member 1 priority 200") + "module A type j9534a\n", "no line in it names a member"),
            (
                "; JL322A Configuration Editor; Created on release #WC.16.07.0003\n"
                + _stanza("member 1 priority 200").removeprefix(_STACK_BANNER) + "module 1 type jl322a\n",
                "no line in it names a member",
            ),
            (_STACK_BANNER + 'hostname "x"\n', "The banner is a stack's"),
            ('hostname "x"\nmodule 1 type jl322a#abb\n', "it could not be read as a chassis part number"),
            ('hostname "x"\n', "The config does not say which device it came from"),
        ],
        ids=[
            "more devices than a declaration", "a part no family describes", "two families",
            "a module the bay does not take", "a member number out of range", "more members than the mode allows",
            "a stanza that names no member", "no member, and a second stanza", "no member, and line cards",
            "no member, a part banner and a module 1 line", "a stack banner with no stanza",
            "a module 1 line that could not be read", "nothing stated",
        ],
    )
    def test_each_way_of_not_arriving(self, text: str, why: str) -> None:
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment is None
        assert why in proposal.notes[0], proposal.notes

    def test_a_mode_that_is_in_doubt(self, monkeypatch) -> None:
        monkeypatch.setattr(deployment_detect, "_mode_for", lambda _family, _fabric: (None, "which mode?"))
        proposal = propose_deployment(AOSS, STACKED, REGISTRY)
        assert proposal.deployment is None and proposal.notes[0] == "which mode?"
        assert len(proposal.notes) > 1

    def test_with_a_proposal_the_detectors_notes_keep_their_place(self) -> None:
        proposal = propose_deployment(AOSS, STACKED, REGISTRY)
        assert proposal.deployment is not None
        assert proposal.notes[0].startswith("A member line shows what the stack is provisioned for")


class TestWhatWasNotChecked:
    def test_a_config_that_names_no_port_is_not_a_check_that_passed(self) -> None:
        """Only the top of a config was pasted.  The device is stated;
        whether the config's ports are that device's is not known."""
        proposal = propose_deployment(AOSS, _JL322A_TOP, REGISTRY)
        assert proposal.deployment is not None and proposal.used_port_count == 0
        assert proposal.consistent is None
        assert any("names no port" in n for n in proposal.notes)

    def test_used_port_count_is_what_the_config_uses_not_what_the_device_has(self) -> None:
        text = _JL322A_TOP + "vlan 1\n   untagged 1-4\n   exit\n"
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert (proposal.used_port_count, proposal.inventory.port_count) == (4, 48)
        assert proposal.consistent is True and proposal.missing_port_count == 0

    def test_a_stack_banner_with_no_stanza_goes_no_further(self) -> None:
        proposal = propose_deployment(AOSS, _STACK_BANNER + 'hostname "x"\n', REGISTRY)
        assert not proposal.stated and proposal.deployment is None and proposal.members == []
        assert proposal.evidence == ["; hpStack_WC Configuration Editor"]


class TestMembersAsTheStanzaStatesThem:
    def test_members_come_back_in_number_order_whatever_the_stanza_lists_first(self) -> None:
        """Two stacks are paired in LIST order, so the order a proposal
        lists members in decides the pairing: ascending member number."""
        proposal = propose_deployment(
            AOSS, _stanza('member 2 type "JL322A"', 'member 1 type "JL320A"'), REGISTRY,
        )
        assert [(m.id, m.model) for m in proposal.deployment.members] == [
            (1, "2930M-24G-PoEP"), (2, "2930M-48G-PoEP"),
        ]

    def test_a_member_stated_twice_is_what_its_last_line_says(self) -> None:
        detected = detect_deployment(_stanza('member 1 type "JL322A"', 'member 1 type "JL320A"'))
        assert _members(detected) == [(1, "JL320A", {})]
        assert propose_deployment(
            AOSS, _stanza('member 1 type "JL322A"', 'member 1 type "JL322A"'), REGISTRY,
        ).evidence == ["; hpStack_WC Configuration Editor", "stacking", 'member 1 type "JL322A"']

    def test_a_member_block_under_oobm_is_not_a_stack_member(self) -> None:
        """Written for it: a stanza of one member, and an ``oobm``
        block with a ``member 2`` of its own."""
        text = _stanza('member 1 type "JL322A"') + (
            "oobm\n   ip address dhcp-bootp\n   member 2\n"
            '      type "JL999A"\n      ip address 198.51.100.12 255.255.255.0\n      exit\n   exit\n'
        )
        assert _members(detect_deployment(text)) == [(1, "JL322A", {})]

    def test_nor_does_it_make_a_switch_that_stands_alone_a_stack(self) -> None:
        text = _JL322A_TOP + 'oobm\n   member 1\n      type "JL999A"\n      exit\n   exit\n'
        detected = detect_deployment(text)
        assert detected.fabric == "" and _members(detected) == [(None, "JL322A", {})]

    def test_the_eight_port_capture(self) -> None:
        proposal = propose_deployment(AOSS, CAPTURE_2930F_8, REGISTRY)
        assert [(m.id, m.model) for m in proposal.deployment.members] == [
            (None, "2930F-8G-PoEP-2SFPP"),
        ]
        assert proposal.mode == "standalone" and proposal.consistent is True
        assert (proposal.used_port_count, proposal.missing_port_count) == (10, 0)


class TestWhatTheDetectorSaysItDidNotRead:
    """A stack that comes back a member short, or a fact stated two
    ways, is said in the notes -- not left for the port check to show."""

    def test_two_lines_that_state_one_member_differently(self) -> None:
        detected = detect_deployment(_stanza('member 1 type "JL322A"', 'member 1 type "JL320A"'))
        assert any("More than one line states member 1" in n and "the last was used" in n for n in detected.notes)

    def test_one_member_stated_twice_the_same_is_not_a_contradiction(self) -> None:
        detected = detect_deployment(_stanza('member 1 type "JL322A"', 'member 1 type "JL322A"'))
        assert _members(detected) == [(1, "JL322A", {})]
        assert not [n for n in detected.notes if "More than one line" in n]

    def test_a_vsf_member_stated_twice(self) -> None:
        text = _STACK_BANNER + (
            'vsf\n   member 1\n      type "JL557A"\n      exit\n'
            '   member 1\n      type "JL262A"\n      exit\n   exit\n'
        )
        detected = detect_deployment(text)
        assert _members(detected) == [(1, "JL262A", {})]
        assert any("More than one line states member 1" in n for n in detected.notes)

    def test_a_member_line_that_could_not_be_read_is_counted(self) -> None:
        """An order suffix on the part, an option code, a member number
        no device prints.  Each line is left out, and the stack is said
        to be three lines short of what the text set out to state."""
        detected = detect_deployment(_stanza(
            'member 1 type "JL322A"',
            'member 2 type "JL322A-B21"',
            'member 3 type "JL322A#ABB"',
            "member -1 type JL322A",
        ))
        assert _members(detected) == [(1, "JL322A", {})]
        assert detected.evidence[-1] == 'member 1 type "JL322A"'
        (note,) = [n for n in detected.notes if "could not be read as a member" in n]
        assert note.startswith("3 line(s) of the stanza begin `member <number> type`")

    def test_the_other_member_lines_of_a_stanza_are_not_counted(self) -> None:
        """``member 1 priority 200`` states no model and is not a line
        that failed to."""
        assert not [n for n in detect_deployment(STACKED).notes if "could not be read" in n]
        assert not [n for n in detect_deployment(VSF).notes if "could not be read" in n]
        assert not [n for n in detect_deployment(CAPTURE_2930M).notes if "could not be read" in n]

    def test_a_vsf_member_block_with_no_type_line(self) -> None:
        text = _STACK_BANNER + (
            'vsf\n   enable domain 1\n   member 1\n      type "JL557A"\n      exit\n'
            "   member 2\n      priority 100\n      exit\n   exit\n"
        )
        detected = detect_deployment(text)
        assert _members(detected) == [(1, "JL557A", {})]
        assert any("`member` block with no `type` line that could be read for member 2;" in n for n in detected.notes)
        assert not [n for n in detect_deployment(VSF).notes if "no `type` line" in n]

    def test_a_module_line_for_a_member_nothing_states(self) -> None:
        detected = detect_deployment(_stanza(
            'member 1 type "JL322A"', "member 2 flexible-module A type JL083A",
        ))
        assert _members(detected) == [(1, "JL322A", {})]
        assert any("names member 2" in n and "the module was left out" in n for n in detected.notes)
        assert not [n for n in detect_deployment(STACKED).notes if "was left out" in n]

    def test_a_second_stanza(self) -> None:
        text = _stanza('member 1 type "JL322A"') + (
            'vsf\n   member 1\n      type "JL557A"\n      exit\n   exit\n'
        )
        detected = detect_deployment(text)
        assert detected.fabric == "stacking" and _members(detected) == [(1, "JL322A", {})]
        assert any("more than one `stacking` or `vsf` stanza" in n for n in detected.notes)
        assert not [n for n in detect_deployment(STACKED).notes if "more than one" in n]

    def test_line_cards_are_said_of_a_stack_too(self) -> None:
        detected = detect_deployment(_stanza('member 1 type "JL322A"') + "module A type j9534a\n")
        assert any("modular chassis" in n for n in detected.notes)
        assert not [n for n in detect_deployment(STACKED).notes if "modular chassis" in n]


class TestWhereALineEnds:
    def test_a_form_feed_is_a_line_break_as_it_is_to_the_parser(self) -> None:
        """The AOS-S parser cuts lines with ``str.splitlines``; a
        detector that cut them at ``\\n`` only would read this banner
        and stanza header as one line and see no stanza."""
        text = _STACK_BANNER.rstrip("\n") + "\x0c" + 'stacking\n   member 1 type "JL322A"\n   exit\n'
        assert _members(detect_deployment(text)) == [(1, "JL322A", {})]

    def test_bare_carriage_returns(self) -> None:
        text = _stanza('member 1 type "JL322A"').replace("\n", "\r")
        assert _members(detect_deployment(text)) == [(1, "JL322A", {})]

    def test_a_blank_line_does_not_end_the_stanza(self) -> None:
        text = _STACK_BANNER + 'stacking\n   member 1 type "JL322A"\n\n   member 2 type "JL320A"\n   exit\n'
        assert [m.id for m in detect_deployment(text).members] == [1, 2]

    def test_the_next_line_at_the_margin_does(self) -> None:
        """A ``member`` line under another stanza is not a stack member."""
        text = _stanza('member 1 type "JL322A"') + 'vlan 1\n   member 2 type "JL320A"\n   exit\n'
        assert [m.id for m in detect_deployment(text).members] == [1]


class TestAMotdStatesNoHardware:
    """A ``banner motd`` text is the switch's to show, and the detector
    reads the text as the parser does, its lines empty: a line of it
    shaped like a hardware line states nothing.  Read, the line below
    replaced the chassis the config-editor line and the ``module 1``
    line name, with a note that it was used."""

    TEXT = (
        '; JL322A Configuration Editor; Created on release #WC.16.07.0003\nhostname "sw"\n'
        'banner motd "Welcome\nmodule 1 type jl324a\nflexible-module A type JL083A\n"\n'
        'module 1 type jl322a\nvlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-48\n   exit\n'
    )

    @staticmethod
    def _check(text: str) -> None:
        detected = detect_deployment(text)
        assert _members(detected) == [(None, "JL322A", {})]
        assert detected.evidence == ["; JL322A Configuration Editor", "module 1 type jl322a"]
        assert detected.notes == []

    def test_a_line_of_the_motd_is_not_read(self) -> None:
        self._check(self.TEXT)

    def test_the_check_fails_when_the_detector_reads_the_motd(self, monkeypatch) -> None:
        monkeypatch.setattr(aoss_deployment_detect, "without_banner_bodies", lambda raw: raw)
        with pytest.raises(AssertionError):
            self._check(self.TEXT)

    def test_a_motd_with_no_end_is_answered_in_words(self, caplog) -> None:
        """The parser refuses it, naming its line; the proposal says the
        hardware lines could not be read, and the log names the kind of
        error only."""
        text = (
            '; JL322A Configuration Editor; Created on release #WC.16.07.0003\n'
            'banner motd "Welcome\nmodule 1 type jl324a\n'
        )
        with pytest.raises(ParseError):
            detect_deployment(text)
        with caplog.at_level(logging.WARNING, logger="netcanon.migration.deployment_detect"):
            proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment is None and not proposal.stated
        assert proposal.notes == [
            "The lines that state the hardware could not be read; declare the device yourself.",
        ]
        (record,) = caplog.records
        assert record.getMessage() == "deployment detector for aruba_aoss raised ParseError"
        assert "jl324a" not in caplog.text


class TestThePartAsPrinted:
    def test_a_banner_part_and_a_module_are_upper_cased(self) -> None:
        banner_only = '; jl322a Configuration Editor; Created on release #WC.16.07.0003\nhostname "sw"\n'
        assert _members(detect_deployment(banner_only)) == [(None, "JL322A", {})]
        detected = detect_deployment(_JL322A_TOP + "flexible-module a type jl083a\n")
        assert _members(detected) == [(None, "JL322A", {"A": "JL083A"})]

    def test_a_module_1_line_with_more_on_it_is_not_the_chassis_line(self) -> None:
        text = "; JL320A Configuration Editor; Created on release #WC.16.07.0003\nmodule 1 type jl322a spare\n"
        assert _members(detect_deployment(text)) == [(None, "JL320A", {})]

    def test_a_banner_and_a_module_1_line_that_disagree(self) -> None:
        text = "; JL320A Configuration Editor; Created on release #WC.16.07.0003\nmodule 1 type jl322a\n"
        detected = detect_deployment(text)
        assert _members(detected) == [(None, "JL322A", {})]
        assert detected.notes == [
            "The banner says JL320A and the `module 1` line says JL322A; the `module 1` line was used."
        ]

    @pytest.mark.parametrize(
        ("ident", "is_a_part"),
        [("AB12", False), ("AB123", True), ("AB123456", True), ("AB1234567", False)],
    )
    def test_how_long_a_banner_part_may_be(self, ident: str, is_a_part: bool) -> None:
        detected = detect_deployment(f"; {ident} Configuration Editor; Created on release #WC.16.07.0003\n")
        assert (detected is not None) == is_a_part

    def test_a_part_is_looked_up_whole(self) -> None:
        """``JL322AB`` is not a JL322A with something after it."""
        proposal = propose_deployment(AOSS, _stanza('member 1 type "JL322AB"'), REGISTRY)
        assert proposal.unknown_parts == ["JL322AB"] and proposal.deployment is None


class TestTheModeAConfigIsIn:
    """``_mode_for`` on families made for it: the two shipped ones each
    have one mode of each kind, so they reach only its first branch."""

    FAMILY = REGISTRY.families["aruba_aoss/2930F"]

    def _with(self, **modes: str) -> object:
        return self.FAMILY.model_copy(
            update={"modes": {name: self.FAMILY.modes[like] for name, like in modes.items()}},
        )

    def test_the_stanzas_the_shipped_families_print_need_no_note(self) -> None:
        for text in (STACKED, VSF, CAPTURE_2930M):
            proposal = propose_deployment(AOSS, text, REGISTRY)
            assert proposal.deployment is not None
            assert not [n for n in proposal.notes if "stanza" in n]

    @pytest.mark.parametrize(
        ("member", "kind", "mode"),
        [('member 1 type "JL322A"', "vsf", "stacked"), ('member 1 type "JL557A"', "stacking", "vsf")],
        ids=["a vsf stanza that names a 2930M", "a stacking stanza that names a 2930F"],
    )
    def test_a_stanza_the_family_does_not_print_is_said(self, member: str, kind: str, mode: str) -> None:
        """No device prints it: the text is hand-made or from two
        devices.  It is still a config in a stacking mode of a family
        with one such mode, so that mode is proposed -- and said."""
        text = _STACK_BANNER + f"{kind}\n   {member}\n   exit\n"
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.mode == mode and proposal.deployment is not None
        (note,) = [n for n in proposal.notes if "stanza" in n]
        assert f"has a `{kind}` stanza" in note and f"is `{mode}`" in note

    def test_a_family_with_no_mode_of_the_kind(self) -> None:
        mode, said = deployment_detect._mode_for(self._with(standalone="standalone"), "vsf")
        assert mode is None
        assert "is in `vsf` mode" in said and "has no deployment mode of that kind (modes: standalone)" in said
        mode, said = deployment_detect._mode_for(self._with(vsf="vsf"), "")
        assert mode is None and "is not in a stacking mode" in said

    def test_a_family_with_two_modes_of_the_kind(self) -> None:
        two = self._with(standalone="standalone", vsf="vsf", ring="vsf")
        assert deployment_detect._mode_for(two, "vsf") == ("vsf", "")
        assert deployment_detect._mode_for(two, "ring") == ("ring", "")
        mode, said = deployment_detect._mode_for(two, "stacking")
        assert mode is None and "more than one such mode (vsf, ring)" in said

    def test_the_stanzas_word_may_be_in_the_modes_name_or_in_its_label(self) -> None:
        """Either will do, and one of them has to: with the word in
        neither, the note is on every config of the family."""
        shipped = self.FAMILY.modes["vsf"]
        assert "vsf" in shipped.label.casefold()
        plain = shipped.model_copy(update={"label": "members share one control plane"})

        def family(**modes: object) -> object:
            return self.FAMILY.model_copy(update={"modes": {"standalone": self.FAMILY.modes["standalone"], **modes}})

        assert deployment_detect._mode_for(family(vsf=plain), "vsf") == ("vsf", "")
        assert deployment_detect._mode_for(family(fabric=shipped), "vsf") == ("fabric", "")
        mode, said = deployment_detect._mode_for(family(fabric=plain), "vsf")
        assert mode == "fabric" and "which is not called that" in said

    def test_every_shipped_stacking_mode_goes_by_a_word_its_configs_print(self) -> None:
        """A shipped family whose stacking mode had the stanza's word
        in neither its name nor its label would get the note on every
        one of its own configs.  A family file is where that is kept:
        see ``ModeDef.label``."""
        checked = 0
        for family in REGISTRY.families.values():
            for name, mode in family.modes.items():
                if family.vendor not in _STANZA_WORDS or mode.member_ids is None:
                    continue
                checked += 1
                answers = [deployment_detect._mode_for(family, word) for word in _STANZA_WORDS[family.vendor]]
                assert (name, "") in answers, (family.key, name, mode.label)
        assert checked

    def test_every_detectors_stanza_words_are_listed(self) -> None:
        assert set(_STANZA_WORDS) == set(detection_vendors())


ROUTEROS = get_codec("mikrotik_routeros")

#: The head of a RouterOS export of a CRS310-8G+2S+, as the public
#: exports print it, with the software id and serial number left out.
_ROS_TOP = "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n# model = CRS310-8G+2S+\n"
_ROS_ETH = "/interface ethernet\n"
_CRS310_CAPTURE = REPO_ROOT / "tests/fixtures/real/mikrotik/user_contrib_crs310_ros7.rsc"

#: RouterOS configs whose names say which port each is: a translation
#: with the device declared pairs their ports.  The capture names most
#: of its ports by names of the operator's own.
_ROS_PAIRED = {
    "the capture": _CRS310_CAPTURE.read_text(encoding="utf-8"),
    "a port renamed": _ROS_TOP + _ROS_ETH + "set [ find default-name=ether1 ] name=WAN\n"
    "/ip address\nadd address=192.0.2.1/24 interface=WAN\nadd address=192.0.2.9/24 interface=ether2\n",
    "a port the device lacks": _ROS_TOP + "/ip address\nadd address=192.0.2.1/24 interface=ether11\n",
    "a renamed port the device lacks": _ROS_TOP + _ROS_ETH
    + "set [ find default-name=ether11 ] name=WAN\n/ip address\nadd address=192.0.2.1/24 interface=WAN\n",
    "two ports swapped": _ROS_TOP + _ROS_ETH
    + "set [ find default-name=ether1 ] name=ether2\nset [ find default-name=ether2 ] name=ether1\n",
    "a renamed port on a VLAN": _ROS_TOP + "/interface bridge\nadd name=br0 vlan-filtering=yes\n"
    + _ROS_ETH + "set [ find default-name=sfp-sfpplus1 ] name=uplink\n"
    "/interface bridge port\nadd bridge=br0 interface=uplink\nadd bridge=br0 interface=ether3 pvid=10\n"
    "/interface bridge vlan\nadd bridge=br0 tagged=uplink untagged=ether3 vlan-ids=10\n",
    "a renamed LAG member": _ROS_TOP + _ROS_ETH + "set [ find default-name=ether1 ] name=WAN\n"
    "/interface bonding\nadd name=bond1 slaves=WAN,ether2\n",
}

#: RouterOS configs whose names do not say which port each is: a
#: translation with the device declared pairs no port by position.
_ROS_NOT_PAIRED = {
    "a renamed port beside its old name": _ROS_TOP + _ROS_ETH
    + "set [ find default-name=ether1 ] name=WAN\n/ip address\nadd address=192.0.2.1/24 interface=ether1\n",
    "one factory name set twice": _ROS_TOP + _ROS_ETH
    + "set [ find default-name=ether1 ] name=WAN\nset [ find default-name=ether1 ] name=LAN\n",
    "a port given the name of another": _ROS_TOP + _ROS_ETH + "set [ find default-name=ether1 ] name=ether2\n",
    "a port given the name of one of another type": _ROS_TOP + _ROS_ETH
    + "set [ find default-name=ether1 ] name=sfp-sfpplus1\n",
}


class TestTheCheckIsTheOneATranslationMakes:
    """``missing_ports`` and a translation's ``off_inventory`` are two
    callers of one collection.  If they could differ, a proposal would
    call a config consistent that the translation then drops ports of."""

    @pytest.mark.parametrize(
        "body",
        [
            _JL322A_TOP + "flexible-module A type JL083A\nvlan 1\n   untagged 1-48,a1\n   exit\n",
            _JL322A_TOP + "vlan 1\n   untagged 1-48,A1-A4\n   exit\n",
            _JL322A_TOP + "flexible-module A type JL083A\nvlan 1\n   untagged 1-48,A1-A4,Trk1\n   exit\n"
            "trunk 47-48 trk1 lacp\n",
            STACKED,
            VSF,
            _JL322A_TOP + "vlan 1\n   untagged 1-46,TRK1,Dyn1,TrK7\n   exit\ntrunk 47-48 trk1 lacp\n",
            _JL322A_TOP + "flexible-module A type JL083A\nvlan 1\n   untagged 1-46,A1-A4,Trk1\n   exit\n",
            _JL322A_TOP + "vlan 1\n   untagged 1-48,1/1-1/12\n   exit\n",
        ],
        ids=["a module port in lower case", "no module stated", "a LAG", "a stack", "a fabric",
             "a LAG in other letter cases", "a LAG with its trunk line cut off", "more than nine of them"],
    )
    def test_missing_ports_are_the_plans_off_inventory(self, body: str) -> None:
        """The same NAMES and the same number of them.  Not the same
        order: a proposal lists them as the parsed config does, a plan
        sorts them as text (``1/1, 1/10, 1/11``)."""
        proposal = propose_deployment(AOSS, body, REGISTRY)
        declared = compile_deployment(
            Deployment(vendor="aruba_aoss", **proposal.deployment.model_dump()), REGISTRY,
        )
        job = run_plan_with_models(AOSS, AOSS, body, declared, declared)
        off_inventory = job.port_mapping_plan.off_inventory
        assert proposal.missing_port_count == len(off_inventory) < MAX_MISSING_PORTS
        assert sorted(proposal.missing_ports) == sorted(off_inventory)
        assert proposal.consistent is (not off_inventory)

    def test_what_those_configs_are_missing(self) -> None:
        """So that the comparison above is not between two empty lists."""
        def missing(body: str) -> list[str]:
            return propose_deployment(AOSS, _JL322A_TOP + body, REGISTRY).missing_ports

        # ``TRK1`` is the LAG the ``trunk`` line defines as ``trk1``, and
        # ``TrK7`` is a LAG by its shape: a trunk's name has no letter
        # case.  ``Dyn1`` is no name the codec knows.
        assert missing("vlan 1\n   untagged 1-46,TRK1,Dyn1,TrK7\n   exit\ntrunk 47-48 trk1 lacp\n") == [
            "Dyn1",
        ]
        # ``Trk1`` is a LAG by its shape, whether or not its line was pasted.
        assert missing("flexible-module A type JL083A\nvlan 1\n   untagged 1-46,A1-A4,Trk1\n   exit\n") == []
        assert len(missing("vlan 1\n   untagged 1-48,1/1-1/12\n   exit\n")) == 12

    def test_each_vendor_whose_ports_keep_a_factory_name_is_checked_here(self) -> None:
        """A translation reads such a vendor's port names through the
        factory names its ports keep (``ports_keep_a_factory_name``),
        and the RouterOS tables below hold a proposal to that reading.
        A detector for another such vendor fails here until it has
        tables of its own."""
        keeps = {
            vendor for vendor in detection_vendors()
            if getattr(get_codec(_CODEC_OF[vendor]), "ports_keep_a_factory_name", False)
        }
        assert keeps == {"mikrotik_routeros"}

    @pytest.mark.parametrize("title", sorted(_ROS_PAIRED))
    def test_a_port_that_keeps_a_factory_name(self, title: str) -> None:
        """RouterOS finds a port by its factory name and the rest of
        the config calls it by the name it was given
        (``set [ find default-name=ether1 ] name=WAN``): the device's
        port is the config's name for it, in a proposal as in a
        translation with the device declared."""
        body = _ROS_PAIRED[title]
        proposal = propose_deployment(ROUTEROS, body, REGISTRY)
        declared = compile_deployment(
            Deployment(vendor="mikrotik_routeros", **proposal.deployment.model_dump()), REGISTRY,
        )
        plan = run_plan_with_models(ROUTEROS, ROUTEROS, body, declared, declared).port_mapping_plan
        assert plan.applied
        assert proposal.missing_port_count == len(plan.off_inventory)
        assert sorted(proposal.missing_ports) == sorted(plan.off_inventory)
        assert proposal.consistent is (not plan.off_inventory)

    def test_what_those_routeros_configs_are_missing(self) -> None:
        """So that the comparison above is not between two empty lists.
        A port the device lacks is listed by the name the config gives
        it, as the plan lists it."""
        missing = {
            title: propose_deployment(ROUTEROS, body, REGISTRY).missing_ports
            for title, body in _ROS_PAIRED.items()
        }
        assert missing == {
            "the capture": [],
            "a port renamed": [],
            "a port the device lacks": ["ether11"],
            "a renamed port the device lacks": ["WAN"],
            "two ports swapped": [],
            "a renamed port on a VLAN": [],
            "a renamed LAG member": [],
        }

    def test_a_check_that_reads_no_factory_name_fails_those(self, monkeypatch) -> None:
        """The tables are not ones that a check reading each name as
        the device's own passes: with the factory names taken out, a
        renamed port is "missing" and names that do not say which port
        is which are checked all the same."""
        def answers() -> dict[str, tuple[bool | None, list[str]]]:
            bodies = {**_ROS_PAIRED, **_ROS_NOT_PAIRED}
            return {
                title: (proposal.consistent, proposal.missing_ports)
                for title, proposal in (
                    (title, propose_deployment(ROUTEROS, body, REGISTRY))
                    for title, body in bodies.items()
                )
            }

        right = answers()
        monkeypatch.setattr(
            port_names_module, "factory_names",
            lambda _tree: port_names_module.FactoryNames({}, {}, []),
        )
        wrong = answers()
        assert {title for title in right if right[title] != wrong[title]} == {
            "the capture", "a port renamed", "a renamed port on a VLAN", "a renamed LAG member",
            *_ROS_NOT_PAIRED,
        }

    @pytest.mark.parametrize("title", sorted(_ROS_NOT_PAIRED))
    def test_names_that_do_not_say_which_port(self, title: str) -> None:
        """Where a translation with the device declared pairs no port
        by position, a proposal checks no port name, and says why in
        the plan's own words."""
        body = _ROS_NOT_PAIRED[title]
        proposal = propose_deployment(ROUTEROS, body, REGISTRY)
        declared = compile_deployment(
            Deployment(vendor="mikrotik_routeros", **proposal.deployment.model_dump()), REGISTRY,
        )
        plan = run_plan_with_models(ROUTEROS, ROUTEROS, body, declared, declared).port_mapping_plan
        assert not plan.applied
        (warning,) = [w for w in plan.warnings if w.startswith("port mapping: ")]
        reason = warning.removeprefix("port mapping: ").removesuffix(
            ", so nothing was paired by position; port names were translated by name shape instead"
        )
        assert reason != warning.removeprefix("port mapping: ")
        assert proposal.deployment is not None and proposal.used_port_count
        assert proposal.consistent is None
        assert proposal.missing_ports == [] and proposal.missing_port_count == 0
        (note,) = [n for n in proposal.notes if n.startswith("The proposal was not checked")]
        assert note == (
            f"The proposal was not checked against the port names the config uses: "
            f"{reason}.  A translation with this device declared pairs no port by "
            f"position either."
        )

    def test_that_note_is_cut_to_size(self) -> None:
        """The reason names the factory names the config looks a port
        up by, which are the config's own text."""
        long = "x" * 5_000
        body = (
            _ROS_TOP + _ROS_ETH
            + f"set [ find default-name={long} ] name=a\nset [ find default-name={long} ] name=b\n"
            + "/ip address\nadd address=192.0.2.1/24 interface=ether2\n"
        )
        proposal = propose_deployment(ROUTEROS, body, REGISTRY)
        assert proposal.consistent is None
        (note,) = [n for n in proposal.notes if n.startswith("The proposal was not checked")]
        assert len(note) == MAX_NOTE_LENGTH and note.endswith(" \u2026")


class TestEveryDetector:
    """Whatever a vendor's detector reads, the text is not vouched for.
    These bodies state no device; reading them must cost what their
    length costs."""

    BODIES = {
        "spaces": " " * 400_000,
        "blank lines": "\n" * 200_000,
        "lines of spaces": "   \n" * 100_000,
        "one token": "x" * 500_000,
        "comment marks": "; " * 200_000,
        "member lines": '   member 1 type "X"\n' * 50_000,
        "a word again and again": "module " * 60_000,
        "a line of bays": "flexible-module " + "A " * 100_000,
        "tabs then a word": ("\t" * 2_000 + "member\n") * 100,
        "member blocks with no number": "vsf member\n    type\n" * 100_000,
        "control characters": "\x00\x0b\x0c\x1c\x85\u2028" * 50_000,
    }

    @pytest.mark.parametrize("vendor", detection_vendors())
    @pytest.mark.parametrize("title", sorted(BODIES))
    def test_text_that_states_no_device_is_read_in_time_that_fits_its_length(
        self, vendor: str, title: str,
    ) -> None:
        codec = get_codec(_CODEC_OF[vendor])
        # A few milliseconds when the work is linear; minutes when a
        # pattern backtracks over a run.  The margin is for a loaded
        # machine.
        proposal = _within(5.0, lambda: propose_deployment(codec, self.BODIES[title], REGISTRY))
        assert proposal.deployment is None and proposal.notes
        assert len(proposal.model_dump_json()) < 20_000


class TestTheAossDetectorOnTextMadeToBeSlow:
    """Each tail is built to make one pattern of the detector go back
    over a run it has already crossed.  ``TestEveryDetector`` cannot
    reach most of them: its bodies state no device, and the detector
    returns before the patterns for modules and members run.  Here the
    text states one -- a chassis line, a ``stacking`` header, a ``vsf``
    header -- and the tail follows it.  The detector is called by
    itself: with a device stated, a proposal goes on to parse the text,
    and the parser's cost is not what this pins."""

    PREFIXES = {
        "nothing stated": "",
        "a chassis": _JL322A_TOP,
        "a stacking header": _STACK_BANNER + "stacking\n",
        "a vsf header": _STACK_BANNER + "vsf\n",
    }
    TAILS = {
        "a module word and spaces": "flexible-module" + " " * 300_000,
        "a bay and spaces": "flexible-module A" + " " * 300_000 + "type",
        "module lines that trail off": ("flexible-module A type" + " " * 3000 + "\n") * 100,
        "a line card word and spaces": "module" + " " * 300_000 + "x",
        "line card lines that trail off": ("module a" + " " * 3000 + "\n") * 100,
        "blank lines": "\n" * 300_000,
        "lines of spaces": "   \n" * 100_000,
        "member and spaces": ("   member" + " " * 3000 + "\n") * 100,
        "a member, spaces, type": "   member 1" + " " * 300_000 + "type",
        "member module lines that trail off": ("   member 1 flexible-module A" + " " * 3000 + "\n") * 100,
        "type and spaces": "   type" + " " * 300_000,
        "member blocks with nothing in them": "".join(f"   member {n}\n" for n in range(50_000)),
        "one line of member types": "   " + "member 1 type " * 50_000,
        "more members than any stack": "".join(f'   member {n} type "JL322A"\n' for n in range(20_000)),
        "modules of members nothing states": "".join(
            f"   member {n} flexible-module A type JL083A\n" for n in range(50_000)
        ),
        "module lines no pattern reads": "   member 1 flexible-module AB type JL083A\n" * 50_000,
        "chassis lines no pattern reads": "module 1 type jl322a spare\n" * 50_000,
        "an open quote, again and again": '   member 1 type "\n' * 100_000,
        "tabs then a word": ("\t" * 3000 + "member\n") * 100,
        "stanza headers": "stacking\n" * 100_000,
        "headers that trail off": ("vsf" + " " * 3000 + "\n") * 100,
        "banners": "; X Configuration Editor\n" * 100_000,
        "a comment mark, an id and spaces": ("; JL322A" + " " * 3000 + "\n") * 100,
    }

    @pytest.mark.parametrize("prefix", sorted(PREFIXES))
    @pytest.mark.parametrize("tail", sorted(TAILS))
    def test_the_work_fits_the_length_of_the_text(self, prefix: str, tail: str) -> None:
        text = self.PREFIXES[prefix] + self.TAILS[tail]
        # Well under a second each when measured; a pattern that goes
        # back over a run of 300,000 needs minutes.
        detected = _within(5.0, lambda: detect_deployment(text))
        # And what comes back does not grow with the text either.
        if detected is not None:
            assert sum(map(len, detected.notes)) < 4_000


class TestTheBoundOnEachPattern:
    """Every pattern takes a bounded id, number and part, and a part
    ends where the line or a space does.  One pattern's bounds do not
    vouch for another's, so each is pinned on a line of its own."""

    @pytest.mark.parametrize(
        ("text", "said"),
        [
            ("; hpStack_" + "x" * 100_000 + " Configuration Editor\n", "does not say which device"),
            (
                _STACK_BANNER + 'vsf\n   member 1\n      type "' + _LONG + '"\n      exit\n   exit\n',
                "no `type` line that could be read for member 1",
            ),
            (
                _stanza('member 1 type "JL322A"', "member 1 flexible-module A type " + _LONG),
                "could not be read as a module",
            ),
            (_JL322A_TOP + "flexible-module A type " + _LONG + "\n", "could not be read as a module"),
            (
                "; JL322A Configuration Editor; Created on release #WC.16.07.0003\nmodule 1 type " + _LONG + "\n",
                "could not be read as the chassis line",
            ),
        ],
        ids=["a banner id", "a nested type", "a member's module", "a module", "the chassis line"],
    )
    def test_a_part_or_an_id_of_any_length_is_not_taken(self, text: str, said: str) -> None:
        """A hundred thousand characters where a part goes.  Taken, it
        came back in the answer several times over."""
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert any(said in n for n in proposal.notes), proposal.notes
        assert len(proposal.model_dump_json()) < 6_000

    @pytest.mark.parametrize(
        ("text", "members", "said"),
        [
            (
                _stanza('member 1 type "JL322A"', "member " + "9" * 5000 + " flexible-module A type JL083A"),
                [(1, "JL322A", {})],
                "could not be read as a module",
            ),
            (
                _STACK_BANNER + 'vsf\n   member 1\n      type "JL557A"\n      exit\n   member ' + "9" * 5000
                + '\n      type "JL557A"\n      exit\n   exit\n',
                [(1, "JL557A", {})],
                "whose number could not be read",
            ),
        ],
        ids=["on a module line", "on a nested header"],
    )
    def test_a_member_number_no_device_prints_loses_its_own_line_and_no_other(
        self, text: str, members: list, said: str,
    ) -> None:
        """A number of thousands of digits is past what ``int`` will
        convert.  Read whole it raised, and the member that WAS read
        went with it."""
        detected = detect_deployment(text)
        assert _members(detected) == members
        assert any(said in n for n in detected.notes), detected.notes
        assert propose_deployment(AOSS, text, REGISTRY).deployment is not None

    @pytest.mark.parametrize(
        ("text", "members", "said"),
        [
            (
                _JL322A_TOP + "flexible-module A type JL083A#ABB\n",
                [(None, "JL322A", {})],
                "1 line(s) begin `flexible-module",
            ),
            (
                _JL322A_TOP + 'flexible-module A type "JL083A-B21"\n',
                [(None, "JL322A", {})],
                "1 line(s) begin `flexible-module",
            ),
            (
                _stanza('member 1 type "JL322A"', "member 1 flexible-module A type JL083A#ABB"),
                [(1, "JL322A", {})],
                "flexible-module <bay> type` and could not be read as a module",
            ),
            (
                _STACK_BANNER + 'vsf\n   member 1\n      type "JL557A-B21"\n      exit\n   exit\n',
                [],
                "no `type` line that could be read for member 1",
            ),
            (
                _STACK_BANNER + "vsf\n   member 1\n      type JL557A#ABB\n      exit\n   exit\n",
                [],
                "no `type` line that could be read for member 1",
            ),
        ],
        ids=["a module, option code", "a module, order suffix", "a member's module", "a nested type, suffix",
             "a nested type, option code"],
    )
    def test_a_part_with_more_after_it_is_not_the_part_before_it(
        self, text: str, members: list, said: str,
    ) -> None:
        """``JL083A#ABB`` is an order code, not a JL083A.  Cut at the
        ``#`` it names a module the line does not state."""
        detected = detect_deployment(text)
        assert _members(detected) == members
        assert any(said in n for n in detected.notes), detected.notes


class TestSmallThingsNothingElsePins:
    def test_a_part_a_bay_and_a_module_come_back_in_capitals(self) -> None:
        """A registry is looked up by the part as HPE writes it; a
        config prints it in either case (``module 1 type jl322a``)."""
        detected = detect_deployment(_stanza('member 1 type "jl322a"', "member 1 flexible-module a type jl083a"))
        assert _members(detected) == [(1, "JL322A", {"A": "JL083A"})]
        nested = _STACK_BANNER + 'vsf\n   member 1\n      type "jl557a"\n      exit\n   exit\n'
        assert _members(detect_deployment(nested)) == [(1, "JL557A", {})]

    def test_what_is_said_of_a_stack_with_no_module_and_a_switch_with_one(self) -> None:
        """The remark about a bay is made where a bay is stated, and
        only there."""
        member = (
            "A member line shows what the stack is provisioned for; a member can be "
            "configured before it is connected."
        )
        module = (
            "A flexible-module line shows what the bay is provisioned for; it does not "
            "show that a module is fitted."
        )
        assert detect_deployment(_stanza('member 1 type "JL322A"')).notes == [member]
        assert detect_deployment(STACKED).notes == [member, module]
        assert detect_deployment(STANDALONE).notes == [module]

    def test_a_second_banner_is_said_of_a_stack_too(self) -> None:
        text = "; JL320A Configuration Editor; Created on release #WC.16.07.0003\n" + _stanza('member 1 type "JL322A"')
        assert detect_deployment(text).notes[-1] == (
            "The config has more than one banner (JL320A, then hpStack_WC); the first was read."
        )

    def test_an_indented_module_1_line_is_not_the_chassis_line(self) -> None:
        """``module 1 type`` under another stanza states no chassis,
        and is not a chassis line that failed to."""
        stacked = detect_deployment(_stanza('member 1 type "JL322A"', "module 1 type jl322a"))
        assert not [n for n in stacked.notes if "`module 1` line" in n]
        alone = detect_deployment(_JL322A_TOP + "interface 1\n   module 1 type jl322a#abb\n   exit\n")
        assert alone.notes == []

    def test_an_indented_module_line_is_not_a_module_of_the_switch(self) -> None:
        detected = detect_deployment(_JL322A_TOP + "interface 1\n   flexible-module A type JL083A#ABB\n   exit\n")
        assert _members(detected) == [(None, "JL322A", {})] and detected.notes == []

    def test_a_member_line_inside_a_vsf_stanza_does_not_head_a_block(self) -> None:
        """``member 2 priority 100`` is a line about member 2, not the
        header of a block for it: it ends no block and starts none."""
        text = _STACK_BANNER + (
            'vsf\n   member 1\n      member 2 priority 100\n      type "JL557A"\n      exit\n   exit\n'
        )
        detected = detect_deployment(text)
        assert _members(detected) == [(1, "JL557A", {})]
        assert detected.notes == [
            "A member line shows what the stack is provisioned for; a member can be configured before it is connected."
        ]

    def test_a_vsf_block_with_two_type_lines(self) -> None:
        """The last is used and the two are said to differ, as for a
        member stated twice anywhere else."""
        text = _STACK_BANNER + 'vsf\n   member 1\n      type "JL557A"\n      type "JL262A"\n      exit\n   exit\n'
        detected = detect_deployment(text)
        assert _members(detected) == [(1, "JL262A", {})]
        assert detected.evidence[-1] == 'member 1: type "JL262A"'
        assert any("More than one line states member 1" in n for n in detected.notes)

    def test_the_evidence_for_a_bay_stated_twice_is_the_line_that_was_used(self) -> None:
        detected = detect_deployment(_stanza(
            'member 1 type "JL322A"',
            "member 1 flexible-module A type JL083A",
            "member 1 flexible-module A type JL078A",
        ))
        assert detected.evidence[-1] == "member 1 flexible-module A type JL078A"
        alone = detect_deployment(_JL322A_TOP + "flexible-module A type JL083A\nflexible-module A type JL078A\n")
        assert alone.evidence[-1] == "flexible-module A type JL078A"

    def test_the_configs_word_for_its_stanza_is_in_the_proposal(self) -> None:
        assert [propose_deployment(AOSS, text, REGISTRY).fabric for text in (STANDALONE, STACKED, VSF)] == [
            "", "stacking", "vsf",
        ]

    def test_evidence_a_detector_repeats_is_listed_once(self, monkeypatch) -> None:
        detected = DetectedDeployment(members=[DetectedMember(part="JL322A")], evidence=["a", "b", "a", "b", "c"])
        monkeypatch.setattr(deployment_detect, "_detectors", lambda: {"aruba_aoss": lambda _raw: detected})
        assert propose_deployment(AOSS, STANDALONE, REGISTRY).evidence == ["a", "b", "c"]

    def test_a_member_number_is_not_sent_in_a_mode_that_has_none(self, monkeypatch) -> None:
        """A declaration in a mode without member ids refuses one.  No
        AOS-S text gives a member a number outside a stanza; the next
        detector's may."""
        detected = DetectedDeployment(fabric="", members=[DetectedMember(part="JL322A", id=3)])
        monkeypatch.setattr(deployment_detect, "_detectors", lambda: {"aruba_aoss": lambda _raw: detected})
        proposal = propose_deployment(AOSS, STANDALONE, REGISTRY)
        assert proposal.mode == "standalone" and proposal.deployment.members[0].id is None


class TestWhatHeadsAStanza:
    @pytest.mark.parametrize("header", ["stacking  ", "stacking\t", "vsf "])
    def test_space_after_the_word(self, header: str) -> None:
        """A paste often leaves trailing space on its lines."""
        text = _STACK_BANNER + header + '\n   member 1 type "JL322A"\n   exit\n'
        detected = detect_deployment(text)
        assert detected.fabric == header.strip() and [m.id for m in detected.members] == [1]

    @pytest.mark.parametrize(
        "line",
        ["no stacking\n", "no vsf\n", "interface 1\n   vsf\n   exit\n", "   stacking\n", "stacking enable\n"],
        ids=["no stacking", "no vsf", "the word under another stanza", "the word indented", "the word and more"],
    )
    def test_the_word_elsewhere_is_not_a_stanza(self, line: str) -> None:
        """``no stacking`` is how a 2930M says it is NOT stacked: read
        as a stanza it made a switch that stands alone a stack that
        names no member, and a proposal into none."""
        detected = detect_deployment(_JL322A_TOP + line)
        assert detected.fabric == "" and _members(detected) == [(None, "JL322A", {})]
        assert propose_deployment(AOSS, _JL322A_TOP + line, REGISTRY).mode == "standalone"

    def test_indentation_that_is_not_a_space_or_a_tab(self) -> None:
        """A no-break space indents the line as far as the stanza goes
        -- it is not at the margin -- and no pattern reads it: the line
        is counted, not passed over."""
        text = _STACK_BANNER + "stacking\n" + chr(0xA0) + ' member 1 type "JL322A"\n   exit\n'
        detected = detect_deployment(text)
        assert detected.fabric == "stacking" and detected.members == []
        assert any(n.startswith("1 line(s) of the stanza begin `member <number> type`") for n in detected.notes)


class TestANoteCountsWhatItDoesNotList:
    """The text is whatever was pasted.  A note that named every member
    it had something to say about was megabytes long."""

    @pytest.mark.parametrize(
        ("text", "said"),
        [
            (
                _STACK_BANNER + "vsf\n" + "".join(f"   member {n}\n" for n in range(1, 20_001)) + "   exit\n",
                "no `type` line that could be read for member 1, 2, 3, 4, 5, 6, 7, 8 and 19992 more",
            ),
            (
                _stanza(
                    'member 1 type "JL322A"',
                    *(f"member {n} flexible-module A type JL083A" for n in range(2, 20_002)),
                ),
                "names member 2, 3, 4, 5, 6, 7, 8, 9 and 19992 more",
            ),
            (
                _stanza(
                    *(f'member {n} type "JL322A"' for n in range(1, 5001)),
                    *(f'member {n} type "JL320A"' for n in range(1, 5001)),
                ),
                "states member 1, 2, 3, 4, 5, 6, 7, 8 and 4992 more with different part numbers",
            ),
            (
                _stanza(*(
                    line for n in range(1, 5001) for line in (
                        f'member {n} type "JL322A"',
                        f"member {n} flexible-module A type JL083A",
                        f"member {n} flexible-module A type JL078A",
                    )
                )),
                "a bay of member 1, 2, 3, 4, 5, 6, 7, 8 and 4992 more with different modules",
            ),
        ],
        ids=["blocks with no type", "modules of members nothing states", "members stated two ways",
             "bays stated two ways"],
    )
    def test_a_few_members_are_named_and_the_rest_counted(self, text: str, said: str) -> None:
        detected = detect_deployment(text)
        (note,) = [n for n in detected.notes if said in n]
        assert len(note) < 200
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert max(len(n) for n in proposal.notes) <= MAX_NOTE_LENGTH
        assert len(proposal.model_dump_json()) < 12_000

    @pytest.mark.parametrize(("blocks", "ending"), [(8, "member 1, 2, 3, 4, 5, 6, 7, 8;"), (9, "7, 8 and 1 more;")])
    def test_where_the_counting_starts(self, blocks: int, ending: str) -> None:
        text = _STACK_BANNER + "vsf\n" + "".join(f"   member {n}\n" for n in range(1, blocks + 1)) + "   exit\n"
        (note,) = [n for n in detect_deployment(text).notes if "no `type` line" in n]
        assert ending in note

    def test_the_missing_port_note_lists_eight_and_counts_from_the_ninth(self) -> None:
        def note(last: int) -> str:
            text = _JL322A_TOP + f"vlan 1\n   untagged 1-48,1/1-1/{last}\n   exit\n"
            (said,) = [n for n in propose_deployment(AOSS, text, REGISTRY).notes if "port name(s)" in n]
            return said

        assert "(1/1, 1/2, 1/3, 1/4, 1/5, 1/6, 1/7, 1/8)" in note(8)
        assert "(1/1, 1/2, 1/3, 1/4, 1/5, 1/6, 1/7, 1/8 and 1 more)" in note(9)


class TestWhatADetectorHandsBackIsCutToSize:
    """The next detector may not keep its notes short or put its reason
    first.  What a proposal carries does not depend on it."""

    @staticmethod
    def _answering(monkeypatch, detected: DetectedDeployment) -> None:
        monkeypatch.setattr(deployment_detect, "_detectors", lambda: {"aruba_aoss": lambda _raw: detected})

    def test_the_caps_are_what_the_documents_say(self) -> None:
        """A client sizes its list for these.  Each is compared with
        the constant elsewhere, which a change to the constant passes."""
        assert (MAX_EVIDENCE_LINES, MAX_MISSING_PORTS, MAX_NOTES, MAX_NOTE_LENGTH) == (136, 256, 24, 600)

    def test_long_notes_many_notes_and_long_evidence(self, monkeypatch) -> None:
        self._answering(monkeypatch, DetectedDeployment(
            members=[DetectedMember(part="JL322A")],
            evidence=[f"line {n}" for n in range(500)],
            notes=[f"remark {n} " + "x" * 5000 for n in range(40)],
        ))
        proposal = propose_deployment(AOSS, STANDALONE, REGISTRY)
        assert proposal.deployment is not None
        assert proposal.evidence == [f"line {n}" for n in range(MAX_EVIDENCE_LINES)]
        remarks = proposal.notes[:MAX_NOTES]
        assert [n.split()[1] for n in remarks] == [str(n) for n in range(MAX_NOTES)]
        assert {len(n) for n in remarks} == {MAX_NOTE_LENGTH}
        assert proposal.notes[MAX_NOTES:MAX_NOTES + 2] == [
            "16 more remark(s) about the hardware lines are not shown.",
            "The config has 500 hardware lines; the first 136 are listed.",
        ]
        assert len(proposal.model_dump_json()) < 30_000

    def test_a_list_that_fits_is_not_said_to_be_cut(self) -> None:
        for text in (STANDALONE, STACKED, VSF, CAPTURE_2930M):
            notes = propose_deployment(AOSS, text, REGISTRY).notes
            assert not [n for n in notes if "not shown" in n or "are listed" in n]

    def test_a_detector_that_gives_no_reason_gets_one(self, monkeypatch) -> None:
        self._answering(monkeypatch, DetectedDeployment(members=[], notes=[]))
        proposal = propose_deployment(AOSS, STANDALONE, REGISTRY)
        assert proposal.deployment is None and not proposal.stated
        assert proposal.notes == [
            "The lines that state the hardware name no device's model; declare the device yourself."
        ]

    def test_with_no_member_the_detectors_first_note_stays_first(self, monkeypatch) -> None:
        """The rule a detector has to follow: with no member read, its
        reason goes first.  What is added here goes after it."""
        self._answering(monkeypatch, DetectedDeployment(
            members=[], evidence=[f"line {n}" for n in range(500)], notes=["the reason", "a remark"],
        ))
        proposal = propose_deployment(AOSS, STANDALONE, REGISTRY)
        assert proposal.notes == [
            "the reason", "a remark", "The config has 500 hardware lines; the first 136 are listed.",
        ]

    def test_the_evidence_is_the_lines_that_were_used(self) -> None:
        """Member 1 stated three hundred ways and then as what it is.
        The proposal is for the last; the evidence is that line, not
        the first hundred and thirty-four of the others."""
        text = _stanza(*(f'member 1 type "ZZ{n:03d}A"' for n in range(300)), 'member 1 type "JL322A"')
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment is not None
        assert proposal.evidence == ["; hpStack_WC Configuration Editor", "stacking", 'member 1 type "JL322A"']
        assert any("More than one line states member 1" in n for n in proposal.notes)

    def test_a_line_stated_many_times_does_not_push_another_out(self) -> None:
        text = _stanza(*(['member 1 type "JL322A"'] * 200), "member 1 flexible-module A type JL083A")
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.evidence[-1] == "member 1 flexible-module A type JL083A"
        assert proposal.deployment.members[0].modules == {"A": "JL083A"}

    def test_the_largest_stack_a_declaration_may_list_keeps_its_last_module_line(self) -> None:
        text = _stanza(*(
            line for n in range(1, MAX_DEPLOYMENT_MEMBERS + 1)
            for line in (f'member {n} type "JL322A"', f"member {n} flexible-module A type JL083A")
        ))
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert len(proposal.evidence) == 2 + 2 * MAX_DEPLOYMENT_MEMBERS
        assert proposal.evidence[-2:] == ['member 64 type "JL322A"', "member 64 flexible-module A type JL083A"]
        assert not [n for n in proposal.notes if "are listed" in n]

    def test_evidence_goes_a_member_at_a_time(self) -> None:
        """Whatever order the stanza has them in."""
        text = _stanza(
            "member 2 flexible-module A type JL078A", 'member 2 type "R0M67A"',
            "member 1 flexible-module A type JL083A", 'member 1 type "JL322A"',
        )
        assert detect_deployment(text).evidence == [
            "; hpStack_WC Configuration Editor", "stacking",
            'member 1 type "JL322A"', "member 1 flexible-module A type JL083A",
            'member 2 type "R0M67A"', "member 2 flexible-module A type JL078A",
        ]


class TestMoreThatTheDetectorSaysItDidNotRead:
    """The same for a module, a nested member and the chassis line as
    for a ``member <n> type`` line: what set out to state hardware and
    was not read is counted, and what was chosen between two is said."""

    def test_a_module_line_of_a_stack_that_could_not_be_read(self) -> None:
        """The config STATES the module.  Without the note the proposal
        has an empty bay and blames a module "the config does not
        state"."""
        text = _stanza(
            'member 1 type "JL322A"',
            "member 1 flexible-module A type JL083A#ABB",
            "member 1 flexible-module AB type JL083A",
        ) + "vlan 1\n   untagged 1/1-1/48,1/A1-1/A4\n   exit\n"
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment.members[0].modules == {}
        assert proposal.missing_ports == ["1/A1", "1/A2", "1/A3", "1/A4"]
        (note,) = [n for n in proposal.notes if "could not be read as a module" in n]
        assert note.startswith("2 line(s) of the stanza begin `member <number> flexible-module <bay> type`")
        assert "a bay may be proposed empty" in note

    def test_a_module_line_of_a_switch_that_is_not_stacked(self) -> None:
        text = _JL322A_TOP + "flexible-module A type JL083A-B21\nvlan 1\n   untagged 1-48,A1-A4\n   exit\n"
        proposal = propose_deployment(AOSS, text, REGISTRY)
        assert proposal.deployment.members[0].modules == {} and proposal.missing_port_count == 4
        (note,) = [n for n in proposal.notes if "could not be read as a module" in n]
        assert note.startswith("1 line(s) begin `flexible-module <bay> type`")

    def test_a_vsf_block_whose_number_could_not_be_read_is_not_the_block_before(self) -> None:
        """``member 1`` has no type line; ``member 2x`` has one.  The
        type line is not member 1's: read on past the header it could
        not read, the detector proposed member 1 as that model."""
        text = _STACK_BANNER + 'vsf\n   member 1\n      exit\n   member 2x\n      type "JL557A"\n      exit\n   exit\n'
        detected = detect_deployment(text)
        assert detected.members == []
        assert "no line in it names a member" in detected.notes[0]
        assert any("1 line(s) of the stanza begin a `member` block whose number could not be read" in n
                   for n in detected.notes)
        assert any("no `type` line that could be read for member 1;" in n for n in detected.notes)

    def test_a_vsf_member_dropped_for_its_number_is_said(self) -> None:
        text = _STACK_BANNER + (
            'vsf\n   member 1\n      type "JL557A"\n      exit\n'
            '   member 1234567\n      type "JL557A"\n      exit\n   exit\n'
        )
        detected = detect_deployment(text)
        assert _members(detected) == [(1, "JL557A", {})]
        assert any("whose number could not be read" in n for n in detected.notes)

    def test_a_vsf_member_headed_twice_and_typed_once_has_a_type(self) -> None:
        text = _STACK_BANNER + (
            'vsf\n   member 1\n      type "JL557A"\n      exit\n   member 1\n      priority 200\n      exit\n   exit\n'
        )
        detected = detect_deployment(text)
        assert _members(detected) == [(1, "JL557A", {})]
        assert not [n for n in detected.notes if "no `type` line" in n]

    def test_a_member_line_that_stops_at_the_word_type(self) -> None:
        detected = detect_deployment(_stanza('member 1 type "JL322A"', "member 2 type"))
        assert _members(detected) == [(1, "JL322A", {})]
        assert any(n.startswith("1 line(s) of the stanza begin `member <number> type`") for n in detected.notes)

    @pytest.mark.parametrize(
        ("text", "members", "said"),
        [
            (
                _stanza('member 1 type "JL322A"', "member 1 flexible-module A type JL083A",
                        "member 1 flexible-module A type JL078A"),
                [(1, "JL322A", {"A": "JL078A"})],
                "More than one line states a bay of member 1 with different modules; the last was used.",
            ),
            (
                _JL322A_TOP + "flexible-module A type JL083A\nflexible-module A type JL078A\n",
                [(None, "JL322A", {"A": "JL078A"})],
                "More than one line states a bay with different modules; the last was used.",
            ),
            (
                "; JL322A Configuration Editor; Created on release #WC.16.07.0003\n"
                "; JL320A Configuration Editor; Created on release #WC.16.07.0003\n",
                [(None, "JL322A", {})],
                "The config has more than one banner (JL322A, then JL320A); the first was read.",
            ),
            (
                _JL322A_TOP + "module 1 type jl320a\n",
                [(None, "JL322A", {})],
                "The config has more than one `module 1` line (JL322A, then JL320A); the first was used.",
            ),
            (
                "; JL322A Configuration Editor; Created on release #WC.16.07.0003\n"
                'stacking\n   member 1 type "JL322A"\n   exit\n',
                [(1, "JL322A", {})],
                "The banner names one switch (JL322A) and the config has a `stacking` stanza; the stanza was read.",
            ),
            (
                _stanza('member 1 type "JL322A"') + "module 1 type jl322a\n",
                [(1, "JL322A", {})],
                "The config has a `module 1` line, which a switch that is not stacked prints, and a `stacking` "
                "stanza; the stanza was read.",
            ),
            (
                "; JL320A Configuration Editor; Created on release #WC.16.07.0003\nmodule 1 type jl322a spare\n",
                [(None, "JL320A", {})],
                "1 line(s) begin `module 1 type` and could not be read as the chassis line; each was left out.",
            ),
        ],
        ids=["a bay of a member twice", "a bay twice", "two banners", "two module 1 lines",
             "a part banner and a stanza", "a module 1 line and a stanza", "a module 1 line with more on it"],
    )
    def test_what_was_chosen_between_two_is_said(self, text: str, members: list, said: str) -> None:
        detected = detect_deployment(text)
        assert _members(detected) == members
        assert said in detected.notes, detected.notes

    def test_a_bay_stated_twice_the_same_is_not_a_contradiction(self) -> None:
        text = _JL322A_TOP + "flexible-module A type JL083A\nflexible-module A type jl083a\n"
        assert not [n for n in detect_deployment(text).notes if "More than one" in n]

    def test_a_module_1_line_with_no_banner(self) -> None:
        """The banner is not what a note is about when there is none."""
        detected = detect_deployment('hostname "sw"\nmodule 1 type jl322a\n')
        assert _members(detected) == [(None, "JL322A", {})]
        assert detected.notes == [] and detected.evidence == ["module 1 type jl322a"]

    def test_a_module_1_line_that_could_not_be_read_and_no_banner(self) -> None:
        detected = detect_deployment('hostname "sw"\nmodule 1 type jl322a#abb\n')
        assert detected.members == [] and detected.fabric == ""
        assert detected.notes == [
            "The config has a `module 1` line, but it could not be read as a chassis part number, and no "
            "banner names a model."
        ]

    @pytest.mark.parametrize(
        "name",
        [
            "aruba_central_5memberstack_rendered.cfg",
            "hpe_community_2920_wb1608_dhcp_snooping.cfg",
            "hpe_community_2930f_wc1607_intervlan.cfg",
            "hpe_community_2930f_wc1610_dhcp_server.cfg",
            "hpe_community_5406rzl2_kb1515.cfg",
            "user_contrib_2930m_wc1611.cfg",
        ],
    )
    def test_nothing_of_the_kind_is_said_of_a_config_a_device_printed(self, name: str) -> None:
        """Every one of these notes is about text no device prints.
        On the committed captures the detector says only what a line
        cannot show."""
        detected = detect_deployment(_capture(name))
        cannot_show = (
            "A member line shows what the stack is provisioned for",
            "A flexible-module line shows what the bay is provisioned for",
            "The config lists line cards in lettered slots",
        )
        assert not [n for n in detected.notes if not n.startswith(cannot_show)], detected.notes

    def test_every_committed_capture_is_in_that_list(self) -> None:
        tested = {
            "aruba_central_5memberstack_rendered.cfg", "hpe_community_2920_wb1608_dhcp_snooping.cfg",
            "hpe_community_2930f_wc1607_intervlan.cfg", "hpe_community_2930f_wc1610_dhcp_server.cfg",
            "hpe_community_5406rzl2_kb1515.cfg", "user_contrib_2930m_wc1611.cfg",
        }
        assert {path.name for path in FIXTURES.glob("*.cfg")} == tested


class TestTheRequest:
    def test_the_text_is_capped_like_a_plan_requests(self) -> None:
        """This endpoint parses the text too."""
        from netcanon.api.routes.migration import DeploymentDetectRequest, MigrationPlanRequest

        (cap,) = [m.max_length for m in MigrationPlanRequest.model_fields["raw_text"].metadata]
        assert DeploymentDetectRequest(source="aruba_aoss", raw_text="x" * cap).raw_text is not None
        with pytest.raises(ValueError, match="at most"):
            DeploymentDetectRequest(source="aruba_aoss", raw_text="x" * (cap + 1))


class TestTheWholeCorridorWithoutTypingTheSource:
    def test_detect_then_translate(self) -> None:
        """What the picker in the rename modal will do: read the source
        device from the config, then pair it with the chosen target."""
        proposal = propose_deployment(AOSS, CAPTURE_2930F_48, REGISTRY)
        source = compile_deployment(
            Deployment(vendor="aruba_aoss", **proposal.deployment.model_dump()), REGISTRY,
        )
        target = compile_deployment(
            Deployment(vendor="aruba_aoss", mode="stacked", members=[
                {"model": "JL322A", "id": 1, "modules": {"A": "JL083A"}},
            ]),
            REGISTRY,
        )
        job = run_plan_with_models(AOSS, AOSS, CAPTURE_2930F_48, source, target)
        # Held for the manager account AOS-S leaves out (it holds no
        # password in this printout), and for no port.
        assert job.status == MigrationJobStatus.partial
        assert job.error == (
            "The target left out 1 record(s), or wrote them otherwise than the "
            "source states them, for a reason of its own; the job's warnings "
            "name each."
        )
        assert job.port_renames["49"] == "1/A1"
        assert len(job.port_mapping_plan.used_pairings) == 52

    def test_a_fabric_read_from_its_config_lands_on_a_stack_member_by_member(self) -> None:
        """A stack on both sides, the source never typed.  The fabric's
        members are numbered 1 and 3 in its own ``vsf`` stanza; the
        proposal lists them in that order, so member 3 is the second
        member and lands on member 2 of the stack -- and the plan says
        which member went to which."""
        proposal = propose_deployment(AOSS, VSF, REGISTRY)
        assert [m.id for m in proposal.deployment.members] == [1, 3]
        source = compile_deployment(
            Deployment(vendor="aruba_aoss", **proposal.deployment.model_dump()), REGISTRY,
        )
        target = compile_deployment(
            Deployment(vendor="aruba_aoss", mode="stacked", members=[
                {"model": "JL322A", "id": 1, "modules": {"A": "JL083A"}},
                {"model": "JL322A", "id": 2, "modules": {"A": "JL083A"}},
            ]),
            REGISTRY,
        )
        job = run_plan_with_models(AOSS, AOSS, VSF, source, target)
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.completed
        assert plan.off_inventory == [] and plan.unplaced == []
        # 104 ports, less the five the fabric uses as its own links.
        assert len(plan.used_pairings) == 99
        assert (job.port_renames["3/1"], job.port_renames["3/48"]) == ("2/1", "2/48")
        assert (job.port_renames["1/50"], job.port_renames["3/50"]) == ("1/A2", "2/A2")
        assert "1/5" not in job.port_renames
        (line,) = [w for w in job.warnings if "pair in the order they are declared" in w]
        assert line.endswith("source member 3 with target member 2")
        assert "vsf" not in job.rendered and "aabbcc" not in job.rendered


class TestDetectorTable:
    def test_every_detector_belongs_to_a_vendor_some_codec_has(self) -> None:
        from netcanon.migration.codecs.registry import list_public_codecs

        vendors = {get_codec(name).capabilities.vendor_id for name in list_public_codecs()}
        assert set(detection_vendors()) <= vendors
        assert "aruba_aoss" in detection_vendors()

    def test_a_detector_that_returns_nothing_is_not_an_error(self, monkeypatch) -> None:
        monkeypatch.setattr(deployment_detect, "_detectors", lambda: {"aruba_aoss": lambda _raw: None})
        proposal = propose_deployment(AOSS, CAPTURE_2930F_48, REGISTRY)
        assert not proposal.stated and proposal.deployment is None


class TestTheNoteAboutMissingPortsIsBounded:
    """The detector's own notes are capped in number and in length.
    The note the proposal adds afterwards, about port names the
    proposed device does not have, repeated the first eight of them
    whole: with a name of a hundred thousand characters it was a note
    of eight hundred thousand, and each of up to 256 names in
    ``missing_ports`` had no bound either."""

    def test_a_long_port_name_is_cut_short(self) -> None:
        long = "x" * 100_000
        ports = "".join(f"interface {long}{n}\n   name \"p\"\n   exit\n" for n in range(12))
        raw = (
            "; JL260A Configuration Editor; Created on release #WC.16.07.0002\n"
            'hostname "sw"\n' + ports
        )
        proposal = propose_deployment(get_codec("aruba_aoss"), raw, REGISTRY)
        assert proposal.missing_port_count == 12
        assert len(proposal.missing_ports) == 12
        assert max(len(name) for name in proposal.missing_ports) == deployment_detect.MAX_PORT_NAME_SHOWN
        assert all(name.endswith("…") for name in proposal.missing_ports)
        assert max(len(note) for note in proposal.notes) <= MAX_NOTE_LENGTH
        (said,) = [note for note in proposal.notes if "does not have" in note]
        assert "The config uses 12 port name(s)" in said and "and 4 more" in said

    def test_an_ordinary_name_is_repeated_whole(self) -> None:
        raw = (
            "; JL260A Configuration Editor; Created on release #WC.16.07.0002\n"
            'hostname "sw"\ninterface A1\n   name "p"\n   exit\n'
        )
        proposal = propose_deployment(get_codec("aruba_aoss"), raw, REGISTRY)
        assert proposal.missing_ports == ["A1"]
        assert any("(A1)" in note for note in proposal.notes)

    def test_the_cut_is_at_the_named_length(self) -> None:
        """A name of exactly the bound is whole; one character more
        and it is cut to the bound, mark included."""
        bound = deployment_detect.MAX_PORT_NAME_SHOWN
        whole, over = "A" + "1" * (bound - 1), "B" + "2" * bound
        raw = (
            "; JL260A Configuration Editor; Created on release #WC.16.07.0002\n"
            'hostname "sw"\n'
            f'interface {whole}\n   name "p"\n   exit\n'
            f'interface {over}\n   name "q"\n   exit\n'
        )
        proposal = propose_deployment(get_codec("aruba_aoss"), raw, REGISTRY)
        assert sorted(proposal.missing_ports) == [whole, over[: bound - 1] + "…"]


# ---------------------------------------------------------------------------
# The Catalyst detector (IOS-XE)
# ---------------------------------------------------------------------------

IOSXE_CLI = get_codec("cisco_iosxe_cli")
IOSXE_NETCONF = get_codec("cisco_iosxe")

#: A real C9300-24UX, switch 1, its module bay not stated: the one
#: committed capture with a ``switch N provision`` line.
CAPTURE_C9300_24UX = (
    REPO_ROOT / "tests/fixtures/real/cisco_iosxe/user_contrib_cat9300_iosxe1712.txt"
).read_text(encoding="utf-8")

#: The names of that capture that are not ports of a C9300-24UX with
#: its bay empty, typed by hand: the interfaces a C9300 config holds
#: for every network module the bay can take, and the app-hosting
#: interface.
_C9300_24UX_NOT_ON_THE_BARE_SWITCH = [
    *(f"GigabitEthernet1/1/{n}" for n in range(1, 5)),
    *(f"TenGigabitEthernet1/1/{n}" for n in range(1, 9)),
    "FortyGigabitEthernet1/1/1", "FortyGigabitEthernet1/1/2",
    "TwentyFiveGigE1/1/1", "TwentyFiveGigE1/1/2",
    "AppGigabitEthernet1/0/1",
]


def _catalyst(*lines: str, ports: tuple[str, ...] = ()) -> str:
    """A Catalyst config: *lines* at the top, then an interface stanza
    for each of *ports*."""
    body = "".join(f"interface {port}\n description p\n!\n" for port in ports)
    return "hostname sw\n!\n" + "".join(line + "\n" for line in lines) + "!\n" + body + "end\n"


class TestCatalystDetector:
    def test_the_capture(self) -> None:
        detected = catalyst_detect.detect_deployment(CAPTURE_C9300_24UX)
        assert detected.fabric == "switch"
        assert _members(detected) == [(1, "C9300-24UX", {})]
        assert detected.evidence == ["switch 1 provision c9300-24ux"]

    def test_a_stack_comes_back_in_switch_order(self) -> None:
        text = _catalyst(
            "switch 3 provision c9300-48p", "switch 1 provision c9300-24ux",
            "switch 2 provision c9300-48uxm",
        )
        detected = catalyst_detect.detect_deployment(text)
        assert _members(detected) == [
            (1, "C9300-24UX", {}), (2, "C9300-48UXM", {}), (3, "C9300-48P", {}),
        ]
        assert detected.evidence == [
            "switch 1 provision c9300-24ux", "switch 2 provision c9300-48uxm",
            "switch 3 provision c9300-48p",
        ]

    def test_a_switch_that_is_alone_keeps_its_number(self) -> None:
        detected = catalyst_detect.detect_deployment(_catalyst("switch 3 provision c9300-24p"))
        assert _members(detected) == [(3, "C9300-24P", {})]

    @pytest.mark.parametrize(
        "text",
        [
            "hostname sw\n",
            "",
            _catalyst("switch 1 priority 15"),
            _catalyst("switchport provision c9300-24p"),
            _catalyst("no switch 1 provision c9300-24p"),
            # A line of a stanza, not of the top of the config.
            "interface GigabitEthernet1/0/1\n switch 1 provision c9300-24p\n!\n",
            "interface GigabitEthernet1/0/1\n\tswitch 1 provision c9300-24p\n!\n",
        ],
        ids=["no hardware line", "empty", "a priority line", "switchport",
             "a no form", "indented by a space", "indented by a tab"],
    )
    def test_text_that_states_no_switch(self, text: str) -> None:
        assert catalyst_detect.detect_deployment(text) is None

    def test_the_notes_say_what_the_lines_do_not_prove(self) -> None:
        notes = catalyst_detect.detect_deployment(CAPTURE_C9300_24UX).notes
        assert notes[0].startswith("A `switch <number> provision` line shows what the stack is provisioned for")
        assert "whether or not that switch is in the stack" in notes[0]
        assert notes[1].startswith("No line of the config states a network module")
        assert "no switch is proposed with one fitted" in notes[1]
        assert "declare the module that is fitted" in notes[1]
        assert len(notes) == 2

    def test_windows_line_endings(self) -> None:
        text = _catalyst("switch 1 provision c9300-24p").replace("\n", "\r\n")
        detected = catalyst_detect.detect_deployment(text)
        assert _members(detected) == [(1, "C9300-24P", {})]
        assert detected.evidence == ["switch 1 provision c9300-24p"]

    def test_white_space_after_the_type_is_not_the_type(self) -> None:
        detected = catalyst_detect.detect_deployment(_catalyst("switch  2\tprovision c9300-24p \t"))
        assert _members(detected) == [(2, "C9300-24P", {})]
        assert detected.evidence == ["switch 2 provision c9300-24p"]

    def test_a_banners_line_is_text(self) -> None:
        """A banner is what the switch shows at login.  Its line is not
        a line of the config, to the parser or to the detector."""
        text = "hostname sw\nbanner motd ^C\nswitch 1 provision c9300-48p\n^C\nend\n"
        assert catalyst_detect.detect_deployment(text) is None
        both = "hostname sw\nbanner motd ^C\nswitch 1 provision c9300-48p\n^C\nswitch 2 provision c9300-24p\n"
        assert _members(catalyst_detect.detect_deployment(both)) == [(2, "C9300-24P", {})]

    def test_a_banner_with_no_end_is_not_read_past(self) -> None:
        text = "hostname sw\nbanner motd ^C\nswitch 1 provision c9300-48p\n"
        with pytest.raises(ParseError):
            catalyst_detect.detect_deployment(text)
        proposal = propose_deployment(IOSXE_CLI, text, REGISTRY)
        assert proposal.deployment is None and not proposal.stated
        assert proposal.notes == [
            "The lines that state the hardware could not be read; declare the device yourself."
        ]

    @pytest.mark.parametrize(
        "text",
        [
            '<?xml version="1.0"?>\n<config><native/></config>\n',
            "  \n<data><native><hostname>sw</hostname></native></data>\n",
        ],
        ids=["a declaration", "white space first"],
    )
    def test_xml_is_said_not_to_be_read(self, text: str) -> None:
        detected = catalyst_detect.detect_deployment(text)
        assert detected.members == [] and detected.evidence == []
        (note,) = detected.notes
        assert note.startswith("The config is XML.")
        proposal = propose_deployment(IOSXE_NETCONF, text, REGISTRY)
        assert proposal.deployment is None and not proposal.stated
        assert proposal.notes == [note]

    @pytest.mark.parametrize(
        "line",
        [
            "switch 1 provision c9300-24p extra",
            "switch 1234567 provision c9300-24p",
            "switch x provision c9300-24p",
            "switch 1 provision " + "c" * 33,
            "switch 1 provision -c9300",
            "switch 1 provision c9300_24p",
        ],
        ids=["more after the type", "a number of seven digits", "no number",
             "a type of 33 characters", "a type that begins with a hyphen",
             "an underscore"],
    )
    def test_a_line_no_device_prints_is_counted_and_left_out(self, line: str) -> None:
        detected = catalyst_detect.detect_deployment(_catalyst(line, "switch 2 provision c9300-24p"))
        assert _members(detected) == [(2, "C9300-24P", {})]
        assert detected.notes[2] == (
            "1 line(s) begin `switch <number> provision` and could not be read as "
            "a switch (the number or the type is not in a form a device prints); "
            "each was left out."
        )
        alone = catalyst_detect.detect_deployment(_catalyst(line))
        assert alone.members == [] and alone.fabric == "switch"
        assert alone.notes[0] == (
            "The config has `switch <number> provision` lines, but none could be "
            "read as a switch's number and type."
        )
        assert alone.notes[1].startswith("1 line(s) begin")

    @pytest.mark.parametrize(
        ("line", "number", "part"),
        [
            ("switch 999999 provision c9300-24p", 999999, "C9300-24P"),
            ("switch 1 provision c" + "9" * 31, 1, "C" + "9" * 31),
            ("switch 01 provision C9300-24P", 1, "C9300-24P"),
        ],
        ids=["six digits", "a type of 32 characters", "as typed"],
    )
    def test_the_bounds_are_read_up_to(self, line: str, number: int, part: str) -> None:
        detected = catalyst_detect.detect_deployment(_catalyst(line))
        assert _members(detected) == [(number, part, {})]

    def test_a_switch_stated_twice_is_what_its_last_line_says(self) -> None:
        detected = catalyst_detect.detect_deployment(_catalyst(
            "switch 1 provision c9300-24p", "switch 1 provision c9300-48p",
        ))
        assert _members(detected) == [(1, "C9300-48P", {})]
        assert detected.evidence == ["switch 1 provision c9300-48p"]
        assert detected.notes[2] == (
            "More than one line states switch 1 with different types; the last was used."
        )

    def test_stated_twice_the_same_is_not_a_contradiction(self) -> None:
        detected = catalyst_detect.detect_deployment(_catalyst(
            "switch 1 provision c9300-24p", "switch 1 provision C9300-24P",
        ))
        assert len(detected.notes) == 2

    def test_a_few_switch_numbers_are_named_and_the_rest_counted(self) -> None:
        lines = [f"switch {n} provision c9300-24p\nswitch {n} provision c9300-48p" for n in range(1, 21)]
        detected = catalyst_detect.detect_deployment(_catalyst(*lines))
        assert detected.notes[2] == (
            "More than one line states switch 1, 2, 3, 4, 5, 6, 7, 8 and 12 more "
            "with different types; the last was used."
        )


class TestCatalystProposal:
    def test_the_capture_is_its_switch_with_the_bay_empty(self) -> None:
        proposal = propose_deployment(IOSXE_CLI, CAPTURE_C9300_24UX, REGISTRY)
        assert proposal.family == "cisco_iosxe/C9300" and proposal.mode == "stack"
        assert proposal.fabric == "switch"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [{"model": "C9300-24UX", "id": 1, "modules": {}}],
        }
        # The capture names the interfaces of every module the bay
        # takes; none is fitted in this proposal, so they are said.
        assert proposal.consistent is False
        assert proposal.missing_ports == _C9300_24UX_NOT_ON_THE_BARE_SWITCH
        assert proposal.notes[-1].startswith("The config uses 17 port name(s) the proposed device does not have")

    def test_a_config_that_uses_only_the_switchs_own_ports(self) -> None:
        text = _catalyst(
            "switch 2 provision c9300-24p",
            ports=("GigabitEthernet2/0/1", "GigabitEthernet2/0/24", "GigabitEthernet0/0"),
        )
        proposal = propose_deployment(IOSXE_CLI, text, REGISTRY)
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [{"model": "C9300-24P", "id": 2, "modules": {}}],
        }
        assert proposal.consistent is True and proposal.used_port_count == 3
        assert proposal.inventory.port_count == 25

    def test_the_proposal_is_accepted_as_a_source_deployment(self) -> None:
        text = _catalyst("switch 1 provision c9300-24p", ports=("GigabitEthernet1/0/5",))
        proposal = propose_deployment(IOSXE_CLI, text, REGISTRY)
        compiled = compile_deployment(
            Deployment(vendor="cisco_iosxe", **proposal.deployment.model_dump()), REGISTRY,
        )
        assert compiled.summary() == proposal.inventory

    def test_the_netconf_codec_shares_the_detector(self) -> None:
        """One vendor id, two codecs.  CLI text named as the NETCONF
        codec's is still read for its hardware; it is the parse that
        fails, and that is said."""
        proposal = propose_deployment(IOSXE_NETCONF, CAPTURE_C9300_24UX, REGISTRY)
        assert proposal.deployment is not None and proposal.consistent is None
        assert proposal.notes[-1].startswith("The config could not be parsed")

    def test_a_series_no_family_describes(self) -> None:
        proposal = propose_deployment(IOSXE_CLI, _catalyst("switch 1 provision c1000-24p-4g-l"), REGISTRY)
        assert proposal.stated and proposal.deployment is None
        assert proposal.unknown_parts == ["C1000-24P-4G-L"]
        assert proposal.notes[0].startswith("No model family describes C1000-24P-4G-L")

    def test_a_c9200l_stack(self) -> None:
        """A C9200L's fixed uplinks are module 1 of each switch; the
        config names them and the proposal is consistent."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision c9200l-24p-4x", "switch 2 provision c9200l-48p-4g",
            ports=("GigabitEthernet1/0/24", "TenGigabitEthernet1/1/4",
                   "GigabitEthernet2/0/48", "GigabitEthernet2/1/1"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C9200L" and proposal.mode == "stack"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "C9200L-24P-4X", "id": 1, "modules": {}},
                {"model": "C9200L-48P-4G", "id": 2, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 4

    def test_a_3850_stack(self) -> None:
        """Cisco's own example of the line is ``switch 2 provision
        WS-xxxx``: the type is the part number, WS- and all."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c3850-48p", "switch 9 provision ws-c3850-24xs",
            ports=("GigabitEthernet1/0/48", "TenGigabitEthernet9/0/24"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C3850" and proposal.mode == "stack"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "WS-C3850-48P", "id": 1, "modules": {}},
                {"model": "WS-C3850-24XS", "id": 9, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2

    def test_a_3650_stack(self) -> None:
        """The 3650's command reference: "For type, enter the model
        number of a supported switch", and its example is switch 2
        provision WS-xxxx."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c3650-48pd", "switch 2 provision ws-c3650-24ps",
            ports=("TenGigabitEthernet1/1/4", "GigabitEthernet2/1/4"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C3650" and proposal.mode == "stack"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "WS-C3650-48PD", "id": 1, "modules": {}},
                {"model": "WS-C3650-24PS", "id": 2, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2

    def test_a_c9300l_and_a_c9300lm_stack(self) -> None:
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision c9300l-24p-4g", "switch 2 provision c9300lm-48ux-4y",
            ports=("GigabitEthernet1/1/4", "TwentyFiveGigE2/1/4"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C9300L" and proposal.mode == "stack"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "C9300L-24P-4G", "id": 1, "modules": {}},
                {"model": "C9300LM-48UX-4Y", "id": 2, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2

    def test_a_c9300x_and_a_c9300_stack(self) -> None:
        """Data sheet: a C9300X "Stacks with C9300 SKUs at StackWise-480
        speeds", so the two are one family."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision c9300x-48hx", "switch 2 provision c9300-48p",
            ports=("TenGigabitEthernet1/0/48", "GigabitEthernet2/0/1"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C9300" and proposal.mode == "stack"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "C9300X-48HX", "id": 1, "modules": {}},
                {"model": "C9300-48P", "id": 2, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2

    def test_a_2960x_stack(self) -> None:
        """The 2960-X Security Configuration Guide: "For type, enter the
        model number of a supported switch"."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c2960x-48fpd-l", "switch 2 provision ws-c2960x-24ts-l",
            ports=("TenGigabitEthernet1/0/2", "GigabitEthernet2/0/28"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C2960X" and proposal.mode == "stack"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "WS-C2960X-48FPD-L", "id": 1, "modules": {}},
                {"model": "WS-C2960X-24TS-L", "id": 2, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2

    def test_a_2960xr_stack(self) -> None:
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c2960xr-24td-i", "switch 3 provision ws-c2960xr-48lps-i",
            ports=("TenGigabitEthernet1/0/1", "GigabitEthernet3/0/52"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C2960XR" and proposal.mode == "stack"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "WS-C2960XR-24TD-I", "id": 1, "modules": {}},
                {"model": "WS-C2960XR-48LPS-I", "id": 3, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2

    def test_a_2960x_lan_lite_switch(self) -> None:
        """A LAN Lite switch does not stack: its family's one mode is
        standalone, and the proposal is that mode."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c2960x-24ts-ll", ports=("GigabitEthernet1/0/26",),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C2960X-LL" and proposal.mode == "standalone"
        # A 2960-X has no module bay, and no note says it has one empty.
        assert not any("bay empty" in note for note in proposal.notes)
        assert proposal.deployment.model_dump() == {
            "mode": "standalone", "members": [
                {"model": "WS-C2960X-24TS-LL", "id": 1, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 1

    def test_a_2960x_and_a_2960xr_are_two_families(self) -> None:
        """FAQ: a 2960-X and a 2960-XR "can't be stacked together"."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c2960x-48ts-l", "switch 2 provision ws-c2960xr-48ts-i",
        ), REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("The members belong to different model families")

    def test_a_2960s_stack(self) -> None:
        """The 2960-S configuration guide: "For type, enter the model
        number of the member"; switch numbers 1 to 4."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c2960s-48fpd-l", "switch 4 provision ws-c2960s-24ts-l",
            ports=("TenGigabitEthernet1/0/2", "GigabitEthernet4/0/28"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C2960S" and proposal.mode == "stack"
        # A 2960-S has no module bay, and no note says it has one empty.
        assert not any("bay empty" in note for note in proposal.notes)
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "WS-C2960S-48FPD-L", "id": 1, "modules": {}},
                {"model": "WS-C2960S-24TS-L", "id": 4, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2

    def test_a_2960s_and_a_2960x_are_two_families(self) -> None:
        """Cisco stacks the two, four at most; a deployment is one
        family, so the stack is not proposed."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c2960s-48ts-l", "switch 2 provision ws-c2960x-48ts-l",
        ), REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("The members belong to different model families")

    def test_a_3750x_stack(self) -> None:
        """The 3750-X command reference: "Specify the switch type of the
        new switch before it joins the stack", the model number its
        help strings list.  Which word a 3750-X prints is not
        established; the model key, a PID without its license suffix,
        is what is read."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c3750x-48p", "switch 2 provision ws-c3750x-24s",
            ports=("GigabitEthernet1/0/48", "GigabitEthernet2/0/24"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C3750X" and proposal.mode == "stack"
        assert proposal.deployment.model_dump() == {
            "mode": "stack", "members": [
                {"model": "WS-C3750X-48P", "id": 1, "modules": {}},
                {"model": "WS-C3750X-24S", "id": 2, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2
        # A 3750-X has a bay, and no switch is proposed with a module in it.
        assert any("no switch is proposed with one fitted" in note for note in proposal.notes)

    def test_a_3750x_and_a_3850_are_two_families(self) -> None:
        """A 3750-X stacks over StackWise Plus and a 3850 over
        StackWise-480: no family holds both."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision ws-c3750x-48p", "switch 2 provision ws-c3850-48p",
        ), REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("The members belong to different model families")

    def test_a_9500_pair(self) -> None:
        """Whether a Catalyst 9500 prints a `switch N provision` line is
        not established; one that does is read, in the family's one mode
        with switch numbers, and the label holds the stanza's word."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision c9500-40x", "switch 2 provision c9500-40x",
            ports=("TenGigabitEthernet1/0/40", "TenGigabitEthernet2/0/1"),
        ), REGISTRY)
        assert proposal.family == "cisco_iosxe/C9500" and proposal.mode == "stackwise-virtual"
        assert not any("which is not called that" in note for note in proposal.notes)
        assert proposal.deployment.model_dump() == {
            "mode": "stackwise-virtual", "members": [
                {"model": "C9500-40X", "id": 1, "modules": {}},
                {"model": "C9500-40X", "id": 2, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 2

    def test_a_c9200l_and_a_c9200_are_two_families(self) -> None:
        """Cisco: "Do not stack Cisco Catalyst 9200L Series Switches
        with Cisco Catalyst 9200 Series Switches"."""
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision c9200l-24p-4x", "switch 2 provision c9200-24p",
        ), REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("The members belong to different model families")

    def test_the_higher_scale_models_are_another_family(self) -> None:
        proposal = propose_deployment(IOSXE_CLI, _catalyst(
            "switch 1 provision c9300-24ub", "switch 2 provision c9300-24p",
        ), REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("The members belong to different model families")

    def test_a_switch_number_the_stack_does_not_have(self) -> None:
        proposal = propose_deployment(IOSXE_CLI, _catalyst("switch 9 provision c9300-24p"), REGISTRY)
        assert proposal.deployment is None and proposal.family == "cisco_iosxe/C9300"
        assert proposal.notes[0].startswith("What the config states does not compile as a deployment of")

    def test_a_ninth_switch(self) -> None:
        lines = [f"switch {n} provision c9300-24p" for n in range(1, 10)]
        proposal = propose_deployment(IOSXE_CLI, _catalyst(*lines), REGISTRY)
        assert proposal.deployment is None and len(proposal.members) == 9
        assert proposal.notes[0].startswith("What the config states does not compile as a deployment of")

    def test_nothing_shaped_like_a_mac_address_or_a_serial_is_in_the_proposal(self) -> None:
        dumped = propose_deployment(IOSXE_CLI, CAPTURE_C9300_24UX, REGISTRY).model_dump_json()
        assert not re.search(r"[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}", dumped, re.IGNORECASE)
        assert not re.search(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}", dumped, re.IGNORECASE)


class TestTheCatalystDetectorOnTextMadeToBeSlow:
    """Each tail is built to make the one pattern go back over a run it
    has already crossed, or to make a note grow with the text.  The
    detector is called by itself: the parser's cost is not what this
    pins."""

    PREFIXES = {
        "nothing stated": "",
        "a switch": "switch 1 provision c9300-24p\n",
    }
    TAILS = {
        "the word and spaces": "switch" + " " * 300_000 + "x",
        "a number and spaces": "switch 1" + " " * 300_000 + "provision",
        "a long number": "switch " + "1" * 300_000 + " provision c9300-24p",
        "the keyword and spaces": "switch 1 provision" + " " * 300_000,
        "a long type": "switch 1 provision " + "c" * 300_000,
        "a type of hyphens": "switch 1 provision c" + "-" * 300_000 + " x",
        "a type and spaces": "switch 1 provision c9300-24p" + " " * 300_000 + "x",
        "lines that trail off": ("switch 1 provision c9300-24p" + " " * 3000 + "x\n") * 100,
        "lines no pattern reads": "switch 1 provision c9300-24p x\n" * 50_000,
        "more switches than any stack": "".join(f"switch {n} provision c9300-24p\n" for n in range(50_000)),
        "every switch stated twice": "".join(
            f"switch {n} provision c9300-24p\nswitch {n} provision c9300-48p\n" for n in range(25_000)
        ),
        "blank lines": "\n" * 300_000,
        "lines of spaces": "   \n" * 100_000,
        "tabs then the word": ("\t" * 3000 + "switch\n") * 100,
        "the word again and again": "switch " * 60_000,
        "an open angle bracket after spaces": " " * 300_000 + "<",
    }

    @pytest.mark.parametrize("prefix", sorted(PREFIXES))
    @pytest.mark.parametrize("tail", sorted(TAILS))
    def test_the_work_fits_the_length_of_the_text(self, prefix: str, tail: str) -> None:
        text = self.PREFIXES[prefix] + self.TAILS[tail]
        detected = _within(5.0, lambda: catalyst_detect.detect_deployment(text))
        if detected is not None:
            assert sum(map(len, detected.notes)) < 4_000
            assert max(map(len, detected.evidence), default=0) < 64


# ---------------------------------------------------------------------------
# The AOS-CX detector (CX 6200 and CX 6300)
# ---------------------------------------------------------------------------

AOSCX = get_codec("aruba_aoscx")

#: HPE's AOS-CX 10.18 VSF Guide for the 6200 and 6300, the `type`
#: command's example running-config, as printed: an `exit` after each
#: member's block.
AOSCX_TYPE_EXAMPLE = (
    "vlan 1\n"
    "vsf member 1\n"
    "    type jl661a\n"
    "exit\n"
    "vsf member 2\n"
    "    type jl662a\n"
    "exit\n"
)

#: The same guide's "One Virtual Device" example: two JL666A, each
#: block with its `link` lines and no `exit`.
AOSCX_ONE_VIRTUAL_DEVICE = (
    "vsf member 1\n"
    "    type jl666a\n"
    "    link 1 1/1/26\n"
    "    link 2 1/1/25\n"
    "vsf member 2\n"
    "    type jl666a\n"
    "    link 1 2/1/25\n"
    "    link 2 2/1/26\n"
    "vlan 1\n"
)

#: Aruba's onboarding template for a standalone JL728A (aruba/
#: central-python-workflows on GitHub): a space after the member
#: number, and no `exit`.
AOSCX_STANDALONE = "vsf member 1 \n    type jl728a\n"


def _aoscx(*blocks: str, ports: tuple[str, ...] = ()) -> str:
    """An AOS-CX config: *blocks* at the top, then an interface stanza
    for each of *ports*."""
    body = "".join(f"interface {port}\n    no shutdown\n" for port in ports)
    return "hostname sw\n" + "".join(blocks) + body


class TestAoscxDetector:
    def test_the_type_commands_example(self) -> None:
        detected = aoscx_detect.detect_deployment(AOSCX_TYPE_EXAMPLE)
        assert detected.fabric == "vsf"
        assert _members(detected) == [(1, "JL661A", {}), (2, "JL662A", {})]
        assert detected.evidence == ["vsf member 1 / type jl661a", "vsf member 2 / type jl662a"]
        assert len(detected.notes) == 1

    def test_the_one_virtual_device_example(self) -> None:
        detected = aoscx_detect.detect_deployment(AOSCX_ONE_VIRTUAL_DEVICE)
        assert _members(detected) == [(1, "JL666A", {}), (2, "JL666A", {})]

    def test_a_switch_that_is_alone_as_arubas_template_prints_it(self) -> None:
        detected = aoscx_detect.detect_deployment(AOSCX_STANDALONE)
        assert _members(detected) == [(1, "JL728A", {})]
        assert detected.evidence == ["vsf member 1 / type jl728a"]

    def test_members_come_back_in_number_order(self) -> None:
        text = "vsf member 3\n    type jl663a\nvsf member 1\n    type jl661a\n"
        assert _members(aoscx_detect.detect_deployment(text)) == [(1, "JL661A", {}), (3, "JL663A", {})]

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "hostname sw\n",
            "vsf secondary-member 2\n",
            "no vsf member 1\n",
            "vsf split-detect mgmt\n",
            # A line of a stanza, not of the top of the config.
            "interface 1/1/1\n    vsf member 1\n    type jl661a\n",
            "\tvsf member 1\n\ttype jl661a\n",
        ],
        ids=["empty", "no hardware line", "a secondary member", "a no form", "another vsf line",
             "indented by spaces", "indented by a tab"],
    )
    def test_text_that_states_no_member(self, text: str) -> None:
        assert aoscx_detect.detect_deployment(text) is None

    @pytest.mark.parametrize(
        "name", sorted(p.name for p in (REPO_ROOT / "tests/fixtures/real/aruba_aoscx").glob("*.cfg")),
    )
    def test_no_committed_capture_states_a_member(self, name: str) -> None:
        """Every committed AOS-CX capture is of a switch that prints no
        `vsf member` block (none is a 6200 or a 6300)."""
        raw = (REPO_ROOT / "tests/fixtures/real/aruba_aoscx" / name).read_text(encoding="utf-8")
        assert aoscx_detect.detect_deployment(raw) is None
        proposal = propose_deployment(AOSCX, raw, REGISTRY)
        assert proposal.deployment is None and proposal.notes

    def test_the_notes_say_what_the_lines_do_not_prove(self) -> None:
        notes = aoscx_detect.detect_deployment(AOSCX_TYPE_EXAMPLE).notes
        assert notes[0].startswith("A `type` line under `vsf member <number>` shows the part number")
        assert "\"The part number of the member being provisioned\"" in notes[0]
        assert "it does not show that the switch is in the stack" in notes[0]

    def test_windows_line_endings(self) -> None:
        detected = aoscx_detect.detect_deployment(AOSCX_TYPE_EXAMPLE.replace("\n", "\r\n"))
        assert _members(detected) == [(1, "JL661A", {}), (2, "JL662A", {})]
        assert detected.evidence == ["vsf member 1 / type jl661a", "vsf member 2 / type jl662a"]

    def test_a_type_at_the_margin_is_no_members(self) -> None:
        """The parser reads a block by its indentation; a `type` line at
        the margin is not under the member before it."""
        detected = aoscx_detect.detect_deployment("vsf member 1\ntype jl661a\n")
        assert detected.members == []
        assert detected.notes[0].startswith("The config has `vsf member` lines, but none could be read")
        assert "The block of member 1 has no `type` line" in detected.notes[1]

    def test_a_type_line_after_the_block_has_ended_is_not_the_members(self) -> None:
        text = "vsf member 1\n    type jl661a\nvlan 1\n    type jl662a\n"
        detected = aoscx_detect.detect_deployment(text)
        assert _members(detected) == [(1, "JL661A", {})] and len(detected.notes) == 1

    def test_a_blank_line_does_not_end_the_block(self) -> None:
        detected = aoscx_detect.detect_deployment("vsf member 2\n\n    type jl661a\n")
        assert _members(detected) == [(2, "JL661A", {})]

    def test_a_banners_line_is_text(self) -> None:
        text = "banner motd !\nvsf member 2\n    type jl662a\n!\n" + AOSCX_STANDALONE
        detected = aoscx_detect.detect_deployment(text)
        assert _members(detected) == [(1, "JL728A", {})]

    def test_a_banner_with_no_end_is_not_read_past(self) -> None:
        with pytest.raises(ParseError):
            aoscx_detect.detect_deployment("banner motd !\nno end\n" + AOSCX_STANDALONE)

    @pytest.mark.parametrize(
        "line",
        ["vsf member", "vsf member x", "vsf member 1x", "vsf member 1234567", "vsf member 1 2"],
    )
    def test_a_member_line_no_switch_prints_is_counted_and_left_out(self, line: str) -> None:
        detected = aoscx_detect.detect_deployment(f"{line}\n    type jl661a\n" + AOSCX_STANDALONE)
        assert _members(detected) == [(1, "JL728A", {})]
        assert any(note.startswith("1 line(s) begin `vsf member`") for note in detected.notes)

    @pytest.mark.parametrize(
        "type_line",
        ['    type "jl661a"', "    type jl661a x", "    type " + "j" * 33, "    type -jl661a"],
    )
    def test_a_type_line_no_switch_prints_is_said(self, type_line: str) -> None:
        detected = aoscx_detect.detect_deployment(f"vsf member 2\n{type_line}\n" + AOSCX_STANDALONE)
        assert _members(detected) == [(1, "JL728A", {})]
        assert any("The block of member 2 has no `type` line" in note for note in detected.notes)

    @pytest.mark.parametrize(
        ("number", "part"), [(999_999, "JL661A"), (1, "J" + "1" * 31)],
    )
    def test_the_bounds_are_read_up_to(self, number: int, part: str) -> None:
        detected = aoscx_detect.detect_deployment(f"vsf member {number}\n    type {part.lower()}\n")
        assert _members(detected) == [(number, part, {})]

    def test_a_member_stated_twice_is_what_its_last_line_says(self) -> None:
        text = AOSCX_TYPE_EXAMPLE + "vsf member 2\n    type jl663a\n"
        detected = aoscx_detect.detect_deployment(text)
        assert _members(detected) == [(1, "JL661A", {}), (2, "JL663A", {})]
        assert detected.notes[-1] == (
            "More than one line states member 2 with different part numbers; the last was used."
        )

    def test_stated_twice_the_same_is_not_a_contradiction(self) -> None:
        detected = aoscx_detect.detect_deployment(AOSCX_STANDALONE + AOSCX_STANDALONE)
        assert _members(detected) == [(1, "JL728A", {})] and len(detected.notes) == 1

    def test_a_member_headed_twice_and_typed_once_has_a_type(self) -> None:
        detected = aoscx_detect.detect_deployment("vsf member 1\n" + AOSCX_STANDALONE)
        assert _members(detected) == [(1, "JL728A", {})] and len(detected.notes) == 1

    def test_a_few_member_numbers_are_named_and_the_rest_counted(self) -> None:
        text = "".join(f"vsf member {n}\nexit\n" for n in range(1, 13)) + AOSCX_STANDALONE
        notes = aoscx_detect.detect_deployment(text).notes
        assert "The block of member 2, 3, 4, 5, 6, 7, 8, 9 and 3 more has no `type` line" in notes[1]


class TestAoscxProposal:
    def test_the_type_commands_example_is_a_6300_stack(self) -> None:
        text = _aoscx(AOSCX_TYPE_EXAMPLE, ports=("mgmt", "1/1/1", "1/1/52", "2/1/24", "2/1/28"))
        proposal = propose_deployment(AOSCX, text, REGISTRY)
        assert proposal.family == "aruba_aoscx/6300" and proposal.mode == "vsf"
        assert proposal.fabric == "vsf"
        assert not any("which is not called that" in note for note in proposal.notes)
        assert proposal.deployment.model_dump() == {
            "mode": "vsf", "members": [
                {"model": "JL661A", "id": 1, "modules": {}},
                {"model": "JL662A", "id": 2, "modules": {}},
            ],
        }
        assert proposal.consistent is True and proposal.used_port_count == 5
        # 52 + 28 ports, and the stack's one management interface.
        assert proposal.inventory.port_count == 81

    def test_a_port_the_member_does_not_have(self) -> None:
        text = _aoscx(AOSCX_TYPE_EXAMPLE, ports=("2/1/29", "3/1/1"))
        proposal = propose_deployment(AOSCX, text, REGISTRY)
        assert proposal.consistent is False
        assert proposal.missing_ports == ["2/1/29", "3/1/1"]

    def test_the_one_virtual_device_example(self) -> None:
        proposal = propose_deployment(
            AOSCX, _aoscx(AOSCX_ONE_VIRTUAL_DEVICE, ports=("2/1/1", "2/1/25")), REGISTRY,
        )
        assert proposal.family == "aruba_aoscx/6300"
        assert [(m.model, m.id) for m in proposal.deployment.members] == [("JL666A", 1), ("JL666A", 2)]
        assert proposal.consistent is True

    def test_a_standalone_jl728a_as_arubas_template_names_its_ports(self) -> None:
        """Aruba's template configures `interface mgmt` and every one of
        1/1/1 to 1/1/52, typed here by hand."""
        ports = ("mgmt", *(f"1/1/{n}" for n in range(1, 53)))
        proposal = propose_deployment(AOSCX, _aoscx(AOSCX_STANDALONE, ports=ports), REGISTRY)
        assert proposal.family == "aruba_aoscx/6200" and proposal.mode == "vsf"
        assert proposal.deployment.model_dump() == {
            "mode": "vsf", "members": [{"model": "JL728A", "id": 1, "modules": {}}],
        }
        assert proposal.consistent is True and proposal.used_port_count == 53
        assert proposal.inventory.port_count == 53

    def test_the_proposal_is_accepted_as_a_source_deployment(self) -> None:
        proposal = propose_deployment(AOSCX, _aoscx(AOSCX_STANDALONE, ports=("1/1/5",)), REGISTRY)
        inventory = compile_deployment(
            Deployment(vendor="aruba_aoscx", **proposal.deployment.model_dump()), REGISTRY,
        )
        assert inventory.family == "aruba_aoscx/6200"

    def test_a_6200_and_a_6300_are_two_families(self) -> None:
        """HPE's VSF guide, Interoperation: stacking is not supported
        across switch families."""
        text = _aoscx("vsf member 1\n    type jl728a\nvsf member 2\n    type jl661a\n")
        proposal = propose_deployment(AOSCX, text, REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("The members belong to different model families")

    @pytest.mark.parametrize(("part", "number"), [("jl661a", 11), ("jl728a", 9)])
    def test_a_member_number_the_stack_does_not_have(self, part: str, number: int) -> None:
        proposal = propose_deployment(AOSCX, _aoscx(f"vsf member {number}\n    type {part}\n"), REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("What the config states does not compile as a deployment of")

    @pytest.mark.parametrize("part", ["s3l75a", "r8s89a", "s0g06a", "r8q72a", "s0m86a", "s4r24a"])
    def test_a_part_no_family_describes(self, part: str) -> None:
        """The 6300L, a 6300 with two kinds of uplink, a TAA twin of a
        6300, of a 6200 and of a 6000, and the 12-port 6200 are not
        modelled."""
        proposal = propose_deployment(AOSCX, _aoscx(f"vsf member 1\n    type {part}\n"), REGISTRY)
        assert proposal.deployment is None
        assert proposal.unknown_parts == [part.upper()]
        assert f"No model family describes {part.upper()}" in proposal.notes[0]

    def test_a_6100_stack(self) -> None:
        """No 6100 config was seen: the blocks are the 6300's, with 6100
        part numbers.  A 6100 has no management port."""
        text = _aoscx(
            "vsf member 1\n    type r9y04a\nvsf member 6\n    type jl677a\n",
            ports=("1/1/52", "6/1/28"),
        )
        proposal = propose_deployment(AOSCX, text, REGISTRY)
        assert proposal.family == "aruba_aoscx/6100" and proposal.mode == "vsf"
        assert [(m.model, m.id) for m in proposal.deployment.members] == [("R9Y04A", 1), ("JL677A", 6)]
        assert proposal.consistent is True and proposal.inventory.port_count == 52 + 28

    def test_a_12_port_6100_and_another_6100_are_two_families(self) -> None:
        """HPE's VSF guide: a 12-port switch forms a stack only with
        other 12-port switches."""
        text = _aoscx("vsf member 1\n    type jl679a\nvsf member 2\n    type jl678a\n")
        proposal = propose_deployment(AOSCX, text, REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("The members belong to different model families")

    def test_a_6000_with_a_vsf_block_is_proposed_alone(self) -> None:
        """A 6000 does not support VSF, by HPE's CLI guide, and whether
        its config prints a `vsf member 1` block is not known; where one
        does, the family's one mode is proposed, as for a LAN Lite
        Catalyst, with no note that the mode is called otherwise."""
        proposal = propose_deployment(
            AOSCX, _aoscx("vsf member 1\n    type s4r23a\n", ports=("1/1/10",)), REGISTRY,
        )
        assert proposal.family == "aruba_aoscx/6000" and proposal.mode == "standalone"
        assert not any("which is not called that" in note for note in proposal.notes)
        assert [(m.model, m.id) for m in proposal.deployment.members] == [("S4R23A", 1)]
        assert proposal.consistent is True and proposal.inventory.port_count == 10

    def test_a_6000_is_never_member_2(self) -> None:
        proposal = propose_deployment(AOSCX, _aoscx("vsf member 2\n    type r8n85b\n"), REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0].startswith("What the config states does not compile as a deployment of")

    def test_nothing_shaped_like_a_mac_address_or_a_serial_is_in_the_proposal(self) -> None:
        dumped = propose_deployment(AOSCX, _aoscx(AOSCX_ONE_VIRTUAL_DEVICE), REGISTRY).model_dump_json()
        assert not re.search(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}", dumped, re.IGNORECASE)


class TestTheAoscxDetectorOnTextMadeToBeSlow:
    """Each tail is built to make a pattern go back over a run it has
    already crossed, or to make a note grow with the text.  The detector
    is called by itself: the parser's cost is not what this pins."""

    PREFIXES = {
        "nothing stated": "",
        "a member": AOSCX_STANDALONE,
        "an open block": "vsf member 2\n",
    }
    TAILS = {
        "the word and spaces": "vsf" + " " * 300_000 + "x",
        "the keyword and spaces": "vsf member" + " " * 300_000,
        "a long number": "vsf member " + "1" * 300_000,
        "a number and spaces": "vsf member 1" + " " * 300_000 + "x",
        "a type and spaces": "    type" + " " * 300_000 + "x",
        "a long type": "    type " + "j" * 300_000,
        "a type of hyphens": "    type j" + "-" * 300_000 + " x",
        "a type then spaces": "    type jl661a" + " " * 300_000 + "x",
        "lines that trail off": ("vsf member 1" + " " * 3000 + "x\n") * 100,
        "type lines no pattern reads": "    type jl661a x\n" * 50_000,
        "more members than any stack": "".join(f"vsf member {n}\n    type jl661a\n" for n in range(50_000)),
        "every member stated twice": "".join(
            f"vsf member {n}\n    type jl661a\n    type jl662a\n" for n in range(25_000)
        ),
        "members with no type": "".join(f"vsf member {n}\n" for n in range(50_000)),
        "blank lines": "\n" * 300_000,
        "lines of spaces": "   \n" * 100_000,
        "tabs then the word": ("\t" * 3000 + "type\n") * 100,
        "the word again and again": "vsf member " * 60_000,
    }

    @pytest.mark.parametrize("prefix", sorted(PREFIXES))
    @pytest.mark.parametrize("tail", sorted(TAILS))
    def test_the_work_fits_the_length_of_the_text(self, prefix: str, tail: str) -> None:
        text = self.PREFIXES[prefix] + self.TAILS[tail]
        detected = _within(5.0, lambda: aoscx_detect.detect_deployment(text))
        if detected is not None:
            assert sum(map(len, detected.notes)) < 4_000
            assert max(map(len, detected.evidence), default=0) < 64


# ---------------------------------------------------------------------------
# Arista EOS
# ---------------------------------------------------------------------------

EOS = get_codec("arista_eos")


def _eos(model: str, *ports: str, release: str = "EOS-4.32.1F") -> str:
    """The head of an EOS `show running-config` as the public configs
    print it -- the command, then the switch -- and an interface stanza
    for each of *ports*.  The host name is made up."""
    body = "".join(f"interface {port}\n   description up\n!\n" for port in ports)
    return (
        "! Command: show running-config\n"
        f"! device: leaf1 ({model}, {release})\n"
        "!\nhostname leaf1\n!\n" + body + "end\n"
    )


def _eos_units(model: str, *units: str, port: str = "") -> str:
    """:func:`_eos` with a routed dot1q sub-interface for each of
    *units* (the parser keeps one that states its encapsulation), and
    a stanza for *port* if one is given."""
    text = _eos(model, *([port] if port else []))
    body = "".join(
        f"interface {unit}\n   encapsulation dot1q vlan {n}\n   ip address 10.0.{n}.1/30\n!\n"
        for n, unit in enumerate(units, start=2)
    )
    return text.replace("end\n", body + "end\n")


_EOS_READ = "! device: sw (DCS-7280CR3-32P4, EOS-4.30.1F)\n"


class TestAristaDetector:
    def test_the_line_as_a_switch_prints_it(self) -> None:
        detected = eos_detect.detect_deployment(_eos("DCS-7050SX3-48YC8"))
        assert detected.fabric == ""
        assert _members(detected) == [(None, "DCS-7050SX3-48YC8", {})]
        assert detected.evidence == ["! device: \u2026 (DCS-7050SX3-48YC8, EOS-4.32.1F)"]
        assert len(detected.notes) == 1

    def test_the_notes_say_what_the_line_does_not_prove(self) -> None:
        (note,) = eos_detect.detect_deployment(_eos("DCS-7060CX-32S")).notes
        assert note.startswith("The `! device:` line is a comment")
        assert "a file can be edited" in note
        assert "no Arista text read describes the line" in note

    def test_a_release_with_more_after_it(self) -> None:
        """As a public 7280SR3K-48YC8 config prints an engineering build."""
        detected = eos_detect.detect_deployment(
            "! device: sw (DCS-7280SR3K-48YC8, EOS-4.27.0F-24865015.eostrunk.1 (engineering build))\n"
        )
        assert _members(detected) == [(None, "DCS-7280SR3K-48YC8", {})]
        assert detected.evidence == ["! device: \u2026 (DCS-7280SR3K-48YC8, EOS-4.27.0F)"]

    def test_an_ordering_variant_is_read_as_printed(self) -> None:
        """A public 7050TX-64 config prints its -F."""
        detected = eos_detect.detect_deployment(_eos("DCS-7050TX-64-F", release="EOS-4.28.3M"))
        assert _members(detected) == [(None, "DCS-7050TX-64-F", {})]

    def test_a_model_comes_back_in_capitals(self) -> None:
        detected = eos_detect.detect_deployment("! device: sw (dcs-7060cx-32s, EOS-4.23.1F)\n")
        assert _members(detected) == [(None, "DCS-7060CX-32S", {})]
        assert detected.evidence == ["! device: \u2026 (dcs-7060cx-32s, EOS-4.23.1F)"]

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "hostname sw\n",
            "! Command: show running-config\n",
            "   ! device: sw (DCS-7060CX-32S, EOS-4.23.1F)\n",
            "!device: sw (DCS-7060CX-32S, EOS-4.23.1F)\n",
            "! devices: sw (DCS-7060CX-32S, EOS-4.23.1F)\n",
            "interface Ethernet1\n   description ! device: sw (DCS-7060CX-32S, EOS-4.23.1F)\n",
        ],
        ids=["empty", "no hardware line", "the command line alone", "indented", "no space",
             "another word", "in a description"],
    )
    def test_text_that_states_no_device(self, text: str) -> None:
        assert eos_detect.detect_deployment(text) is None

    def test_windows_line_endings(self) -> None:
        detected = eos_detect.detect_deployment(_eos("DCS-7060CX-32S").replace("\n", "\r\n"))
        assert _members(detected) == [(None, "DCS-7060CX-32S", {})]
        assert detected.evidence == ["! device: \u2026 (DCS-7060CX-32S, EOS-4.32.1F)"]

    @pytest.mark.parametrize(
        "line",
        [
            "! device:",
            "! device: (DCS-7060CX-32S, EOS-4.23.1F)",
            "! device: sw DCS-7060CX-32S, EOS-4.23.1F",
            "! device: sw (DCS-7060CX-32S EOS-4.23.1F)",
            "! device: sw (DCS-7060CX-32S, 4.23.1F)",
            "! device: sw (-DCS-7060CX-32S, EOS-4.23.1F)",
            "! device: sw (" + "D" * 33 + ", EOS-4.23.1F)",
            "! device: " + "h" * 254 + " (DCS-7060CX-32S, EOS-4.23.1F)",
        ],
        ids=["nothing after", "no host name", "no bracket", "no comma", "no EOS-", "a leading hyphen",
             "a model too long", "a host name too long"],
    )
    def test_a_line_no_switch_prints_is_counted_and_left_out(self, line: str) -> None:
        detected = eos_detect.detect_deployment(f"{line}\n{_EOS_READ}")
        assert _members(detected) == [(None, "DCS-7280CR3-32P4", {})]
        assert detected.notes[1].startswith("1 line(s) begin `! device:` and could not be read")

    def test_lines_none_of_which_can_be_read(self) -> None:
        detected = eos_detect.detect_deployment("! device: sw\n! device: sw (x)\n")
        assert detected.members == [] and detected.evidence == []
        assert detected.notes[0].startswith("The config has `! device:` lines, but none could be read")
        assert detected.notes[1].startswith("2 line(s) begin `! device:`")

    def test_two_models_are_two_switches(self) -> None:
        detected = eos_detect.detect_deployment(_eos("DCS-7060CX-32S") + _eos("DCS-7050SX-64"))
        assert detected.members == [] and detected.evidence == []
        assert detected.notes == [
            "The config's `! device:` lines name 2 models (DCS-7050SX-64, DCS-7060CX-32S): the "
            "text is from more than one switch, and no device is proposed.",
        ]

    def test_one_model_twice_is_one_switch(self) -> None:
        detected = eos_detect.detect_deployment(_eos("DCS-7060CX-32S") + _eos("dcs-7060cx-32s"))
        assert _members(detected) == [(None, "DCS-7060CX-32S", {})]
        assert len(detected.evidence) == 1 and len(detected.notes) == 1

    def test_a_few_models_are_named_and_the_rest_counted(self) -> None:
        text = "".join(f"! device: sw (DCS-{n:04d}, EOS-4.30.1F)\n" for n in range(12))
        (note,) = eos_detect.detect_deployment(text).notes
        assert "name 12 models (DCS-0000, DCS-0001" in note and "DCS-0007 and 4 more)" in note

    def test_a_banners_line_is_text(self) -> None:
        text = "banner motd\n" + _EOS_READ + "EOF\n" + _eos("DCS-7060CX-32S")
        assert _members(eos_detect.detect_deployment(text)) == [(None, "DCS-7060CX-32S", {})]
        assert eos_detect.detect_deployment("banner login\n" + _EOS_READ + "EOF\n") is None

    def test_a_banner_with_no_end_is_not_read_past(self) -> None:
        with pytest.raises(ParseError):
            eos_detect.detect_deployment("banner motd\nno end\n" + _eos("DCS-7060CX-32S"))

    @pytest.mark.parametrize(
        "line",
        [
            "! device: sw (D" + "1" * 31 + ", EOS-4.30.1F)",
            "! device: " + "h" * 253 + " (DCS-7060CX-32S, EOS-4.30.1F)",
            "! device: sw (DCS-7060CX-32S, EOS-4" + "." * 31 + ")",
        ],
        ids=["a model of 32", "a host name of 253", "a release of 32"],
    )
    def test_the_bounds_are_read_up_to(self, line: str) -> None:
        detected = eos_detect.detect_deployment(line + "\n")
        assert len(detected.members) == 1 and len(detected.notes) == 1

    @pytest.mark.parametrize(
        "name",
        sorted(
            p.name for p in (REPO_ROOT / "tests/fixtures/real/arista_eos").glob("*.txt")
            if not p.name.startswith(("lwa_", "dtn_"))
        ),
    )
    def test_a_committed_capture_of_a_switch_no_family_describes(self, name: str) -> None:
        """Every committed EOS capture but the two a claim cites (which
        the test of every claim reads) is of a vEOS or a 7150S-64-CL."""
        raw = (REPO_ROOT / "tests/fixtures/real/arista_eos" / name).read_text(encoding="utf-8")
        (member,) = eos_detect.detect_deployment(raw).members
        assert member.part in ("VEOS", "DCS-7150S-64-CL")
        proposal = propose_deployment(EOS, raw, REGISTRY)
        assert proposal.deployment is None and proposal.unknown_parts == [member.part]
        assert f"No model family describes {member.part}" in proposal.notes[0]


class TestAristaProposal:
    def test_a_7060cx_32s(self) -> None:
        text = _eos(
            "DCS-7060CX-32S", "Management1", "Ethernet1/1", "Ethernet32/1", "Ethernet33",
            "Port-Channel1", "Vlan10", "Loopback0",
        )
        proposal = propose_deployment(EOS, text, REGISTRY)
        assert proposal.family == "arista_eos/7060X" and proposal.mode == "standalone"
        assert proposal.fabric == ""
        assert proposal.deployment.model_dump() == {
            "mode": "standalone",
            "members": [{"model": "DCS-7060CX-32S", "id": None, "modules": {}}],
        }
        assert proposal.consistent is True and proposal.used_port_count == 4
        # 32 + 2 ports, and the management port.
        assert proposal.inventory.port_count == 35

    def test_an_ordering_variant_is_its_part(self) -> None:
        proposal = propose_deployment(EOS, _eos("DCS-7050TX-64-F", "Ethernet49/1"), REGISTRY)
        assert proposal.family == "arista_eos/7050X"
        assert [m.model for m in proposal.deployment.members] == ["DCS-7050TX-64"]
        assert proposal.consistent is True

    def test_a_qsfp_port_left_as_four_10g_interfaces(self) -> None:
        """A 7050X's QSFP+ ports run as four 10G interfaces until lane
        1 is set to 40G; a port broken out is not modelled."""
        lanes = [f"Ethernet49/{lane}" for lane in range(1, 5)]
        proposal = propose_deployment(EOS, _eos("DCS-7050SX-64", "Ethernet1", *lanes), REGISTRY)
        assert proposal.deployment is not None
        assert proposal.consistent is False
        assert proposal.missing_ports == lanes[1:]

    def test_the_proposal_is_accepted_as_a_source_deployment(self) -> None:
        proposal = propose_deployment(EOS, _eos("DCS-7280CR3-32P4", "Ethernet33/1"), REGISTRY)
        inventory = compile_deployment(
            Deployment(vendor="arista_eos", **proposal.deployment.model_dump()), REGISTRY,
        )
        assert inventory.family == "arista_eos/7280R3"
        assert inventory.names()[32:37] == [
            "Ethernet33/1", "Ethernet34/1", "Ethernet35/1", "Ethernet36/1", "Management1",
        ]

    def test_missing_ports_are_the_plans_off_inventory(self) -> None:
        body = _eos("DCS-7050SX-64", "Ethernet1", "Ethernet49/1", "Ethernet49/2", "Ethernet53")
        proposal = propose_deployment(EOS, body, REGISTRY)
        declared = compile_deployment(
            Deployment(vendor="arista_eos", **proposal.deployment.model_dump()), REGISTRY,
        )
        job = run_plan_with_models(EOS, EOS, body, declared, declared)
        off_inventory = job.port_mapping_plan.off_inventory
        assert sorted(proposal.missing_ports) == sorted(off_inventory) == ["Ethernet49/2", "Ethernet53"]

    def test_a_sub_interface_is_a_unit_of_its_port(self) -> None:
        """``Ethernet1.2`` rides on ``Ethernet1``: the switch has it
        where it has the port, and it is no port of its own.  One whose
        port the switch lacks is missing by the name the config uses,
        as the plan's ``off_inventory`` lists it."""
        body = _eos_units("DCS-7050SX-64", "Ethernet1.2", "Ethernet60.4", port="Ethernet1")
        proposal = propose_deployment(EOS, body, REGISTRY)
        assert proposal.used_port_count == 2
        assert proposal.missing_ports == ["Ethernet60.4"]
        declared = compile_deployment(
            Deployment(vendor="arista_eos", **proposal.deployment.model_dump()), REGISTRY,
        )
        job = run_plan_with_models(EOS, EOS, body, declared, declared)
        assert job.port_mapping_plan.off_inventory == proposal.missing_ports

    def test_sub_interfaces_of_its_own_ports_leave_a_proposal_consistent(self) -> None:
        """Even where the port has no stanza of its own: the switch
        has it.  (A plan with devices declared lists such a unit as
        off-inventory, since the port is in no pairing for it to
        follow; EOS prints a stanza for every port, so a config as the
        switch prints it does not meet that.)"""
        body = _eos_units("DCS-7050SX-64", "Ethernet1.2", "Ethernet49/1.3")
        proposal = propose_deployment(EOS, body, REGISTRY)
        assert proposal.consistent is True and proposal.used_port_count == 2

    @pytest.mark.parametrize("model", ["vEOS", "cEOSLab", "DCS-7504", "DCS-7050QX-32S", "CCS-720XP-48Y6"])
    def test_a_model_no_family_describes(self, model: str) -> None:
        """A virtual EOS, a modular chassis, a 7050QX-32S (not
        modelled) and a campus switch."""
        proposal = propose_deployment(EOS, _eos(model, "Ethernet1"), REGISTRY)
        assert proposal.deployment is None
        assert proposal.unknown_parts == [model.upper()]
        assert f"No model family describes {model.upper()}" in proposal.notes[0]

    def test_text_from_two_switches_proposes_nothing(self) -> None:
        proposal = propose_deployment(EOS, _eos("DCS-7060CX-32S") + _eos("DCS-7050SX-64"), REGISTRY)
        assert proposal.deployment is None and not proposal.stated
        assert proposal.notes[0].startswith("The config's `! device:` lines name 2 models")

    def test_the_host_name_is_not_in_the_proposal(self) -> None:
        text = _eos("DCS-7060CX-32S", "Ethernet1/1").replace("leaf1", "rack9-spine")
        dumped = propose_deployment(EOS, text, REGISTRY).model_dump_json()
        assert "rack9" not in dumped


class TestTheAristaDetectorOnTextMadeToBeSlow:
    """Each tail is built to make the pattern go back over a run it has
    already crossed, or to make a note grow with the text.  The detector
    is called by itself: the parser's cost is not what this pins."""

    PREFIXES = {
        "nothing stated": "",
        "a switch": _EOS_READ,
    }
    TAILS = {
        "the opener and spaces": "! device:" + " " * 300_000 + "x",
        "a long host name": "! device: " + "h" * 300_000,
        "a host name and spaces": "! device: sw" + " " * 300_000 + "x",
        "a host name and tabs": "! device: sw" + "\t" * 300_000 + "(",
        "an open bracket and a long model": "! device: sw (" + "D" * 300_000,
        "a model of hyphens": "! device: sw (D" + "-" * 300_000 + ",",
        "a model and spaces": "! device: sw (DCS-7060CX-32S," + " " * 300_000 + "x",
        "a long release": "! device: sw (DCS-7060CX-32S, EOS-" + "4" * 300_000,
        "lines that trail off": ("! device: sw" + " " * 3000 + "x\n") * 100,
        "lines no pattern reads": "! device: sw (x)\n" * 50_000,
        "many models": "".join(f"! device: sw (DCS-{n}, EOS-4.30.1F)\n" for n in range(50_000)),
        "one model many times": _EOS_READ * 50_000,
        "blank lines": "\n" * 300_000,
        "lines of spaces": "   \n" * 100_000,
        "the opener again and again": "! device: " * 60_000,
    }

    @pytest.mark.parametrize("prefix", sorted(PREFIXES))
    @pytest.mark.parametrize("tail", sorted(TAILS))
    def test_the_work_fits_the_length_of_the_text(self, prefix: str, tail: str) -> None:
        text = self.PREFIXES[prefix] + self.TAILS[tail]
        detected = _within(5.0, lambda: eos_detect.detect_deployment(text))
        if detected is not None:
            assert sum(map(len, detected.notes)) < 4_000
            assert max(map(len, detected.evidence), default=0) < 100


# ---------------------------------------------------------------------------
# The RouterOS detector
# ---------------------------------------------------------------------------


def _ros(model: str, *lines: str) -> str:
    """The head of a RouterOS export as the public exports print it,
    the model on its line, then *lines*.  The software id and serial
    number are made up."""
    return (
        "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n"
        "# software id = FAKE-0000\n#\n"
        f"# model = {model}\n"
        "# serial number = FAKESERIAL00\n"
        + "".join(f"{line}\n" for line in lines)
    )


_ROS_READ = "# model = CRS310-8G+2S+\n"


class TestRouterOSDetector:
    def test_the_line_as_an_export_prints_it(self) -> None:
        detected = routeros_detect.detect_deployment(_ros("CRS310-8G+2S+", "/ip address"))
        assert detected.fabric == ""
        assert _members(detected) == [(None, "CRS310-8G+2S+", {})]
        assert detected.evidence == ["# model = CRS310-8G+2S+"]
        assert len(detected.notes) == 1

    def test_the_notes_say_what_the_line_does_not_prove(self) -> None:
        (note,) = routeros_detect.detect_deployment(_ros("CRS310-8G+2S+")).notes
        assert note.startswith("The `# model =` line is a comment")
        assert "a file can be edited" in note
        assert "no MikroTik text read describes the line" in note

    def test_the_lines_beside_it_are_not_handed_back(self) -> None:
        """The serial number and the software id identify one device
        and say nothing about what it is."""
        text = _ros("CRS310-8G+2S+", "/ip address", "add address=192.0.2.1/24 interface=ether1")
        dumped = routeros_detect.detect_deployment(text).model_dump_json()
        assert "FAKE" not in dumped and "serial" not in dumped and "software" not in dumped
        proposal = propose_deployment(ROUTEROS, text, REGISTRY)
        assert "FAKE" not in proposal.model_dump_json()

    def test_a_model_comes_back_in_capitals(self) -> None:
        """As a public RB952Ui-5ac2nD export prints its model."""
        detected = routeros_detect.detect_deployment(_ros("RB952Ui-5ac2nD"))
        assert _members(detected) == [(None, "RB952UI-5AC2ND", {})]
        assert detected.evidence == ["# model = RB952Ui-5ac2nD"]

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "/ip address\nadd address=192.0.2.1/24 interface=ether1\n",
            "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n# software id = FAKE-0000\n",
            "# Based on Model: CRS310-8G+2S+\n",
            "# models = CRS310-8G+2S+\n",
            "# modelled on a CRS310-8G+2S+\n",
            "/system identity\nset name=\"# model = CRS310-8G+2S+\"\n",
        ],
        ids=["empty", "no head", "a head with no model", "a script's comment", "another word",
             "a longer word", "in a value"],
    )
    def test_text_that_states_no_model(self, text: str) -> None:
        assert routeros_detect.detect_deployment(text) is None

    @pytest.mark.parametrize(
        "line",
        [
            "   # model = CRS310-8G+2S+", "#model=CRS310-8G+2S+", "# model = CRS310-8G+2S+   ",
            "\t#\tmodel\t=\tCRS310-8G+2S+",
        ],
        ids=["indented", "no spaces", "white space after", "tabs"],
    )
    def test_a_comment_as_the_parser_reads_one(self, line: str) -> None:
        """The parser takes any line whose first mark is ``#`` for a
        comment."""
        detected = routeros_detect.detect_deployment(line + "\n")
        assert _members(detected) == [(None, "CRS310-8G+2S+", {})]
        assert detected.evidence == ["# model = CRS310-8G+2S+"]

    def test_windows_line_endings(self) -> None:
        detected = routeros_detect.detect_deployment(_ros("CRS310-8G+2S+").replace("\n", "\r\n"))
        assert _members(detected) == [(None, "CRS310-8G+2S+", {})]
        assert detected.evidence == ["# model = CRS310-8G+2S+"]

    def test_a_continued_line_is_read_as_the_parser_joins_it(self) -> None:
        """An export breaks a long line at any column with a backslash
        and goes on in the next, indented; the parser joins the two."""
        detected = routeros_detect.detect_deployment("# model = CRS310-\\\n    8G+2S+\n")
        assert _members(detected) == [(None, "CRS310-8G+2S+", {})]
        joined = routeros_detect.detect_deployment(_ROS_READ.replace("\n", "\\\n") + "/ip address\n")
        assert joined.members == []
        assert joined.notes[1].startswith("1 comment line(s) begin `# model` and could not be read")

    @pytest.mark.parametrize(
        "line",
        [
            "# model",
            "# model =",
            "# model =   ",
            "# model: CRS310-8G+2S+",
            "# model = -CRS310-8G+2S+",
            "# model = CRS310=8G+2S+",
            "# model = CRS310-8G+2S+ (rev 2)",
            "# model = " + "C" * 65,
        ],
        ids=["the word alone", "nothing after", "white space after", "a colon", "a leading hyphen",
             "an equals sign", "brackets", "a model too long"],
    )
    def test_a_line_no_export_prints_is_counted_and_left_out(self, line: str) -> None:
        detected = routeros_detect.detect_deployment(f"{line}\n{_ROS_READ}")
        assert _members(detected) == [(None, "CRS310-8G+2S+", {})]
        assert detected.notes[1].startswith(
            "1 comment line(s) begin `# model` and could not be read as `# model =` and a model"
        )

    def test_the_bound_is_read_up_to(self) -> None:
        detected = routeros_detect.detect_deployment("# model = " + "C" * 64 + "\n")
        assert _members(detected) == [(None, "C" * 64, {})] and len(detected.notes) == 1

    def test_lines_none_of_which_can_be_read(self) -> None:
        detected = routeros_detect.detect_deployment("# model\n# model: x\n")
        assert detected.members == [] and detected.evidence == []
        assert detected.notes[0].startswith("The config has comment lines that begin `# model`, but none")
        assert detected.notes[1].startswith("2 comment line(s) begin `# model`")

    def test_two_models_are_two_devices(self) -> None:
        detected = routeros_detect.detect_deployment(_ros("CRS310-8G+2S+") + _ros("RB952Ui-5ac2nD"))
        assert detected.members == [] and detected.evidence == []
        assert detected.notes == [
            "The config's `# model =` lines name 2 models (CRS310-8G+2S+, RB952UI-5AC2ND): the "
            "text is from more than one device, and no device is proposed.",
        ]

    def test_one_model_twice_may_be_two_devices(self) -> None:
        detected = routeros_detect.detect_deployment(_ros("CRS310-8G+2S+") + _ros("crs310-8g+2s+"))
        assert _members(detected) == [(None, "CRS310-8G+2S+", {})]
        assert detected.evidence == ["# model = CRS310-8G+2S+"]
        assert detected.notes[1] == (
            "The config has 2 `# model =` lines.  Every export read prints it once, so the text "
            "may be from more than one device of that model."
        )

    def test_a_few_models_are_named_and_the_rest_counted(self) -> None:
        text = "".join(f"# model = M{n:04d}\n" for n in range(12))
        (note,) = routeros_detect.detect_deployment(text).notes
        assert "name 12 models (M0000, M0001" in note and "M0007 and 4 more)" in note

    @pytest.mark.parametrize(
        ("name", "part"),
        [
            ("ntc_ip_address_export.rsc", "RB750UPR2"),
            ("routeros_diff_verbose_export.rsc", "RB952UI-5AC2ND"),
            ("taqavi_initial_provisioning.rsc", None),
            ("user_contrib_crs310_ros7.rsc", "CRS310-8G+2S+"),
        ],
    )
    def test_each_committed_export(self, name: str, part: str | None) -> None:
        """Two RouterBOARD routers no family describes, a provisioning
        script that is not an export (its comment names a model, but
        not on a line an export prints), and the CRS310 that a capture
        claim cites (which the test of every claim reads)."""
        raw = (REPO_ROOT / "tests/fixtures/real/mikrotik" / name).read_text(encoding="utf-8")
        detected = routeros_detect.detect_deployment(raw)
        if part is None:
            assert detected is None
            return
        assert _members(detected) == [(None, part, {})] and len(detected.notes) == 1
        if part != "CRS310-8G+2S+":
            proposal = propose_deployment(ROUTEROS, raw, REGISTRY)
            assert proposal.deployment is None and proposal.unknown_parts == [part]
            assert f"No model family describes {part}" in proposal.notes[0]

    def test_those_are_the_committed_exports(self) -> None:
        """A capture committed later is read above, or fails here."""
        assert sorted(p.name for p in (REPO_ROOT / "tests/fixtures/real/mikrotik").glob("*.rsc")) == [
            "ntc_ip_address_export.rsc", "routeros_diff_verbose_export.rsc",
            "taqavi_initial_provisioning.rsc", "user_contrib_crs310_ros7.rsc",
        ]


class TestRouterOSProposal:
    def test_the_capture(self) -> None:
        """A CRS310 whose ports the operator named: every one is found
        by its factory name, as a translation finds it."""
        proposal = propose_deployment(ROUTEROS, _ROS_PAIRED["the capture"], REGISTRY)
        assert proposal.family == "mikrotik_routeros/CRS3xx" and proposal.mode == "standalone"
        assert proposal.fabric == ""
        assert proposal.deployment.model_dump() == {
            "mode": "standalone",
            "members": [{"model": "CRS310-8G+2S+", "id": None, "modules": {}}],
        }
        assert proposal.consistent is True and proposal.missing_ports == []
        assert proposal.used_port_count == 10 == proposal.inventory.port_count
        assert proposal.evidence == ["# model = CRS310-8G+2S+"]

    def test_a_router_of_another_family(self) -> None:
        proposal = propose_deployment(
            ROUTEROS, _ros("CCR2004-1G-12S+2XS", "/ip address", "add address=192.0.2.1/24 interface=sfp28-1"),
            REGISTRY,
        )
        assert proposal.family == "mikrotik_routeros/CCR2000"
        assert proposal.consistent is True

    def test_the_proposal_is_accepted_as_a_source_deployment(self) -> None:
        proposal = propose_deployment(ROUTEROS, _ROS_PAIRED["a port renamed"], REGISTRY)
        inventory = compile_deployment(
            Deployment(vendor="mikrotik_routeros", **proposal.deployment.model_dump()), REGISTRY,
        )
        assert inventory.family == "mikrotik_routeros/CRS3xx"
        assert inventory.names() == [*(f"ether{n}" for n in range(1, 9)), "sfp-sfpplus1", "sfp-sfpplus2"]

    @pytest.mark.parametrize("model", ["RB750UPr2", "L009UiGS-2HaxD", "CRS312-4C+8XG", "CHR"])
    def test_a_model_no_family_describes(self, model: str) -> None:
        """Two routers, a CRS3xx whose combo ports are not modelled,
        and a word no export read prints."""
        proposal = propose_deployment(ROUTEROS, _ros(model, "/ip address"), REGISTRY)
        assert proposal.deployment is None
        assert proposal.unknown_parts == [model.upper()]
        assert f"No model family describes {model.upper()}" in proposal.notes[0]

    def test_text_from_two_devices_proposes_nothing(self) -> None:
        proposal = propose_deployment(ROUTEROS, _ros("CRS310-8G+2S+") + _ros("CRS305-1G-4S+"), REGISTRY)
        assert proposal.deployment is None and not proposal.stated
        assert proposal.notes[0].startswith("The config's `# model =` lines name 2 models")


class TestTheRouterOSDetectorOnTextMadeToBeSlow:
    """Each tail is built to make the pattern go back over a run it has
    already crossed, or to make a note grow with the text.  The detector
    is called by itself: the parser's cost is not what this pins."""

    PREFIXES = {
        "nothing stated": "",
        "a device": _ROS_READ,
    }
    TAILS = {
        "the opener and spaces": "# model" + " " * 300_000 + "x",
        "a comment mark and spaces": "#" + " " * 300_000 + "x",
        "spaces and a comment mark": " " * 300_000 + "#",
        "a long model": "# model = " + "C" * 300_000,
        "a model and spaces": "# model = CRS310" + " " * 300_000 + "=",
        "a model of spaces": "# model = C" + " " * 300_000 + "x",
        "lines that trail off": ("# model = C" + " " * 3000 + "=\n") * 100,
        "lines no pattern reads": "# model: x\n" * 50_000,
        "many models": "".join(f"# model = M{n}\n" for n in range(50_000)),
        "one model many times": _ROS_READ * 50_000,
        "continued lines": "# model = C\\\n" * 100_000,
        "blank lines": "\n" * 300_000,
        "lines of spaces": "   \n" * 100_000,
        "the opener again and again": "# model " * 60_000,
    }

    @pytest.mark.parametrize("prefix", sorted(PREFIXES))
    @pytest.mark.parametrize("tail", sorted(TAILS))
    def test_the_work_fits_the_length_of_the_text(self, prefix: str, tail: str) -> None:
        text = self.PREFIXES[prefix] + self.TAILS[tail]
        detected = _within(5.0, lambda: routeros_detect.detect_deployment(text))
        if detected is not None:
            assert sum(map(len, detected.notes)) < 4_000
            assert max(map(len, detected.evidence), default=0) < 100


# ---------------------------------------------------------------------------
# The FortiGate detector
# ---------------------------------------------------------------------------

FORTIGATE = get_codec("fortigate_cli")
_FG_CAPTURES = REPO_ROOT / "tests/fixtures/real/fortigate"


def _fgt(token: str, *lines: str, user: str = "FAKEADMIN") -> str:
    """A FortiGate configuration's header as the committed ones print
    it, the model's token in it, then *lines*.  The administrator's
    name is made up."""
    return (
        f"#config-version={token}-7.6.6-FW-build3652-260127:opmode=0:vdom=0:user={user}\n"
        "#conf_file_ver=1\n#buildno=3652\n#global_vdom=1\n"
        + "".join(f"{line}\n" for line in lines)
    )


_FGT_READ = "#config-version=FGT70G-7.6.6-FW-build3652-260127:opmode=0:vdom=0:user=FAKEADMIN\n"


class TestFortiGateDetector:
    def test_the_line_as_a_fortigate_prints_it(self) -> None:
        detected = fortigate_detect.detect_deployment(_fgt("FGT70G", "config system global", "end"))
        assert detected.fabric == ""
        assert _members(detected) == [(None, "FGT70G", {})]
        assert detected.evidence == ["#config-version=FGT70G-7.6.6"]
        assert len(detected.notes) == 1

    def test_the_notes_say_what_the_line_does_not_prove(self) -> None:
        (note,) = fortigate_detect.detect_deployment(_fgt("FGT70G")).notes
        assert note.startswith("The `#config-version` line is a comment")
        assert "a file can be edited" in note
        assert "Fortinet documents no token for the models" in note

    def test_what_follows_the_version_is_not_handed_back(self) -> None:
        """``user=`` is the name of the administrator who saved the
        file, and says nothing about the device."""
        text = _fgt("FGT70G", "config system global", "end", user="FAKEADMIN")
        dumped = fortigate_detect.detect_deployment(text).model_dump_json()
        assert "FAKEADMIN" not in dumped and "user" not in dumped and "build" not in dumped
        assert "FAKEADMIN" not in propose_deployment(FORTIGATE, text, REGISTRY).model_dump_json()

    def test_a_token_comes_back_in_capitals(self) -> None:
        detected = fortigate_detect.detect_deployment(_fgt("fg100e"))
        assert _members(detected) == [(None, "FG100E", {})]
        assert detected.evidence == ["#config-version=fg100e-7.6.6"]

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "config system global\n    set hostname \"fw\"\nend\n",
            "#conf_file_ver=1\n#buildno=3652\n",
            "# config-version=FGT70G-7.6.6-FW-build3652-260127\n",
            "   #config-version=FGT70G-7.6.6-FW-build3652-260127\n",
            "#config-versions=FGT70G-7.6.6-FW-build3652-260127\n",
            "config system replacemsg mail \"m\"\n    set buffer \"a\n"
            "#config-version=FGT70G-7.6.6-FW-build3652-260127\nb\"\nend\n",
        ],
        ids=["empty", "no header", "the lines after it", "a space after the mark", "indented",
             "a longer word", "in a quoted value"],
    )
    def test_text_that_states_no_model(self, text: str) -> None:
        assert fortigate_detect.detect_deployment(text) is None

    def test_windows_line_endings(self) -> None:
        detected = fortigate_detect.detect_deployment(_fgt("FGT70G").replace("\n", "\r\n"))
        assert _members(detected) == [(None, "FGT70G", {})]
        assert detected.evidence == ["#config-version=FGT70G-7.6.6"]

    @pytest.mark.parametrize(
        "line",
        [
            "#config-version",
            "#config-version=",
            "#config-version=FGT70G",
            "#config-version=FGT70G-7.6-FW-build3652",
            "#config-version=FG-70G-7.6.6-FW-build3652",
            "#config-version=FGT70G-7.6.6-build3652",
            "#config-version=" + "F" * 33 + "-7.6.6-FW-build3652",
            "#config-version=netcanon-translator",
        ],
        ids=["the word alone", "nothing after", "no version", "two numbers", "a hyphen in the token",
             "no FW", "a token too long", "the line this product writes"],
    )
    def test_a_line_no_fortigate_prints_is_counted_and_left_out(self, line: str) -> None:
        """The last is the line a FortiGate output of this product
        opens with: it names no model, and none is read from it."""
        detected = fortigate_detect.detect_deployment(f"{line}\n{_FGT_READ}")
        assert _members(detected) == [(None, "FGT70G", {})]
        assert detected.notes[1] == (
            "1 line(s) begin `#config-version` and could not be read as the header a "
            "FortiGate prints; each was left out."
        )

    def test_the_bound_is_read_up_to(self) -> None:
        detected = fortigate_detect.detect_deployment(
            "#config-version=" + "F" * 32 + "-7.6.6-FW-build3652\n",
        )
        assert _members(detected) == [(None, "F" * 32, {})] and len(detected.notes) == 1

    def test_lines_none_of_which_can_be_read(self) -> None:
        detected = fortigate_detect.detect_deployment(
            "#config-version=netcanon-translator\n#config-version\n",
        )
        assert detected.members == [] and detected.evidence == []
        assert detected.notes[0].startswith(
            "The config has lines that begin `#config-version`, but none could be read"
        )
        assert detected.notes[1].startswith("2 line(s) begin `#config-version`")
        proposal = propose_deployment(FORTIGATE, "#config-version=netcanon-translator\n", REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes[0] == detected.notes[0]

    def test_two_models_are_two_devices(self) -> None:
        detected = fortigate_detect.detect_deployment(_fgt("FGT70G") + _fgt("FG100E"))
        assert detected.members == [] and detected.evidence == []
        assert detected.notes == [
            "The config's `#config-version` lines name 2 models (FG100E, FGT70G): the text is "
            "from more than one device, and no device is proposed.",
        ]

    def test_one_model_twice_may_be_two_devices(self) -> None:
        detected = fortigate_detect.detect_deployment(_fgt("FGT70G") + _fgt("fgt70g"))
        assert _members(detected) == [(None, "FGT70G", {})]
        assert detected.evidence == ["#config-version=FGT70G-7.6.6"]
        assert detected.notes[1] == (
            "The config has 2 `#config-version` lines.  A FortiGate prints one, so the text "
            "may be from more than one device of that model."
        )

    def test_a_few_models_are_named_and_the_rest_counted(self) -> None:
        text = "".join(f"#config-version=M{n:04d}-7.6.6-FW-build1\n" for n in range(12))
        (note,) = fortigate_detect.detect_deployment(text).notes
        assert "name 12 models (M0000, M0001" in note and "M0007 and 4 more)" in note

    def test_a_quoted_value_that_never_ends(self) -> None:
        """No line after the open quote can be told from the value's
        text, so nothing is read, and a proposal says so."""
        text = _fgt("FGT70G", "config system global", '    set alias "never ends')
        with pytest.raises(ParseError):
            fortigate_detect.detect_deployment(text)
        proposal = propose_deployment(FORTIGATE, text, REGISTRY)
        assert proposal.deployment is None
        assert proposal.notes == [
            "The lines that state the hardware could not be read; declare the device yourself.",
        ]

    @pytest.mark.parametrize(
        ("name", "part"),
        [
            ("kevinguenay_fgt_70g_branch.conf", "FGT70G"),
            ("kevinguenay_fgt_vm_hub.conf", "FGVM64"),
            ("user_contrib_fg100e_fos7213.conf", "FG100E"),
        ],
    )
    def test_each_committed_configuration(self, name: str, part: str) -> None:
        """A 70G, a 100E, and a FortiGate VM, which no family describes."""
        raw = (_FG_CAPTURES / name).read_text(encoding="utf-8")
        detected = fortigate_detect.detect_deployment(raw)
        assert _members(detected) == [(None, part, {})] and len(detected.notes) == 1
        if part == "FGVM64":
            proposal = propose_deployment(FORTIGATE, raw, REGISTRY)
            assert proposal.deployment is None and proposal.unknown_parts == [part]
            assert f"No model family describes {part}" in proposal.notes[0]

    def test_those_are_the_committed_configurations(self) -> None:
        """A configuration committed later is read above, or fails here."""
        assert sorted(p.name for p in _FG_CAPTURES.glob("*.conf")) == [
            "kevinguenay_fgt_70g_branch.conf", "kevinguenay_fgt_vm_hub.conf",
            "user_contrib_fg100e_fos7213.conf",
        ]


class TestFortiGateProposal:
    #: What each committed configuration of a modelled FortiGate uses
    #: that its panel does not have.  Each is an interface the parser
    #: reads as an Ethernet port: ``modem`` is written ``set type
    #: physical`` and is the USB modem's, ``default-mesh`` is a
    #: ``vap-switch`` and ``fortihome-ssl`` an ``ssl`` interface, two
    #: types the parser reads by the name's shape.  The proposal is
    #: right to say they are not ports of the panel; its note offers
    #: "a name that is not a port of the hardware" among the causes.
    #: When the parser reads them as what they are, this table empties.
    NOT_ON_THE_PANEL = {
        "kevinguenay_fgt_70g_branch.conf": ("FG-70G", ["modem", "default-mesh"]),
        "user_contrib_fg100e_fos7213.conf": ("FG-100E", ["modem", "fortihome-ssl"]),
    }

    @pytest.mark.parametrize("name", sorted(NOT_ON_THE_PANEL))
    def test_each_committed_configuration(self, name: str) -> None:
        model, missing = self.NOT_ON_THE_PANEL[name]
        raw = (_FG_CAPTURES / name).read_text(encoding="utf-8")
        proposal = propose_deployment(FORTIGATE, raw, REGISTRY)
        assert proposal.family == "fortigate/FortiGate" and proposal.mode == "standalone"
        assert proposal.fabric == ""
        assert proposal.deployment.model_dump() == {
            "mode": "standalone", "members": [{"model": model, "id": None, "modules": {}}],
        }
        assert proposal.consistent is False and proposal.missing_ports == missing
        assert any(
            "a name that is not a port of the hardware" in note for note in proposal.notes
        )

    @pytest.mark.parametrize("name", sorted(NOT_ON_THE_PANEL))
    def test_the_check_is_the_one_a_translation_makes(self, name: str) -> None:
        raw = (_FG_CAPTURES / name).read_text(encoding="utf-8")
        proposal = propose_deployment(FORTIGATE, raw, REGISTRY)
        declared = compile_deployment(
            Deployment(vendor="fortigate", **proposal.deployment.model_dump()), REGISTRY,
        )
        plan = run_plan_with_models(FORTIGATE, FORTIGATE, raw, declared, declared).port_mapping_plan
        assert proposal.missing_port_count == len(plan.off_inventory)
        assert sorted(proposal.missing_ports) == sorted(plan.off_inventory)

    def test_a_token_no_configuration_shows_is_not_guessed(self) -> None:
        """No 40F or 60F configuration is committed, so no family lists
        a token for either, and a header that names one proposes
        nothing rather than a guess."""
        proposal = propose_deployment(FORTIGATE, _fgt("FGT40F"), REGISTRY)
        assert proposal.deployment is None and proposal.unknown_parts == ["FGT40F"]

    def test_a_header_and_the_ports_of_a_panel(self) -> None:
        """A 70G's header and a config that uses only its panel's
        ports: the proposal is checked, and consistent."""
        text = _fgt(
            "FGT70G",
            "config system interface",
            '    edit "wan1"', "        set ip 192.0.2.1 255.255.255.0", "    next",
            '    edit "port6"', "        set ip 198.51.100.1 255.255.255.0", "    next",
            "end",
        )
        proposal = propose_deployment(FORTIGATE, text, REGISTRY)
        assert proposal.deployment.members[0].model == "FG-70G"
        assert proposal.consistent is True and proposal.missing_ports == []


# ---------------------------------------------------------------------------
# The vendors whose configurations state no model
# ---------------------------------------------------------------------------

#: Where each such vendor's committed inputs are, typed by hand.
_NO_MODEL_INPUTS = {
    "cisco_iosxr": "cisco_iosxr", "cisco_nxos": "cisco_nxos",
    "dell_os10": "dell_os10", "juniper_junos": "junos",
}

#: A vendor with no detector that is not in ``NO_MODEL_STATED``, and
#: why.  A new public codec's vendor is in one of the three places.
_NO_DETECTOR_BECAUSE = {
    "opnsense": "no model family: OPNsense runs on hardware of any make",
    "vyos": "no model family: VyOS runs on hardware of any make",
}


def _models_named(vendor: str, text: str) -> list[tuple[int, str]]:
    """Each line of *text* that names a model or a part number of a
    family of *vendor*, as a whole word, with the word."""
    words = set()
    for key in REGISTRY.model_keys(vendor):
        _family, model = REGISTRY.resolve(vendor, key)
        words.add(key)
        words.update(model.skus)
    assert words, vendor
    pattern = re.compile(
        r"(?<![A-Za-z0-9])(?:"
        + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        + r")(?![A-Za-z0-9])",
        re.IGNORECASE,
    )
    return [
        (number, found.group(0))
        for number, line in enumerate(text.splitlines(), 1)
        if (found := pattern.search(line))
    ]


class TestVendorsWhoseConfigsStateNoModel:
    def test_each_public_codec_is_read_stated_or_named(self) -> None:
        from netcanon.migration.codecs.registry import list_public_codecs

        detected = set(detection_vendors())
        assert not detected & NO_MODEL_STATED
        assert not detected & set(_NO_DETECTOR_BECAUSE)
        assert not NO_MODEL_STATED & set(_NO_DETECTOR_BECAUSE)
        assert set(_NO_MODEL_INPUTS) == NO_MODEL_STATED
        vendors = {get_codec(name).capabilities.vendor_id for name in list_public_codecs()}
        unplaced = vendors - detected - NO_MODEL_STATED - set(_NO_DETECTOR_BECAUSE)
        assert not unplaced, (
            f"{sorted(unplaced)}: give the vendor a detector, measure that its "
            f"configurations state no model (NO_MODEL_STATED), or name it here"
        )
        assert set(_NO_DETECTOR_BECAUSE) <= vendors

    def test_each_has_a_family_to_declare(self) -> None:
        """The note sends the operator to declare the device: there is
        one to declare."""
        for vendor in NO_MODEL_STATED:
            assert REGISTRY.model_keys(vendor), vendor

    @pytest.mark.parametrize("vendor", sorted(_NO_MODEL_INPUTS))
    def test_no_committed_input_names_a_model(self, vendor: str) -> None:
        """The measurement the set rests on, made again: no line of a
        committed input names a model or a part number of the vendor's
        families.  A line that does is a form of the configuration that
        states the hardware, and its vendor wants a detector."""
        inputs = sorted(
            path for path in (REPO_ROOT / "tests/fixtures/real" / _NO_MODEL_INPUTS[vendor]).iterdir()
            if path.is_file() and path.suffix not in {".md", ".json", ".py"}
        )
        assert len(inputs) >= 5, vendor
        codec = get_codec(next(
            name for name in ("juniper_junos", "cisco_nxos", "dell_os10", "cisco_iosxr")
            if get_codec(name).capabilities.vendor_id == vendor
        ))
        for path in inputs:
            text = path.read_text(encoding="utf-8")
            assert _models_named(vendor, text) == [], path.name
            proposal = propose_deployment(codec, text, REGISTRY)
            assert not proposal.stated and proposal.deployment is None, path.name
            assert proposal.notes[0].startswith(f"A {vendor} configuration does not state"), path.name

    def test_the_check_can_fail(self) -> None:
        """A line that names a model is found, in any case, and a word
        that only holds one is not."""
        assert _models_named("juniper_junos", "set system host-name sw1\n# ex4300-48t\n") == [
            (2, "ex4300-48t"),
        ]
        assert _models_named("juniper_junos", "set system host-name XEX4300-48T9\n") == []
