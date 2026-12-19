"""Shipped device-model families — the guards that keep them describing hardware.

``test_device_models.py`` pins how the compiler behaves on a made-up
family.  This module is about the REAL data under
``netcanon/definitions/library/model_families/``: every name it
produces is written verbatim into a generated config, so a wrong value
here is a config naming a port the device does not have.

The guards, each answering a way the older target-profile registry went
wrong before the 2026-10 audit:

* **Strict load.**  The runtime loader skips a family file that fails
  validation so one bad file cannot stop the application; here every
  shipped file must load, and the runtime registry must hold all of them.
* **Capture conformance.**  A ``capture`` grade exists only as a
  ``captures:`` claim in a family file.  Each claim is re-proven here:
  the fixture must identify itself as that model, and the hardware ports
  it names must EQUAL the inventory compiled from the claimed deployment
  — a capture that names only some ports cannot be claimed.  The claims
  are pinned whole (fixture, marker, mode, each member's model, id and
  modules), so one can neither appear, vanish nor change unreviewed; and
  the engine's own list of claims that grant the grade
  (``PROVEN_CAPTURE_CLAIMS``) must be exactly the ones re-proven here.
* **Exact inventories, written by hand.**  A capture proves NAMES.  It
  cannot prove which ports are uplinks (AOS-S names carry no role), and
  most models have no capture at all.  So the ``(name, role)`` sequence
  of every shipped model, in every mode, with every module, is pinned
  here as literals — not regenerated from the code under test.
* **Grammar round trip.**  Every compiled name the vendor's own codec
  recognises must classify to the member, slot and port number that
  produced it.  One form is not recognised yet and is pinned as a known
  gap: the bare-letter module port of a switch that is not stacked
  (``A1``).  This is a pipeline-compatibility check, not evidence: the
  data and the codec can be wrong together.
* **Agreement with the flat profiles.**  Where a target profile and a
  device model describe the same device in the same state, they must
  list the same ports with the same roles, so an operator is never shown
  one name in a dropdown and given another in the output.

* **Pinned part numbers and grades.**  Which J-number is which model,
  and how well each fact is graded, are tables in this file — a swap or
  a regrade in a family file is a test edit, not a silent change.

What none of this proves: a part graded ``vendor-doc`` or ``inferred`` is
only as good as the reading behind it.
"""

from __future__ import annotations

import logging
import re
from itertools import product
from pathlib import Path

import pytest

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration import device_models as dm
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.device_models import (
    SPEED_RANK,
    Deployment,
    DeviceModelRegistry,
    FamilyDef,
    Inventory,
    MemberSpec,
    ModelDef,
    compile_deployment,
    inventory_from_profile,
    load_family_file,
    load_model_families_dir,
)
from netcanon.migration.target_profiles import load_profiles_dir

from ._capture_ports import ports_in_capture, vendor_of

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
FAMILIES_DIR = LIBRARY_DIR / "model_families"
FAMILY_FILES = sorted(FAMILIES_DIR.glob("*.yaml"))


def _strict_registry() -> DeviceModelRegistry:
    """Every shipped file, loaded so that a defect RAISES.

    The runtime loader logs and skips a bad file.  Built with it, a
    shipped file that fails to load would surface here as a
    ``KeyError`` on the family's name while this module is being
    collected, and the test that says what is wrong would never run.
    """
    registry = DeviceModelRegistry()
    for path in FAMILY_FILES:
        registry.add(load_family_file(path))
    return registry


REGISTRY = _strict_registry()
PROFILES = load_profiles_dir(LIBRARY_DIR / "target_profiles")


def _compile(vendor: str, mode: str | None, *members: dict) -> Inventory:
    return compile_deployment(
        Deployment(
            vendor=vendor, mode=mode,
            members=[MemberSpec(**m) for m in members],
        ),
        REGISTRY,
    )


def _every_model() -> list[tuple[FamilyDef, ModelDef]]:
    return [
        (family, model)
        for family in REGISTRY.families.values()
        for model in family.models.values()
    ]


def _model_id(value: object) -> str:
    return getattr(value, "model", None) or getattr(value, "family", str(value))


def _module_choices(model: ModelDef) -> list[dict[str, str | None]]:
    """Every way to populate the model's bays, the empty bay included."""
    bays = list(model.bays)
    options = [[None, *model.bays[bay].accepts] for bay in bays]
    return [dict(zip(bays, choice, strict=True)) for choice in product(*options)]


def _run(start: int, count: int, prefix: str = "") -> list[str]:
    return [f"{prefix}{n}" for n in range(start, start + count)]


# ---------------------------------------------------------------------------
# Strict load
# ---------------------------------------------------------------------------


class TestShippedFamiliesLoad:
    def test_there_are_shipped_families(self) -> None:
        assert FAMILY_FILES, "no model-family files are shipped"

    def test_the_directory_holds_only_family_yaml(self) -> None:
        """The loader and the wheel's package-data glob both match
        ``*.yaml``.  A family saved as ``.yml`` would simply not ship,
        and nothing would say so."""
        strays = sorted(
            p.name for p in FAMILIES_DIR.iterdir()
            if p.suffix != ".yaml" or not p.is_file()
        )
        assert not strays, strays

    @pytest.mark.parametrize("path", FAMILY_FILES, ids=lambda p: p.name)
    def test_every_family_file_loads_strictly(self, path: Path) -> None:
        """The runtime loader logs and skips a bad file.  A typo in a
        shipped one must fail here instead of removing a family from
        the product with every other test green."""
        family = load_family_file(path)
        assert path.name == f"{family.vendor}_{family.family.lower()}.yaml", (
            f"{path.name}: a family file is named <vendor>_<family>.yaml"
        )

    def test_the_runtime_registry_holds_every_shipped_file(
        self, caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The loader the application uses takes every shipped file,
        and has nothing to warn about in any of them."""
        with caplog.at_level(logging.WARNING, logger=dm.logger.name):
            runtime = load_model_families_dir(FAMILIES_DIR)
        assert list(runtime.families) == list(REGISTRY.families)
        assert len(runtime) == len(FAMILY_FILES)
        assert not caplog.records, [r.getMessage() for r in caplog.records]

    @pytest.mark.parametrize(("family", "model"), _every_model(), ids=_model_id)
    def test_every_model_states_what_it_is(
        self, family: FamilyDef, model: ModelDef,
    ) -> None:
        assert model.display_name.strip(), model.model
        assert model.skus, (
            f"{model.model}: a shipped model names the part number(s) it "
            f"describes — that is what a config prints and what the "
            f"evidence is about"
        )
        assert model.skus[0] in model.display_name, model.model
        assert model.panel.ref.strip(), (
            f"{model.model}: a shipped model says what establishes its panel"
        )

    def test_every_grade_names_what_backs_it(self) -> None:
        for family in REGISTRY.families.values():
            for name, mode in family.modes.items():
                assert mode.naming.ref.strip(), (family.key, name)
                if mode.bay_naming is not None:
                    assert mode.bay_naming.ref.strip(), (family.key, name)
            for sku, module in family.modules.items():
                assert module.inventory.ref.strip(), (family.key, sku)
            for port in family.deployment_ports:
                assert port.naming.ref.strip(), (family.key, port.name)

    def test_no_evidence_ref_leans_on_a_legend_only_a_comment_holds(self) -> None:
        """A ``ref`` is served to API clients, who see neither the
        YAML comments nor the other family file.  A short tag defined
        in a header comment (and meaning a different document in each
        file) is of no use to them, and neither is "real configs"
        with nothing to find them by."""
        tags = re.compile(r"\b(IGSG|QS|ATMG|MCG|BP|DS|HIG|CG|CR)\b")
        for family in REGISTRY.families.values():
            grades = [mode.naming for mode in family.modes.values()]
            grades += [m.bay_naming for m in family.modes.values() if m.bay_naming]
            grades += [module.inventory for module in family.modules.values()]
            grades += [model.panel for model in family.models.values()]
            grades += [port.naming for port in family.deployment_ports]
            for grade in grades:
                assert not tags.search(grade.ref), grade.ref
                assert "real " not in grade.ref, grade.ref

    def test_every_vendor_is_one_a_codec_translates(self) -> None:
        vendor_ids = {vendor_of(name) for name in list_public_codecs()}
        for family in REGISTRY.families.values():
            assert family.vendor in vendor_ids, family.key


# ---------------------------------------------------------------------------
# Capture conformance
# ---------------------------------------------------------------------------

#: Every capture claim the shipped families make, whole: fixture ->
#: ``(family, mode, marker, members)``, each member as ``(model key,
#: member id, modules)``.  Pinned, so a ``capture`` grade can neither
#: be claimed, dropped nor re-pointed without this table changing in
#: the same review.  The marker is here and not only beside the claim
#: it guards: replacing ``module 1 type jl258a`` by a line every AOS-S
#: capture contains would otherwise pass.
EXPECTED_CLAIMS: dict[str, tuple[str, str, str, list[tuple]]] = {
    "tests/fixtures/real/aruba_aoss/hpe_community_2930f_wc1607_intervlan.cfg": (
        "aruba_aoss/2930F", "standalone", "module 1 type jl260a",
        [("2930F-48G-4SFP", None, {})],
    ),
    "tests/fixtures/real/aruba_aoss/hpe_community_2930f_wc1610_dhcp_server.cfg": (
        "aruba_aoss/2930F", "standalone", "module 1 type jl258a",
        [("2930F-8G-PoEP-2SFPP", None, {})],
    ),
    "tests/fixtures/real/aruba_aoss/hpe_community_2920_wb1608_dhcp_snooping.cfg": (
        "aruba_aoss/2920", "standalone", "module 1 type j9729a",
        [("2920-48G-PoEP", None, {})],
    ),
    "tests/fixtures/real/aruba_aoss/user_contrib_2930m_wc1611.cfg": (
        "aruba_aoss/2930M", "stacked", 'member 1 type "jl323a"',
        [("2930M-40G-8SR-PoEP", 1, {"A": "JL083A"})],
    ),
    "tests/fixtures/real/arista_eos/lwa_dcs_7060cx_32s_eos42014.txt": (
        "arista_eos/7060X", "standalone", "! device: arista (dcs-7060cx-32s, eos-4.20.14m)",
        [("DCS-7060CX-32S", None, {})],
    ),
    "tests/fixtures/real/arista_eos/dtn_dcs_7050sx3_48yc8_eos4321.txt": (
        "arista_eos/7050X3", "standalone", "! device: r2-site1-leaf1 (dcs-7050sx3-48yc8, eos-4.32.1f)",
        [("DCS-7050SX3-48YC8", None, {})],
    ),
    "tests/fixtures/real/mikrotik/user_contrib_crs310_ros7.rsc": (
        "mikrotik_routeros/CRS3xx", "standalone", "# model = crs310-8g+2s+",
        [("CRS310-8G+2S+", None, {})],
    ),
}


def _claims() -> list[tuple[FamilyDef, object]]:
    return [
        (family, claim)
        for family in REGISTRY.families.values()
        for claim in family.captures
    ]


def _claim_id(value: object) -> str:
    fixture = getattr(value, "fixture", None)
    return Path(fixture).name if fixture else getattr(value, "family", str(value))


def _claim_inventory(family: FamilyDef, claim) -> Inventory:
    return compile_deployment(
        Deployment(vendor=family.vendor, mode=claim.mode, members=claim.members),
        REGISTRY,
    )


class TestCaptureConformance:
    def test_the_claims_are_the_ones_we_expect(self) -> None:
        declared = {
            claim.fixture: (
                family.key, claim.mode, claim.marker,
                [
                    (REGISTRY.resolve(family.vendor, m.model)[1].model, m.id,
                     dict(m.modules))
                    for m in claim.members
                ],
            )
            for family, claim in _claims()
        }
        assert declared == EXPECTED_CLAIMS

    def test_the_claims_that_grant_the_grade_are_the_ones_proven_here(self) -> None:
        """``capture`` means "a test re-proves it on every run".  The
        engine grants the grade only to the claims it lists, so that
        list must be exactly the claims this module re-proves: one
        missing is a proven capture that grants nothing, one extra is
        a grade nothing checks."""
        proven = {
            (
                family, fixture, mode,
                tuple(
                    (model, member_id, tuple(sorted(modules.items())))
                    for model, member_id, modules in members
                ),
            )
            for fixture, (family, mode, _marker, members) in EXPECTED_CLAIMS.items()
        }
        assert proven == dm.PROVEN_CAPTURE_CLAIMS

    def test_a_proven_fixture_cited_for_another_deployment_grants_nothing(self) -> None:
        """The grade is granted to a whole claim, not to a fixture.
        The JL260A capture re-pointed at the JL254A -- the same port
        names, a different switch -- is a claim nothing re-proves."""
        family = REGISTRY.families["aruba_aoss/2930F"]
        data = family.model_dump(by_alias=True)
        (claim,) = [c for c in data["captures"] if "wc1607" in c["fixture"]]
        claim["members"] = [{"model": "2930F-48G-4SFPP"}]
        registry = DeviceModelRegistry([FamilyDef.model_validate(data)])
        for sku in ("JL254A", "JL260A"):
            inventory = compile_deployment(
                Deployment(vendor="aruba_aoss", mode="standalone",
                           members=[MemberSpec(model=sku)]),
                registry,
            )
            assert inventory.evidence == "vendor-doc", sku

    @pytest.mark.parametrize(("family", "claim"), _claims(), ids=_claim_id)
    def test_the_capture_is_a_committed_fixture_of_that_model(
        self, family: FamilyDef, claim,
    ) -> None:
        parts = Path(claim.fixture).parts
        assert parts[:3] == ("tests", "fixtures", "real") and ".." not in parts, (
            claim.fixture
        )
        path = REPO_ROOT / claim.fixture
        assert path.is_file(), claim.fixture
        _, text = ports_in_capture(path, family.vendor)
        assert claim.marker == claim.marker.lower(), claim.marker
        assert claim.marker in text, (
            f"{claim.fixture} does not identify itself as this model "
            f"(no {claim.marker!r} line)"
        )
        # ...and the marker is about THIS model: it carries one of the
        # part numbers of a member the claim names.
        skus = [
            sku.lower()
            for member in claim.members
            for sku in REGISTRY.resolve(family.vendor, member.model)[1].skus
        ]
        assert any(sku in claim.marker for sku in skus), (
            f"{claim.fixture}: marker {claim.marker!r} names none of {skus}"
        )

    @pytest.mark.parametrize(("family", "claim"), _claims(), ids=_claim_id)
    def test_the_capture_names_exactly_the_inventorys_ports(
        self, family: FamilyDef, claim,
    ) -> None:
        seen, _ = ports_in_capture(REPO_ROOT / claim.fixture, family.vendor)
        assert seen, f"{claim.fixture}: names no hardware port; it proves nothing"
        names = set(_claim_inventory(family, claim).names())
        unknown = sorted(seen - names)
        assert not unknown, (
            f"{claim.fixture} is a real device of this model and names "
            f"ports the model data does not have: {unknown[:12]}.  The "
            f"capture is right; the family file or the naming rule is wrong."
        )
        invented = sorted(names - seen)
        assert not invented, (
            f"the model data has ports {claim.fixture} does not show: "
            f"{invented[:12]}.  A claim grants `capture` to every port of "
            f"the deployment, so the capture has to name every one."
        )

    @pytest.mark.parametrize(("family", "claim"), _claims(), ids=_claim_id)
    def test_the_claimed_deployment_is_capture_graded_port_by_port(
        self, family: FamilyDef, claim,
    ) -> None:
        inventory = _claim_inventory(family, claim)
        assert inventory.evidence == "capture"
        assert {p.evidence for p in inventory.ports} == {"capture"}
        assert claim.fixture in inventory.evidence_refs

    def test_nothing_else_is_capture_graded(self) -> None:
        """A sibling model, another mode, another member id: none of
        them inherits a capture it is not in."""
        claimed = {
            (family.key, claim.mode, REGISTRY.resolve(family.vendor, m.model)[1].model)
            for family, claim in _claims() for m in claim.members
        }
        for family, model in _every_model():
            for mode_name in family.modes:
                if not family.supports(model, mode_name):
                    continue
                for modules in _module_choices(model):
                    inventory = _compile(
                        family.vendor, mode_name,
                        {"model": model.model, "modules": modules},
                    )
                    graded = {p.evidence for p in inventory.ports}
                    if (family.key, mode_name, model.model) in claimed:
                        continue
                    assert "capture" not in graded, (model.model, mode_name, modules)

    def test_a_captured_model_is_not_capture_graded_as_another_member(self) -> None:
        """The JL260A capture is a standalone switch.  The same model
        as a VSF member has names (``1/49``) no committed capture shows."""
        inventory = _compile("aruba_aoss", "vsf", {"model": "JL260A"})
        assert inventory.evidence == "vendor-doc"


# ---------------------------------------------------------------------------
# Exact inventories, written by hand
# ---------------------------------------------------------------------------

#: ``(vendor, model key, mode, modules)`` -> the access names and the
#: uplink names, in order.  Literals on purpose: these are the ports the
#: hardware has, typed from the sources each family file cites, and the
#: code under test must reproduce them.  Regenerating this table from
#: the compiler would make it agree with any defect.
_F = "aruba_aoss"

#: Aruba 2930F.  No bay; the uplinks continue the access numbering.
#: ``(access count, uplink port numbers)`` -> the models with that
#: panel.  The numbers are HPE's: the faceplate pictures and Table 3 of
#: the 2930F Installation and Getting Started Guide.
_2930F_PANELS: dict[tuple[int, tuple[str, ...]], list[str]] = {
    (24, ("25", "26", "27", "28")): [
        "2930F-24G-4SFPP",              # JL253A
        "2930F-24G-PoEP-4SFPP",         # JL255A
        "2930F-24G-PoEP-4SFPP-TAA",     # JL263A
        "2930F-24G-4SFP",               # JL259A
        "2930F-24G-PoEP-4SFP",          # JL261A
    ],
    (48, ("49", "50", "51", "52")): [
        "2930F-48G-4SFPP",              # JL254A
        "2930F-48G-PoEP-4SFPP",         # JL256A
        "2930F-48G-PoEP-4SFPP-TAA",     # JL264A
        "2930F-48G-4SFP",               # JL260A
        "2930F-48G-PoEP-4SFP",          # JL262A
        "2930F-48G-740W-PoEP-4SFP",     # JL557A
        "2930F-48G-740W-PoEP-4SFPP",    # JL558A
        "2930F-48G-740W-PoEP-4SFPP-TAA",  # JL559A
    ],
    (8, ("9", "10")): [
        "2930F-8G-PoEP-2SFPP",          # JL258A
        "2930F-8G-PoEP-2SFPP-TAA",      # JL692A
    ],
    (12, ("13", "14", "15", "16")): [
        "2930F-12G-PoEP-2G-2SFPP",      # JL693A
    ],
}

EXPECTED_INVENTORIES: dict[tuple[str, str, str, tuple], tuple[list[str], list[str]]] = {}
for (_access, _uplinks), _models in _2930F_PANELS.items():
    for _model in _models:
        # VSF off: bare numbers.  VSF on: every port, uplinks included,
        # takes the member number.
        EXPECTED_INVENTORIES[(_F, _model, "standalone", ())] = (
            _run(1, _access), list(_uplinks),
        )
        EXPECTED_INVENTORIES[(_F, _model, "vsf", ())] = (
            _run(1, _access, "1/"), [f"1/{n}" for n in _uplinks],
        )


#: Aruba 2930M.  A fixed panel of 24 or 48 ports with no gaps, and one
#: bay, ``A``, that is empty or holds one module.  The fixed panel is
#: all ACCESS ports (the dual-personality ports sit inside the range
#: the chassis labels "Ports (1-48T)"); every uplink comes from the bay.
#: Sources: the 2930M install guide's Tables 3 and 9, and the AOS-S
#: 16.11 Advanced Traffic Management Guide's printed configs.
_2930M_PANELS: dict[int, list[str]] = {
    24: [
        "2930M-24G",                    # JL319A
        "2930M-24G-PoEP",               # JL320A
        "2930M-24SR-PoEP",              # JL324A
        "2930M-24SR-PoE-Class6",        # R0M68A
    ],
    48: [
        "2930M-48G",                    # JL321A
        "2930M-48G-PoEP",               # JL322A
        "2930M-40G-8SR-PoEP",           # JL323A
        "2930M-40G-8SR-PoE-Class6",     # R0M67A
    ],
}
#: Bay A: what each module contributes.  ``()`` is the empty bay.
_2930M_BAY_A: dict[tuple, list[str]] = {
    (): [],
    (("A", "JL083A"),): ["A1", "A2", "A3", "A4"],   # 4 x SFP+
    (("A", "JL078A"),): ["A1"],                     # 1 x QSFP+
    (("A", "JL081A"),): ["A1", "A2", "A3", "A4"],   # 4 x Smart Rate
}
for _access, _models in _2930M_PANELS.items():
    for _model in _models:
        for _fitted, _uplinks in _2930M_BAY_A.items():
            # Stacking off: bare numbers and bare `A1`.  Stacking on:
            # the member number in front of both.
            EXPECTED_INVENTORIES[(_F, _model, "standalone", _fitted)] = (
                _run(1, _access), list(_uplinks),
            )
            EXPECTED_INVENTORIES[(_F, _model, "stacked", _fitted)] = (
                _run(1, _access, "1/"), [f"1/{n}" for n in _uplinks],
            )


#: HP / Aruba 2920.  A fixed panel of 24 or 48 ports with no gaps (the
#: four dual-personality ports are among them), and two rear bays, ``A``
#: and ``B``, each empty or holding a two-port 10G module.  Every uplink
#: comes from a bay, bay A's before bay B's.  Sources: HP QuickSpecs
#: DA-14499 V10 (ports per J-number, two 10G Expansion Module slots,
#: the J9731A and J9732A) and public 2920 output naming A1-A2, B1-B2.
_2920_PANELS: dict[int, list[str]] = {
    24: [
        "2920-24G",                     # J9726A
        "2920-24G-PoEP",                # J9727A
    ],
    48: [
        "2920-48G",                     # J9728A
        "2920-48G-PoEP",                # J9729A
        "2920-48G-PoEP-740W",           # J9836A
    ],
}
#: One bay: what each module contributes there.  ``None`` is the empty bay.
_2920_BAY_MODULES = (None, "J9731A", "J9732A")   # 2 x SFP+, 2 x 10GBASE-T
for _access, _models in _2920_PANELS.items():
    for _model in _models:
        for _in_a in _2920_BAY_MODULES:
            for _in_b in _2920_BAY_MODULES:
                _fitted = tuple(
                    (bay, sku) for bay, sku in (("A", _in_a), ("B", _in_b)) if sku
                )
                _uplinks = (["A1", "A2"] if _in_a else []) + (["B1", "B2"] if _in_b else [])
                EXPECTED_INVENTORIES[(_F, _model, "standalone", _fitted)] = (
                    _run(1, _access), list(_uplinks),
                )
                EXPECTED_INVENTORIES[(_F, _model, "stacked", _fitted)] = (
                    _run(1, _access, "1/"), [f"1/{n}" for n in _uplinks],
                )

#: HP / Aruba 2530.  No bay and no stacking module: bare numbers, the
#: uplinks numbered on from the access ports.  ``(access count, uplink
#: port numbers)`` -> the models with that panel.  The numbers are
#: HPE's: the 2530 Installation and Getting Started Guides (5998-7034a;
#: 5998-5297 for the 2SFP+ models) number each model's uplinks.  A
#: 10/100 model's four uplinks are two gigabit RJ-45 ports and then two
#: SFP, numbered on all the same.
_2530_PANELS: dict[tuple[int, tuple[str, ...]], list[str]] = {
    (48, ("49", "50", "51", "52")): [
        "2530-48G-PoEP",                # J9772A
        "2530-48G",                     # J9775A
        "2530-48-PoEP",                 # J9778A
        "2530-48",                      # J9781A
    ],
    (24, ("25", "26", "27", "28")): [
        "2530-24G-PoEP",                # J9773A
        "2530-24G",                     # J9776A
        "2530-24-PoEP",                 # J9779A
        "2530-24",                      # J9782A
    ],
    (8, ("9", "10")): [
        "2530-8G-PoEP",                 # J9774A
        "2530-8G",                      # J9777A
        "2530-8-PoEP",                  # J9780A
        "2530-8",                       # J9783A
        "2530-8-PoEP-Internal-PS",      # JL070A, inferred
    ],
    (48, ("49", "50")): [
        "2530-48G-PoEP-2SFPP",          # J9853A
        "2530-48G-2SFPP",               # J9855A
    ],
    (24, ("25", "26")): [
        "2530-24G-PoEP-2SFPP",          # J9854A
        "2530-24G-2SFPP",               # J9856A
    ],
}
#: Aruba 2540.  The same shape, with four SFP+ uplinks: the numbers
#: printed on the faceplates in Figure 1 of the 2540 Installation and
#: Getting Started Guide (5200-2084), where the SFP+ cages are the
#: leftmost ports and are numbered last.
_2540_PANELS: dict[tuple[int, tuple[str, ...]], list[str]] = {
    (24, ("25", "26", "27", "28")): [
        "2540-24G-4SFPP",               # JL354A
        "2540-24G-PoEP-4SFPP",          # JL356A
    ],
    (48, ("49", "50", "51", "52")): [
        "2540-48G-4SFPP",               # JL355A
        "2540-48G-PoEP-4SFPP",          # JL357A
    ],
}
for _panels in (_2530_PANELS, _2540_PANELS):
    for (_access, _uplinks), _models in _panels.items():
        for _model in _models:
            EXPECTED_INVENTORIES[(_F, _model, "standalone", ())] = (
                _run(1, _access), list(_uplinks),
            )


#: Cisco Catalyst 9300, the higher-scale models included.  Switch 1 (the
#: number a member takes when none is stated); the fixed panel is module
#: 0 and the network module module 1.  A name is the interface type,
#: then switch/module/port, and the type is the port's top speed, so a
#: panel of two speeds is two types numbered straight through (the
#: 48UXM).  Sources: the C9300 Hardware Installation Guide's Product
#: Overview and network-module tables, the data sheet's Table 2 and the
#: IOS XE 17.12 configuration guide and command reference.
_C = "cisco_iosxe"
_C9300_PANELS: dict[str, list[str]] = {
    "C9300-24T": _run(1, 24, "GigabitEthernet1/0/"),
    "C9300-48T": _run(1, 48, "GigabitEthernet1/0/"),
    "C9300-24P": _run(1, 24, "GigabitEthernet1/0/"),
    "C9300-48P": _run(1, 48, "GigabitEthernet1/0/"),
    "C9300-24U": _run(1, 24, "GigabitEthernet1/0/"),
    "C9300-48U": _run(1, 48, "GigabitEthernet1/0/"),
    "C9300-24H": _run(1, 24, "GigabitEthernet1/0/"),
    "C9300-48H": _run(1, 48, "GigabitEthernet1/0/"),
    "C9300-24S": _run(1, 24, "GigabitEthernet1/0/"),
    "C9300-48S": _run(1, 48, "GigabitEthernet1/0/"),
    "C9300-24UX": _run(1, 24, "TenGigabitEthernet1/0/"),
    "C9300-48UXM": [
        *_run(1, 36, "TwoGigabitEthernet1/0/"), *_run(37, 12, "TenGigabitEthernet1/0/"),
    ],
    "C9300-48UN": _run(1, 48, "FiveGigabitEthernet1/0/"),
    "C9300-24UB": _run(1, 24, "GigabitEthernet1/0/"),
    "C9300-48UB": _run(1, 48, "GigabitEthernet1/0/"),
    "C9300-24UXB": _run(1, 24, "TenGigabitEthernet1/0/"),
}
#: Bay 1: what each network module contributes.  ``()`` is the empty bay.
_C9300_BAY_1: dict[tuple, list[str]] = {
    (): [],
    (("1", "C9300-NM-4G"),): _run(1, 4, "GigabitEthernet1/1/"),
    (("1", "C9300-NM-4M"),): _run(1, 4, "TenGigabitEthernet1/1/"),
    (("1", "C9300-NM-8X"),): _run(1, 8, "TenGigabitEthernet1/1/"),
    (("1", "C9300-NM-2Q"),): _run(1, 2, "FortyGigabitEthernet1/1/"),
    (("1", "C9300-NM-2Y"),): _run(1, 2, "TwentyFiveGigE1/1/"),
}
for _model, _access_names in _C9300_PANELS.items():
    for _fitted, _uplinks in _C9300_BAY_1.items():
        EXPECTED_INVENTORIES[(_C, _model, "stack", _fitted)] = (
            list(_access_names), list(_uplinks),
        )

#: Cisco Catalyst 9300X, in the C9300 family: a panel of one type, and a
#: bay that takes the C9300X network modules only -- the C9300X-NM-4C
#: only on the 24Y, 48HX and 48TX, as the data sheet and the hardware
#: guide's network-module chapter say.  The panels' names are inferred
#: (see KNOWN_INFERRED_PARTS); the modules' are the hardware guide's
#: Tables 6-9.
_C9300X_PANELS: dict[str, list[str]] = {
    "C9300X-12Y": _run(1, 12, "TwentyFiveGigE1/0/"),
    "C9300X-24Y": _run(1, 24, "TwentyFiveGigE1/0/"),
    "C9300X-24HX": _run(1, 24, "TenGigabitEthernet1/0/"),
    "C9300X-48HX": _run(1, 48, "TenGigabitEthernet1/0/"),
    "C9300X-48TX": _run(1, 48, "TenGigabitEthernet1/0/"),
}
_C9300X_BAY_1: dict[tuple, list[str]] = {
    (): [],
    (("1", "C9300X-NM-8M"),): _run(1, 8, "TenGigabitEthernet1/1/"),
    (("1", "C9300X-NM-8Y"),): _run(1, 8, "TwentyFiveGigE1/1/"),
    (("1", "C9300X-NM-2C"),): _run(1, 2, "HundredGigE1/1/"),
    (("1", "C9300X-NM-4C"),): _run(1, 4, "HundredGigE1/1/"),
}
_C9300X_TAKES_THE_NM_4C = {"C9300X-24Y", "C9300X-48HX", "C9300X-48TX"}
for _model, _access_names in _C9300X_PANELS.items():
    for _fitted, _uplinks in _C9300X_BAY_1.items():
        if _fitted == (("1", "C9300X-NM-4C"),) and _model not in _C9300X_TAKES_THE_NM_4C:
            continue
        EXPECTED_INVENTORIES[(_C, _model, "stack", _fitted)] = (
            list(_access_names), list(_uplinks),
        )

#: Cisco Catalyst 9200, the PB models included: switch 1, the panel
#: module 0, the bay module 1.  A PXG panel is GigabitEthernet and then
#: its Multigigabit ports as TenGigabitEthernet, numbered straight
#: through: the command reference puts the Multigigabit ports of a
#: 24-port switch at 17-24 and of a 48-port one at 41-48.  Sources: the
#: C9200 Hardware Installation Guide's Product Overview tables, the
#: data sheet's Tables 2 and 3 and the IOS XE 17.12 configuration
#: guide and command reference.
_C9200_PANELS: dict[str, list[str]] = {
    "C9200-24T": _run(1, 24, "GigabitEthernet1/0/"),
    "C9200-48T": _run(1, 48, "GigabitEthernet1/0/"),
    "C9200-24P": _run(1, 24, "GigabitEthernet1/0/"),
    "C9200-48P": _run(1, 48, "GigabitEthernet1/0/"),
    "C9200-48PL": _run(1, 48, "GigabitEthernet1/0/"),
    "C9200-24PB": _run(1, 24, "GigabitEthernet1/0/"),
    "C9200-48PB": _run(1, 48, "GigabitEthernet1/0/"),
    "C9200-24PXG": [
        *_run(1, 16, "GigabitEthernet1/0/"), *_run(17, 8, "TenGigabitEthernet1/0/"),
    ],
    "C9200-48PXG": [
        *_run(1, 40, "GigabitEthernet1/0/"), *_run(41, 8, "TenGigabitEthernet1/0/"),
    ],
}
#: Bay 1: the data sheet's Table 3 says which models take which module.
_C9200_NM_4G = (("1", "C9200-NM-4G"),)
_C9200_NM_4X = (("1", "C9200-NM-4X"),)
_C9200_NM_2Y = (("1", "C9200-NM-2Y"),)
_C9200_BAY_1: dict[tuple, list[str]] = {
    (): [],
    _C9200_NM_4G: _run(1, 4, "GigabitEthernet1/1/"),
    _C9200_NM_4X: _run(1, 4, "TenGigabitEthernet1/1/"),
    _C9200_NM_2Y: _run(1, 2, "TwentyFiveGigE1/1/"),
}
for _model, _access_names in _C9200_PANELS.items():
    _takes = (
        ((), _C9200_NM_4X, _C9200_NM_2Y) if "PXG" in _model
        else ((), _C9200_NM_4G, _C9200_NM_4X)
    )
    for _fitted in _takes:
        EXPECTED_INVENTORIES[(_C, _model, "stack", _fitted)] = (
            list(_access_names), list(_C9200_BAY_1[_fitted]),
        )

#: Cisco Catalyst 9200L: no bay; the fixed uplinks are module 1 of the
#: switch all the same (the configuration guide: "On a device with SFP
#: uplink ports, the module number is 1 and the port numbers
#: restart").  The C9200L-48PXG-4X's twelve Multigigabit ports at 37-48
#: are inferred, and graded so (see KNOWN_INFERRED_PARTS).
_GI_UPLINKS = _run(1, 4, "GigabitEthernet1/1/")
_TE_UPLINKS = _run(1, 4, "TenGigabitEthernet1/1/")
_TWE_UPLINKS = _run(1, 2, "TwentyFiveGigE1/1/")
_C9200L: dict[str, tuple[list[str], list[str]]] = {
    "C9200L-24T-4G": (_run(1, 24, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9200L-48T-4G": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9200L-24P-4G": (_run(1, 24, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9200L-48P-4G": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9200L-48PL-4G": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9200L-24T-4X": (_run(1, 24, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9200L-48T-4X": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9200L-24P-4X": (_run(1, 24, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9200L-48P-4X": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9200L-48PL-4X": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9200L-24PXG-4X": (
        [*_run(1, 16, "GigabitEthernet1/0/"), *_run(17, 8, "TenGigabitEthernet1/0/")],
        _TE_UPLINKS,
    ),
    "C9200L-48PXG-4X": (
        [*_run(1, 36, "GigabitEthernet1/0/"), *_run(37, 12, "TenGigabitEthernet1/0/")],
        _TE_UPLINKS,
    ),
    "C9200L-24PXG-2Y": (
        [*_run(1, 16, "GigabitEthernet1/0/"), *_run(17, 8, "TenGigabitEthernet1/0/")],
        _TWE_UPLINKS,
    ),
    "C9200L-48PXG-2Y": (
        [*_run(1, 40, "GigabitEthernet1/0/"), *_run(41, 8, "TenGigabitEthernet1/0/")],
        _TWE_UPLINKS,
    ),
}
for _model, (_access_names, _uplinks) in _C9200L.items():
    EXPECTED_INVENTORIES[(_C, _model, "stack", ())] = (
        list(_access_names), list(_uplinks),
    )

#: Cisco Catalyst 3850: one bay, named as a C9300's is.  Sources: the
#: 3850 Hardware Installation Guide's Product Overview, the data sheet's
#: Tables 1 and 2, and the IOS XE 16.12 configuration guide and command
#: reference.  Two parts are inferred (see KNOWN_INFERRED_PARTS): the
#: WS-C3850-12X48U's Multigigabit ports at 37-48, and the C3850-NM-2-10G's
#: four names.  The C3850-NM-2-40G is not modelled.
_C3850_PANELS: dict[str, list[str]] = {
    "WS-C3850-24T": _run(1, 24, "GigabitEthernet1/0/"),
    "WS-C3850-48T": _run(1, 48, "GigabitEthernet1/0/"),
    "WS-C3850-24P": _run(1, 24, "GigabitEthernet1/0/"),
    "WS-C3850-48P": _run(1, 48, "GigabitEthernet1/0/"),
    "WS-C3850-48F": _run(1, 48, "GigabitEthernet1/0/"),
    "WS-C3850-24U": _run(1, 24, "GigabitEthernet1/0/"),
    "WS-C3850-48U": _run(1, 48, "GigabitEthernet1/0/"),
    "WS-C3850-24XU": _run(1, 24, "TenGigabitEthernet1/0/"),
    "WS-C3850-12X48U": [
        *_run(1, 36, "GigabitEthernet1/0/"), *_run(37, 12, "TenGigabitEthernet1/0/"),
    ],
    "WS-C3850-12S": _run(1, 12, "GigabitEthernet1/0/"),
    "WS-C3850-24S": _run(1, 24, "GigabitEthernet1/0/"),
    "WS-C3850-12XS": _run(1, 12, "TenGigabitEthernet1/0/"),
    "WS-C3850-24XS": _run(1, 24, "TenGigabitEthernet1/0/"),
}
_C3850_NM_4_1G = (("1", "C3850-NM-4-1G"),)
_C3850_NM_2_10G = (("1", "C3850-NM-2-10G"),)
_C3850_NM_4_10G = (("1", "C3850-NM-4-10G"),)
_C3850_NM_8_10G = (("1", "C3850-NM-8-10G"),)
_C3850_BAY_1: dict[tuple, list[str]] = {
    (): [],
    _C3850_NM_4_1G: _run(1, 4, "GigabitEthernet1/1/"),
    _C3850_NM_2_10G: [*_run(1, 2, "GigabitEthernet1/1/"), *_run(3, 2, "TenGigabitEthernet1/1/")],
    _C3850_NM_4_10G: _run(1, 4, "TenGigabitEthernet1/1/"),
    _C3850_NM_8_10G: _run(1, 8, "TenGigabitEthernet1/1/"),
}
#: The data sheet's Table 2, typed out per model.
_C3850_TAKES: dict[str, tuple] = {
    **dict.fromkeys(
        ("WS-C3850-24T", "WS-C3850-24P", "WS-C3850-24U", "WS-C3850-12S", "WS-C3850-24S"),
        ((), _C3850_NM_4_1G, _C3850_NM_2_10G),
    ),
    **dict.fromkeys(
        ("WS-C3850-48T", "WS-C3850-48P", "WS-C3850-48F", "WS-C3850-48U"),
        ((), _C3850_NM_4_1G, _C3850_NM_2_10G, _C3850_NM_4_10G),
    ),
    **dict.fromkeys(
        ("WS-C3850-24XU", "WS-C3850-12X48U"),
        ((), _C3850_NM_4_1G, _C3850_NM_2_10G, _C3850_NM_4_10G, _C3850_NM_8_10G),
    ),
    "WS-C3850-12XS": ((), _C3850_NM_4_10G),
    "WS-C3850-24XS": ((), _C3850_NM_4_10G, _C3850_NM_8_10G),
}
for _model, _access_names in _C3850_PANELS.items():
    for _fitted in _C3850_TAKES[_model]:
        EXPECTED_INVENTORIES[(_C, _model, "stack", _fitted)] = (
            list(_access_names), list(_C3850_BAY_1[_fitted]),
        )

#: Cisco Catalyst 3650: fixed uplinks, module 1 of the switch, as a
#: C9200L's are.  Sources: the 3650 Hardware Installation Guide's
#: Overview (Table 1-1, the uplink ports and their LED labels), and the
#: IOS XE 16.12 configuration guide and command reference.  Inferred
#: (see KNOWN_INFERRED_PARTS): the names of the two 1G and two 10G
#: uplinks, and the Multigigabit ports of the 12X48UQ and -UR at 37-48.
#: Four models are not modelled; the YAML says why.
_C3650_TWO_AND_TWO = [*_run(1, 2, "GigabitEthernet1/1/"), *_run(3, 2, "TenGigabitEthernet1/1/")]
_C3650_MGIG = [*_run(1, 36, "GigabitEthernet1/0/"), *_run(37, 12, "TenGigabitEthernet1/0/")]
_C3650: dict[str, tuple[list[str], list[str]]] = {
    "WS-C3650-24TS": (_run(1, 24, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "WS-C3650-48TS": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "WS-C3650-24PS": (_run(1, 24, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "WS-C3650-48PS": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "WS-C3650-48FS": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "WS-C3650-24TD": (_run(1, 24, "GigabitEthernet1/0/"), _C3650_TWO_AND_TWO),
    "WS-C3650-48TD": (_run(1, 48, "GigabitEthernet1/0/"), _C3650_TWO_AND_TWO),
    "WS-C3650-24PD": (_run(1, 24, "GigabitEthernet1/0/"), _C3650_TWO_AND_TWO),
    "WS-C3650-48PD": (_run(1, 48, "GigabitEthernet1/0/"), _C3650_TWO_AND_TWO),
    "WS-C3650-48FD": (_run(1, 48, "GigabitEthernet1/0/"), _C3650_TWO_AND_TWO),
    "WS-C3650-24PDM": (_run(1, 24, "GigabitEthernet1/0/"), _C3650_TWO_AND_TWO),
    "WS-C3650-48TQ": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "WS-C3650-48PQ": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "WS-C3650-48FQ": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "WS-C3650-48FQM": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "WS-C3650-12X48UQ": (_C3650_MGIG, _TE_UPLINKS),
    "WS-C3650-12X48UR": (_C3650_MGIG, _run(1, 8, "TenGigabitEthernet1/1/")),
}
for _model, (_access_names, _uplinks) in _C3650.items():
    EXPECTED_INVENTORIES[(_C, _model, "stack", ())] = (
        list(_access_names), list(_uplinks),
    )

#: Cisco Catalyst 9300L and 9300LM: one family, since Cisco stacks them
#: together and with nothing else; fixed uplinks, module 1 of the switch.
#: Sources: the C9300 Hardware Installation Guide's Product Overview
#: (Tables 2 and 3), the data sheet's Table 2, and the IOS XE 17.12
#: configuration guides and command reference.  Inferred (see
#: KNOWN_INFERRED_PARTS): the Multigigabit ports of the UXG models and
#: of the C9300LM-48UX at the end of the panel, and the C9300LM's four
#: TwentyFiveGigE uplinks.
_FO_UPLINKS = _run(1, 2, "FortyGigabitEthernet1/1/")
_TWE4_UPLINKS = _run(1, 4, "TwentyFiveGigE1/1/")
_C9300L_24UXG = [*_run(1, 16, "GigabitEthernet1/0/"), *_run(17, 8, "TenGigabitEthernet1/0/")]
_C9300L_48UXG = [*_run(1, 36, "GigabitEthernet1/0/"), *_run(37, 12, "TenGigabitEthernet1/0/")]
_C9300L: dict[str, tuple[list[str], list[str]]] = {
    "C9300L-24T-4G": (_run(1, 24, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9300L-24P-4G": (_run(1, 24, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9300L-24T-4X": (_run(1, 24, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9300L-24P-4X": (_run(1, 24, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9300L-48T-4G": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9300L-48P-4G": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9300L-48T-4X": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9300L-48P-4X": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9300L-48PF-4G": (_run(1, 48, "GigabitEthernet1/0/"), _GI_UPLINKS),
    "C9300L-48PF-4X": (_run(1, 48, "GigabitEthernet1/0/"), _TE_UPLINKS),
    "C9300L-24UXG-4X": (_C9300L_24UXG, _TE_UPLINKS),
    "C9300L-24UXG-2Q": (_C9300L_24UXG, _FO_UPLINKS),
    "C9300L-48UXG-4X": (_C9300L_48UXG, _TE_UPLINKS),
    "C9300L-48UXG-2Q": (_C9300L_48UXG, _FO_UPLINKS),
    "C9300LM-48T-4Y": (_run(1, 48, "GigabitEthernet1/0/"), _TWE4_UPLINKS),
    "C9300LM-24U-4Y": (_run(1, 24, "GigabitEthernet1/0/"), _TWE4_UPLINKS),
    "C9300LM-48U-4Y": (_run(1, 48, "GigabitEthernet1/0/"), _TWE4_UPLINKS),
    "C9300LM-48UX-4Y": (
        [*_run(1, 40, "GigabitEthernet1/0/"), *_run(41, 8, "TenGigabitEthernet1/0/")],
        _TWE4_UPLINKS,
    ),
}
for _model, (_access_names, _uplinks) in _C9300L.items():
    EXPECTED_INVENTORIES[(_C, _model, "stack", ())] = (
        list(_access_names), list(_uplinks),
    )

#: Cisco Catalyst 2960-X and 2960-XR: three families, since a LAN Base
#: 2960-X stacks with no 2960-XR and a LAN Lite switch does not stack.
#: Every port is module 0 of the switch, and "SFP module ports are
#: numbered consecutively following the 10/100/1000 ports".  Sources:
#: the 2960-X and 2960-XR Hardware Installation Guide's Product
#: Overview, the data sheet's Table 27, and the 15.2(2)E and 15.2(6)E
#: configuration guides.  Inferred (see KNOWN_INFERRED_PARTS): a D
#: model's two SFP+ uplinks, TenGigabitEthernet<n>/0/1-2, and every
#: name of a LAN Lite switch.  The
#: WS-C2960X-24PSQ-L is not modelled; the YAML says why.
_C2960X_TE = _run(1, 2, "TenGigabitEthernet1/0/")
_C2960X: dict[str, tuple[list[str], list[str]]] = {
    "WS-C2960X-48FPD-L": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960X-48LPD-L": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960X-24PD-L": (_run(1, 24, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960X-48TD-L": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960X-24TD-L": (_run(1, 24, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960X-48FPS-L": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960X-48LPS-L": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960X-24PS-L": (_run(1, 24, "GigabitEthernet1/0/"), _run(25, 4, "GigabitEthernet1/0/")),
    "WS-C2960X-48TS-L": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960X-24TS-L": (_run(1, 24, "GigabitEthernet1/0/"), _run(25, 4, "GigabitEthernet1/0/")),
}
_C2960X_LL: dict[str, tuple[list[str], list[str]]] = {
    "WS-C2960X-48TS-LL": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 2, "GigabitEthernet1/0/")),
    "WS-C2960X-24TS-LL": (_run(1, 24, "GigabitEthernet1/0/"), _run(25, 2, "GigabitEthernet1/0/")),
}
_C2960XR: dict[str, tuple[list[str], list[str]]] = {
    "WS-C2960XR-48FPD-I": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960XR-48LPD-I": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960XR-24PD-I": (_run(1, 24, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960XR-48TD-I": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960XR-24TD-I": (_run(1, 24, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960XR-48FPS-I": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960XR-48LPS-I": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960XR-24PS-I": (_run(1, 24, "GigabitEthernet1/0/"), _run(25, 4, "GigabitEthernet1/0/")),
    "WS-C2960XR-48TS-I": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960XR-24TS-I": (_run(1, 24, "GigabitEthernet1/0/"), _run(25, 4, "GigabitEthernet1/0/")),
}
#: Cisco Catalyst 2960-S: the LAN Base models, a FlexStack stack of up
#: to four, named as a 2960-X's are.  Sources: the 2960-S Hardware
#: Installation Guide's Product Overview (Table 1-1 and the front-panel
#: figures), the end-of-sale announcement's part numbers, and the
#: 15.0(2)SE configuration guide.  Inferred (see KNOWN_INFERRED_PARTS):
#: a D model's two SFP+ uplinks, TenGigabitEthernet<n>/0/1-2.  The LAN
#: Lite models, the 2960-SF and the 48TS-J1 are not modelled; the YAML
#: says why.
_C2960S: dict[str, tuple[list[str], list[str]]] = {
    "WS-C2960S-48FPD-L": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960S-48LPD-L": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960S-24PD-L": (_run(1, 24, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960S-48TD-L": (_run(1, 48, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960S-24TD-L": (_run(1, 24, "GigabitEthernet1/0/"), _C2960X_TE),
    "WS-C2960S-48FPS-L": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960S-48LPS-L": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960S-24PS-L": (_run(1, 24, "GigabitEthernet1/0/"), _run(25, 4, "GigabitEthernet1/0/")),
    "WS-C2960S-48TS-L": (_run(1, 48, "GigabitEthernet1/0/"), _run(49, 4, "GigabitEthernet1/0/")),
    "WS-C2960S-24TS-L": (_run(1, 24, "GigabitEthernet1/0/"), _run(25, 4, "GigabitEthernet1/0/")),
}
for _models, _mode in (
    (_C2960X, "stack"), (_C2960X_LL, "standalone"), (_C2960XR, "stack"), (_C2960S, "stack"),
):
    for _model, (_access_names, _uplinks) in _models.items():
        EXPECTED_INVENTORIES[(_C, _model, _mode, ())] = (
            list(_access_names), list(_uplinks),
        )

#: Cisco Catalyst 3750-X: one bay, its ports module 1, as a 3850's are.
#: Sources: the 3750-X and 3560-X Hardware Installation Guide's Product
#: Overview (Tables 1-1 and 1-3), the network modules' installation
#: notes, and the 15.0(2)SE and 15.2(4)E configuration guides.  The
#: C3KX-NM-10G and C3KX-SM-10G are described with an SFP+ in each 10G
#: slot, the names Cisco gives them at 10G.  Inferred (see
#: KNOWN_INFERRED_PARTS): the C3KX-NM-1G's and C3KX-NM-10GT's names, and
#: the SFP downlinks of the 12S and 24S.  Every model's bay takes every
#: module: the hardware guide lists the four for the switch and names no
#: exception.
_C3750X_PANELS: dict[str, list[str]] = {
    "WS-C3750X-24T": _run(1, 24, "GigabitEthernet1/0/"),
    "WS-C3750X-48T": _run(1, 48, "GigabitEthernet1/0/"),
    "WS-C3750X-24P": _run(1, 24, "GigabitEthernet1/0/"),
    "WS-C3750X-48P": _run(1, 48, "GigabitEthernet1/0/"),
    "WS-C3750X-48PF": _run(1, 48, "GigabitEthernet1/0/"),
    "WS-C3750X-24U": _run(1, 24, "GigabitEthernet1/0/"),
    "WS-C3750X-48U": _run(1, 48, "GigabitEthernet1/0/"),
    "WS-C3750X-12S": _run(1, 12, "GigabitEthernet1/0/"),
    "WS-C3750X-24S": _run(1, 24, "GigabitEthernet1/0/"),
}
_C3750X_BAY_1: dict[tuple, list[str]] = {
    (): [],
    (("1", "C3KX-NM-1G"),): _run(1, 4, "GigabitEthernet1/1/"),
    (("1", "C3KX-NM-10G"),): _run(1, 2, "TenGigabitEthernet1/1/"),
    (("1", "C3KX-NM-10GT"),): _run(1, 2, "TenGigabitEthernet1/1/"),
    (("1", "C3KX-SM-10G"),): _run(1, 2, "TenGigabitEthernet1/1/"),
}
for _model, _access_names in _C3750X_PANELS.items():
    for _fitted, _uplinks in _C3750X_BAY_1.items():
        EXPECTED_INVENTORIES[(_C, _model, "stack", _fitted)] = (
            list(_access_names), list(_uplinks),
        )

#: Catalyst 9500 (UADP 2.0), from the hardware guide's Product Overview
#: (Table 1 and the network modules' Table 9) and the 17.12 configuration
#: guide's breakout tables, which name the 40G ports of a C9500-12Q and
#: of a C9500-NM-2Q.  Inferred (see KNOWN_INFERRED_PARTS): the
#: TenGigabitEthernet ports of a C9500-16X, a C9500-40X and a
#: C9500-NM-8X, which no page read names.  Only the C9500-16X and -40X
#: take a module, either one.
_C9500_PANELS: dict[str, list[str]] = {
    "C9500-12Q": _run(1, 12, "FortyGigabitEthernet1/0/"),
    "C9500-24Q": _run(1, 24, "FortyGigabitEthernet1/0/"),
    "C9500-16X": _run(1, 16, "TenGigabitEthernet1/0/"),
    "C9500-40X": _run(1, 40, "TenGigabitEthernet1/0/"),
}
_C9500_BAY_1: dict[tuple, list[str]] = {
    (): [],
    (("1", "C9500-NM-8X"),): _run(1, 8, "TenGigabitEthernet1/1/"),
    (("1", "C9500-NM-2Q"),): _run(1, 2, "FortyGigabitEthernet1/1/"),
}
for _model, _access_names in _C9500_PANELS.items():
    for _fitted, _uplinks in _C9500_BAY_1.items():
        if _fitted and _model.endswith("Q"):
            continue
        EXPECTED_INVENTORIES[(_C, _model, "stackwise-virtual", _fitted)] = (
            list(_access_names), list(_uplinks),
        )

# Aruba CX 6300 and 6200, typed from HPE's tables: the twelve 6300s
# HPE's VSF guide lists for `type`, and the 6200s.  Each has its RJ45
# (or, on a JL658A, SFP+) ports and then four uplinks, member 1 alone.
_X = "aruba_aoscx"
_CX6300_PARTS = (
    "JL658A", "JL659A", "JL660A", "JL661A", "JL662A", "JL663A", "JL664A",
    "JL762A", "JL665A", "JL666A", "JL667A", "JL668A",
)
_CX6200_PARTS = (
    "R8Q67A", "R8Q68A", "R8Q69A", "R8Q70A",
    "JL724A", "JL724B", "JL725A", "JL725B", "JL726A", "JL726B",
    "JL727A", "JL727B", "JL728A", "JL728B",
    "S0M81A", "S0M82A", "S0M83A", "S0M84A", "S0M85A",
)
_AOSCX_ACCESS_PORTS: dict[int, tuple[str, ...]] = {
    24: (
        "JL658A", "JL660A", "JL662A", "JL664A", "JL666A", "JL668A",
        "R8Q67A", "R8Q68A", "JL724A", "JL724B", "JL725A", "JL725B",
        "S0M81A", "S0M82A",
    ),
    48: (
        "JL659A", "JL661A", "JL663A", "JL762A", "JL665A", "JL667A",
        "R8Q69A", "R8Q70A", "JL726A", "JL726B", "JL727A", "JL727B",
        "JL728A", "JL728B", "S0M83A", "S0M84A", "S0M85A",
    ),
}
for _access, _parts in _AOSCX_ACCESS_PORTS.items():
    for _part in _parts:
        EXPECTED_INVENTORIES[(_X, _part, "vsf", ())] = (
            _run(1, _access, "1/1/"), _run(_access + 1, 4, "1/1/"),
        )

# Aruba CX 6100 and 6000, typed from HPE's QuickSpecs photographs, each
# switch labelled with its part number and each port with its number:
# the RJ45 ports, then the uplinks.  A 12-port model's uplinks are two
# RJ45 ports (13, 14) and two SFP or SFP+ cages (15, 16).  A 6100 is
# member 1 alone, as is every 6000 (which does not stack).
_CX6100_PARTS = ("JL675A", "JL676A", "JL677A", "JL678A", "R9Y04A")
_CX6100_12_PARTS = ("JL679A",)
_CX6000_PARTS = (
    "R8N85A", "R8N85B", "R8N86A", "R8N86B", "R9Y03A", "R9Y03B",
    "R8N87A", "R8N87B", "R8N88A", "R8N88B", "R8N89A", "R8N89B",
    "S4R22A", "S4R23A",
)
_CX6100_6000_PANELS: dict[str, tuple[str, int, int]] = {
    **dict.fromkeys(("JL675A", "JL676A", "R9Y04A"), ("vsf", 48, 4)),
    **dict.fromkeys(("JL677A", "JL678A"), ("vsf", 24, 4)),
    "JL679A": ("vsf", 12, 4),
    **dict.fromkeys(
        ("R8N85A", "R8N85B", "R8N86A", "R8N86B", "R9Y03A", "R9Y03B"), ("standalone", 48, 4),
    ),
    **dict.fromkeys(("R8N87A", "R8N87B", "R8N88A", "R8N88B"), ("standalone", 24, 4)),
    **dict.fromkeys(("R8N89A", "R8N89B"), ("standalone", 12, 4)),
    **dict.fromkeys(("S4R22A", "S4R23A"), ("standalone", 8, 2)),
}
for _part, (_mode, _access, _uplinks) in _CX6100_6000_PANELS.items():
    EXPECTED_INVENTORIES[(_X, _part, _mode, ())] = (
        _run(1, _access, "1/1/"), _run(_access + 1, _uplinks, "1/1/"),
    )

# Arista EOS fixed switches, typed from Arista's data sheets, the 7050X
# and 7060X Q&As and the quick start guides' front-panel figures: each
# model's port groups in PORT-NUMBER order, as (first port, count,
# named by lane?, role).  A port named by lane is its first lane
# (`Ethernet49/1`); any other port is its number (`Ethernet3`).  Every
# model is one switch with nothing fitted.
_E = "arista_eos"
_UP, _ACC = "uplink", "access"


def _eos(*groups: tuple[int, int, bool, str]) -> tuple[list[str], list[str]]:
    access: list[str] = []
    uplinks: list[str] = []
    for first, count, by_lane, role in groups:
        names = _run(first, count, "Ethernet")
        if by_lane:
            names = [f"{name}/1" for name in names]
        (access if role == _ACC else uplinks).extend(names)
    return access, uplinks


_EOS_PANELS: dict[str, tuple[list[str], list[str]]] = {
    # 7060X, 7060X2, 7060X4 and 7260X
    "DCS-7060CX-32S": _eos((1, 32, True, _UP), (33, 2, False, _ACC)),
    "DCS-7060CX2-32S": _eos((1, 32, True, _UP), (33, 2, False, _ACC)),
    "DCS-7060SX2-48YC6": _eos((1, 48, False, _ACC), (49, 6, True, _UP)),
    "DCS-7060PX4-32": _eos((1, 32, True, _UP), (33, 2, False, _ACC)),
    "DCS-7060DX4-32": _eos((1, 32, True, _UP), (33, 2, False, _ACC)),
    "DCS-7260CX-64": _eos((1, 64, True, _UP), (65, 2, False, _ACC)),
    # 7050X3
    "DCS-7050CX3-32S": _eos((1, 32, True, _UP), (33, 2, False, _ACC)),
    "DCS-7050SX3-48YC12": _eos((1, 48, False, _ACC), (49, 12, True, _UP)),
    "DCS-7050SX3-48YC8": _eos((1, 48, False, _ACC), (49, 8, True, _UP)),
    "DCS-7050SX3-48YC8C": _eos((1, 48, False, _ACC), (49, 8, True, _UP)),
    "DCS-7050SX3-48C8": _eos((1, 48, False, _ACC), (49, 8, True, _UP)),
    "DCS-7050TX3-48C8": _eos((1, 48, False, _ACC), (49, 8, True, _UP)),
    "DCS-7050SX3-24YC4C-S": _eos((1, 24, False, _ACC), (25, 4, True, _UP)),
    "DCS-7050SX3-96YC8": _eos(
        (1, 96, False, _ACC), (97, 8, True, _UP), (105, 2, False, _ACC),
    ),
    # 7280R3
    **{
        model: _eos((1, 24, True, _UP))
        for model in ("DCS-7280PR3-24", "DCS-7280PR3K-24", "DCS-7280DR3-24", "DCS-7280DR3K-24")
    },
    **{
        model: _eos((1, 32, True, _UP), (33, 4, True, _UP))
        for model in (
            "DCS-7280CR3-32P4", "DCS-7280CR3K-32P4", "DCS-7280CR3K-32P4A",
            "DCS-7280CR3-32D4", "DCS-7280CR3K-32D4", "DCS-7280CR3K-32D4A",
        )
    },
    "DCS-7280CR3-96": _eos((1, 96, True, _UP)),
    "DCS-7280CR3K-96": _eos((1, 96, True, _UP)),
    **{
        model: _eos((1, 48, False, _ACC), (49, 8, True, _UP))
        for model in ("DCS-7280SR3-48YC8", "DCS-7280SR3K-48YC8", "DCS-7280SR3K-48YC8A")
    },
    "DCS-7280SR3-40YC6": _eos((1, 40, False, _ACC), (41, 6, True, _UP)),
    "DCS-7280SR3E-40YC6-M": _eos((1, 40, False, _ACC), (41, 6, True, _UP)),
    # 7050X: the QSFP+ ports that break out, as one 40G interface; the
    # 7050QX-32's ports 25-32 run at 40G only, and have no lane.
    "DCS-7050SX-64": _eos((1, 48, False, _ACC), (49, 4, True, _UP)),
    "DCS-7050SX-72Q": _eos((1, 48, False, _ACC), (49, 6, True, _UP)),
    "DCS-7050SX2-72Q": _eos((1, 48, False, _ACC), (49, 6, True, _UP)),
    "DCS-7050TX-48": _eos((1, 32, False, _ACC), (33, 4, True, _UP)),
    "DCS-7050TX-64": _eos((1, 48, False, _ACC), (49, 4, True, _UP)),
    "DCS-7050TX-72Q": _eos((1, 48, False, _ACC), (49, 6, True, _UP)),
    "DCS-7050QX-32": _eos((1, 24, True, _UP), (25, 8, False, _UP)),
}
for _model, _ports in _EOS_PANELS.items():
    EXPECTED_INVENTORIES[(_E, _model, "standalone", ())] = _ports

_EOS_PORT = re.compile(r"^Ethernet(\d+)(?:/1)?$")


def _eos_port_number(name: str) -> int:
    match = _EOS_PORT.match(name)
    assert match, name
    return int(match.group(1))


# Cisco Nexus 9300 -- typed by hand from the family files' sources, each
# model's port groups in PORT-NUMBER order, as (module, first port,
# count, role).  The switch's own panel is module 1; the uplink module
# of a first-generation 9396 or 93128 is module 2, its ports from 1.
_N = "cisco_nxos"


def _nxos(*groups: tuple[int, int, int, str]) -> tuple[list[str], list[str]]:
    access: list[str] = []
    uplinks: list[str] = []
    for module, first, count, role in groups:
        names = [f"Ethernet{module}/{n}" for n in range(first, first + count)]
        (access if role == _ACC else uplinks).extend(names)
    return access, uplinks


_NXOS_48_6 = ((1, 1, 48, _ACC), (1, 49, 6, _UP))
_NXOS_PANELS: dict[str, tuple[list[str], list[str]]] = {
    # 9300-EX
    "N9K-C93180YC-EX": _nxos(*_NXOS_48_6),
    "N9K-C93108TC-EX": _nxos(*_NXOS_48_6),
    "N9K-C93180LC-EX": _nxos((1, 1, 28, _UP), (1, 29, 4, _UP)),
    # 9300-FX
    "N9K-C93180YC-FX": _nxos(*_NXOS_48_6),
    "N9K-C93108TC-FX": _nxos(*_NXOS_48_6),
    "N9K-C9348GC-FXP": _nxos((1, 1, 48, _ACC), (1, 49, 4, _ACC), (1, 53, 2, _UP)),
    "N9K-C9348GC-FXP-B1": _nxos((1, 1, 48, _ACC), (1, 49, 4, _ACC), (1, 53, 2, _UP)),
    # 9300-FX2
    "N9K-C9336C-FX2": _nxos((1, 1, 36, _UP)),
    "N9K-C9336C-FX2-E": _nxos((1, 1, 36, _UP)),
    "N9K-C93240YC-FX2": _nxos((1, 1, 48, _ACC), (1, 49, 12, _UP)),
    "N9K-C93360YC-FX2": _nxos((1, 1, 96, _ACC), (1, 97, 12, _UP)),
    "N9K-C93216TC-FX2": _nxos((1, 1, 96, _ACC), (1, 97, 12, _UP)),
    # 9300-FX3
    "N9K-C93180YC-FX3": _nxos(*_NXOS_48_6),
    "N9K-C93180YC-FX3S": _nxos(*_NXOS_48_6),
    "N9K-C93108TC-FX3P": _nxos(*_NXOS_48_6),
    "N9K-C93108TC-FX3": _nxos(*_NXOS_48_6),
    "N9K-C9348GC-FX3": _nxos((1, 1, 48, _ACC), (1, 49, 4, _ACC), (1, 53, 2, _UP)),
    "N9K-C9348GC-FX3PH": _nxos(
        (1, 1, 40, _ACC), (1, 41, 8, _ACC), (1, 49, 4, _ACC), (1, 53, 2, _UP),
    ),
    # 9300-GX
    "N9K-C9316D-GX": _nxos((1, 1, 16, _UP)),
    "N9K-C93600CD-GX": _nxos((1, 1, 28, _UP), (1, 29, 8, _UP)),
    "N9K-C9364C-GX": _nxos((1, 1, 64, _UP)),
    # 9300-GX2: the two SFP+ ports are numbered after the uplinks.
    "N9K-C9364D-GX2A": _nxos((1, 1, 64, _UP), (1, 65, 2, _ACC)),
    "N9K-C9348D-GX2A": _nxos((1, 1, 48, _UP), (1, 49, 2, _ACC)),
    "N9K-C9332D-GX2B": _nxos((1, 1, 32, _UP), (1, 33, 2, _ACC)),
    "N9K-C9332D-GX2B-M": _nxos((1, 1, 32, _UP), (1, 33, 2, _ACC)),
    # 9332C-9364C
    "N9K-C9332C": _nxos((1, 1, 32, _UP), (1, 33, 2, _ACC)),
    "N9K-C9364C": _nxos((1, 1, 64, _UP), (1, 65, 2, _ACC)),
    # 9300-H
    "N9K-C9364C-H1": _nxos((1, 1, 64, _UP), (1, 65, 2, _ACC)),
    "N9K-C93400LD-H1": _nxos((1, 1, 48, _ACC), (1, 49, 4, _UP)),
    "N9K-C9332D-H2R": _nxos((1, 1, 32, _UP), (1, 33, 2, _ACC)),
    # 9300, the first generation
    "N9K-C9372PX": _nxos(*_NXOS_48_6),
    "N9K-C9372PX-E": _nxos(*_NXOS_48_6),
    "N9K-C9372TX": _nxos(*_NXOS_48_6),
    "N9K-C9372TX-E": _nxos(*_NXOS_48_6),
    "N9K-C93120TX": _nxos((1, 1, 96, _ACC), (1, 97, 6, _UP)),
    "N9K-C9332PQ": _nxos((1, 1, 32, _UP)),
    "N9K-C9396PX": _nxos((1, 1, 48, _ACC)),
    "N9K-C9396TX": _nxos((1, 1, 48, _ACC)),
    # 93128TX
    "N9K-C93128TX": _nxos((1, 1, 96, _ACC)),
}
#: Family -> each uplink module it describes -> its active ports, which
#: are module 2's from 1.  In a 93128TX the 12-port module has 8.
_NXOS_MODULE_PORTS: dict[str, dict[str, int]] = {
    "9300": {"N9K-M12PQ": 12, "N9K-M6PQ": 6, "N9K-M6PQ-E": 6, "N9K-M4PC-CFP2": 4},
    "93128TX": {"N9K-M12PQ": 8, "N9K-M6PQ": 6, "N9K-M6PQ-E": 6},
}
#: Model -> the family whose modules its bay "2" takes.
_NXOS_BAYED = {"N9K-C9396PX": "9300", "N9K-C9396TX": "9300", "N9K-C93128TX": "93128TX"}
for _model, _ports in _NXOS_PANELS.items():
    EXPECTED_INVENTORIES[(_N, _model, "standalone", ())] = _ports
for _model, _family in _NXOS_BAYED.items():
    for _sku, _count in _NXOS_MODULE_PORTS[_family].items():
        EXPECTED_INVENTORIES[(_N, _model, "standalone", (("2", _sku),))] = (
            _NXOS_PANELS[_model][0], _nxos((2, 1, _count, _UP))[1],
        )

_NXOS_PORT = re.compile(r"^Ethernet(\d+)/(\d+)$")


def _nxos_port_key(name: str) -> tuple[int, int]:
    match = _NXOS_PORT.match(name)
    assert match, name
    return int(match.group(1)), int(match.group(2))


_J = "juniper_junos"


def _junos(*groups: tuple[str, int, int, int, int, str]) -> tuple[list[str], list[str]]:
    """Each group as ``(prefix, fpc, pic, first, count, role)``."""
    access: list[str] = []
    uplinks: list[str] = []
    for prefix, fpc, pic, first, count, role in groups:
        names = [f"{prefix}-{fpc}/{pic}/{n}" for n in range(first, first + count)]
        (access if role == _ACC else uplinks).extend(names)
    return access, uplinks


#: Each model on its own, member 0.  A Junos port counts from 0 within
#: its PIC: the EX2300's uplinks are PIC 1, the EX3400's PIC 2, and an
#: EX4300-32F's SFP+ uplinks carry on PIC 0's numbering at 32.  The
#: ports a switch holds as Virtual Chassis ports by default (the EX3400's,
#: EX4300's and EX4400's rear QSFP ports, but not the EX4400-24X's front
#: ones) are no interface, and are not here.
_JUNOS_PANELS: dict[str, tuple[list[str], list[str]]] = {
    # EX2300
    "EX2300-C-12T": _junos(("ge", 0, 0, 0, 12, _ACC), ("xe", 0, 1, 0, 2, _UP)),
    "EX2300-C-12P": _junos(("ge", 0, 0, 0, 12, _ACC), ("xe", 0, 1, 0, 2, _UP)),
    "EX2300-24T": _junos(("ge", 0, 0, 0, 24, _ACC), ("xe", 0, 1, 0, 4, _UP)),
    "EX2300-24P": _junos(("ge", 0, 0, 0, 24, _ACC), ("xe", 0, 1, 0, 4, _UP)),
    "EX2300-48T": _junos(("ge", 0, 0, 0, 48, _ACC), ("xe", 0, 1, 0, 4, _UP)),
    "EX2300-48P": _junos(("ge", 0, 0, 0, 48, _ACC), ("xe", 0, 1, 0, 4, _UP)),
    # EX3400
    "EX3400-24T": _junos(("ge", 0, 0, 0, 24, _ACC), ("xe", 0, 2, 0, 4, _UP)),
    "EX3400-24P": _junos(("ge", 0, 0, 0, 24, _ACC), ("xe", 0, 2, 0, 4, _UP)),
    "EX3400-48T": _junos(("ge", 0, 0, 0, 48, _ACC), ("xe", 0, 2, 0, 4, _UP)),
    "EX3400-48P": _junos(("ge", 0, 0, 0, 48, _ACC), ("xe", 0, 2, 0, 4, _UP)),
    # EX4300: the uplink module is PIC 2.
    "EX4300-24T": _junos(("ge", 0, 0, 0, 24, _ACC)),
    "EX4300-24P": _junos(("ge", 0, 0, 0, 24, _ACC)),
    "EX4300-48T": _junos(("ge", 0, 0, 0, 48, _ACC)),
    "EX4300-48P": _junos(("ge", 0, 0, 0, 48, _ACC)),
    "EX4300-48MP": _junos(("ge", 0, 0, 0, 24, _ACC), ("mge", 0, 0, 24, 24, _ACC)),
    "EX4300-32F": _junos(("ge", 0, 0, 0, 32, _ACC), ("xe", 0, 0, 32, 4, _UP)),
    # EX4400: the extension module is PIC 2.
    "EX4400-24T": _junos(("ge", 0, 0, 0, 24, _ACC)),
    "EX4400-24P": _junos(("ge", 0, 0, 0, 24, _ACC)),
    "EX4400-48T": _junos(("ge", 0, 0, 0, 48, _ACC)),
    "EX4400-48P": _junos(("ge", 0, 0, 0, 48, _ACC)),
    "EX4400-48XP": _junos(("ge", 0, 0, 0, 48, _ACC)),
    "EX4400-48F": _junos(("ge", 0, 0, 0, 36, _ACC), ("xe", 0, 0, 36, 12, _ACC)),
    "EX4400-24X": _junos(("xe", 0, 0, 0, 24, _ACC), ("et", 0, 1, 0, 2, _UP)),
    "EX4400-24MP": _junos(("mge", 0, 0, 0, 24, _ACC)),
    "EX4400-48MP": _junos(("mge", 0, 0, 0, 48, _ACC)),
    "EX4400-48MXP": _junos(("mge", 0, 0, 0, 48, _ACC)),
    # EX4600 and EX4650
    "EX4600-40F": _junos(("xe", 0, 0, 0, 24, _ACC), ("et", 0, 0, 24, 4, _UP)),
    "EX4650-48Y": _junos(("xe", 0, 0, 0, 48, _ACC), ("et", 0, 0, 48, 8, _UP)),
    # QFX5100 and QFX5110
    "QFX5100-48S": _junos(("xe", 0, 0, 0, 48, _ACC), ("et", 0, 0, 48, 6, _UP)),
    "QFX5100-48T": _junos(("xe", 0, 0, 0, 48, _ACC), ("et", 0, 0, 48, 6, _UP)),
    "QFX5100-96S": _junos(("xe", 0, 0, 0, 96, _ACC), ("et", 0, 0, 96, 8, _UP)),
    "QFX5110-48S": _junos(("xe", 0, 0, 0, 48, _ACC), ("et", 0, 0, 48, 4, _UP)),
    # QFX5120: on the 32C the two SFP+ ports are numbered after the uplinks.
    "QFX5120-48Y": _junos(("xe", 0, 0, 0, 48, _ACC), ("et", 0, 0, 48, 8, _UP)),
    "QFX5120-48YM": _junos(("xe", 0, 0, 0, 48, _ACC), ("et", 0, 0, 48, 8, _UP)),
    "QFX5120-48T": _junos(("xe", 0, 0, 0, 48, _ACC), ("et", 0, 0, 48, 6, _UP)),
    "QFX5120-32C": _junos(("et", 0, 0, 0, 32, _UP), ("xe", 0, 0, 32, 2, _ACC)),
    # QFX5200 and QFX5210
    "QFX5200-32C": _junos(("et", 0, 0, 0, 32, _UP)),
    "QFX5210-64C": _junos(("et", 0, 0, 0, 64, _UP), ("xe", 0, 0, 64, 2, _ACC)),
}
#: Module -> its ports as ``(prefix, count)``: every one is an uplink,
#: numbered from 0 on the PIC that is its bay.
_JUNOS_MODULE_PORTS: dict[str, tuple[str, int]] = {
    "EX-UM-4X4SFP": ("xe", 4), "EX-UM-2QSFP": ("et", 2), "EX-UM-8X8SFP": ("xe", 8),
    "EX-UM-4SFPP-MR": ("xe", 4), "EX-UM-2QSFP-MR": ("et", 2),
    "EX4400-EM-4S": ("xe", 4), "EX4400-EM-4Y": ("et", 4), "EX4400-EM-1C": ("et", 1),
    "QFX-EM-4Q": ("et", 4), "EX4600-EM-8F": ("xe", 8),
}
_EX4400_MODULES = ("EX4400-EM-4S", "EX4400-EM-4Y", "EX4400-EM-1C")
_EX4600_MODULES = ("QFX-EM-4Q", "EX4600-EM-8F")
#: Model -> each bay -> the modules it takes.
_JUNOS_BAYS: dict[str, dict[str, tuple[str, ...]]] = {
    **{
        model: {"2": ("EX-UM-4X4SFP",)}
        for model in ("EX4300-24T", "EX4300-24P", "EX4300-48T", "EX4300-48P")
    },
    "EX4300-48MP": {"2": ("EX-UM-4SFPP-MR", "EX-UM-2QSFP-MR")},
    "EX4300-32F": {"2": ("EX-UM-2QSFP", "EX-UM-8X8SFP")},
    **{
        model: {"2": _EX4400_MODULES}
        for model in _JUNOS_PANELS if model.startswith("EX4400-")
    },
    "EX4600-40F": {"1": _EX4600_MODULES, "2": _EX4600_MODULES},
}
#: Model -> its first part number, where that is not the model's name:
#: every part of these carries an airflow, power or spare suffix.
_JUNOS_FIRST_PART: dict[str, str] = {
    "EX4600-40F": "EX4600-40F-AFI",
    "EX4650-48Y": "EX4650-48Y-AFO",
    "QFX5100-48S": "QFX5100-48S-AFI",
    "QFX5100-48T": "QFX5100-48T-AFI",
    "QFX5100-96S": "QFX5100-96S-AFI",
    "QFX5110-48S": "QFX5110-48S-AFO",
    "QFX5120-48Y": "QFX5120-48Y-AFO2",
    "QFX5120-48YM": "QFX5120-48YM-AFO",
    "QFX5120-48T": "QFX5120-48T-AFO",
    "QFX5120-32C": "QFX5120-32C-AFO",
    "QFX5210-64C": "QFX5210-64C-AFI",
}
for _model, _ports in _JUNOS_PANELS.items():
    _mode = "standalone" if _model == "QFX5210-64C" else "virtual-chassis"
    _bays = _JUNOS_BAYS.get(_model, {})
    for _choice in product(*[[None, *skus] for skus in _bays.values()]):
        _fitted = tuple(sorted((b, s) for b, s in zip(_bays, _choice) if s))
        _uplinks = list(_ports[1])
        for _bay, _sku in _fitted:
            _prefix, _count = _JUNOS_MODULE_PORTS[_sku]
            _uplinks += _junos((_prefix, 0, int(_bay), 0, _count, _UP))[1]
        EXPECTED_INVENTORIES[(_J, _model, _mode, _fitted)] = (_ports[0], _uplinks)

_JUNOS_PORT = re.compile(r"^(?:ge|mge|xe|et)-(\d+)/(\d+)/(\d+)$")


def _junos_port_key(name: str) -> tuple[int, int, int]:
    match = _JUNOS_PORT.match(name)
    assert match, name
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


# Dell SmartFabric OS10 -- typed by hand from the family files' sources,
# each model's port groups in PORT-NUMBER order, as (first port, count,
# role).  A port is `ethernet1/1/<port>`: OS10 has no stacking, so every
# switch is node 1, slot 1.  The S4148's ports 27 and 28 are off in its
# default profile, so they are in no group.
_D = "dell_os10"


def _os10(*groups: tuple[int, int, str]) -> tuple[list[str], list[str]]:
    access: list[str] = []
    uplinks: list[str] = []
    for first, count, role in groups:
        (access if role == _ACC else uplinks).extend(_run(first, count, "ethernet1/1/"))
    return access, uplinks


_OS10_PANELS: dict[str, tuple[list[str], list[str]]] = {
    # S5200
    "S5212F-ON": _os10((1, 12, _ACC), (13, 3, _UP)),
    "S5224F-ON": _os10((1, 24, _ACC), (25, 4, _UP)),
    "S5248F-ON": _os10((1, 48, _ACC), (49, 8, _UP)),
    "S5296F-ON": _os10((1, 96, _ACC), (97, 8, _UP)),
    "S5232F-ON": _os10((1, 32, _UP), (33, 2, _ACC)),
    # Z9
    "Z9100-ON": _os10((1, 32, _UP), (33, 2, _ACC)),
    "Z9264F-ON": _os10((1, 64, _UP), (65, 2, _ACC)),
    "Z9332F-ON": _os10((1, 32, _UP), (33, 2, _ACC)),
    "Z9432F-ON": _os10((1, 32, _UP), (33, 2, _ACC)),
    # S4100: profile-1 on the S4148.
    "S4148F-ON": _os10((1, 24, _ACC), (25, 2, _UP), (29, 2, _UP), (31, 24, _ACC)),
    "S4148T-ON": _os10((1, 24, _ACC), (25, 2, _UP), (29, 2, _UP), (31, 24, _ACC)),
    "S4128F-ON": _os10((1, 28, _ACC), (29, 2, _UP)),
    "S4128T-ON": _os10((1, 28, _ACC), (29, 2, _UP)),
    "S4112F-ON": _os10((1, 12, _ACC), (13, 3, _UP)),
    "S4112T-ON": _os10((1, 12, _ACC), (13, 3, _UP)),
    # S4048
    "S4048-ON": _os10((1, 48, _ACC), (49, 6, _UP)),
    "S4048T-ON": _os10((1, 48, _ACC), (49, 6, _UP)),
    # S3048 and S3248T: Dell calls the S3048's SFP+ ports uplinks.
    "S3048-ON": _os10((1, 48, _ACC), (49, 4, _UP)),
    "S3248T-ON": _os10((1, 48, _ACC), (49, 4, _ACC), (53, 2, _UP)),
    # N3200
    "N3248TE-ON": _os10((1, 48, _ACC), (49, 4, _ACC), (53, 2, _UP)),
}
for _model, _ports in _OS10_PANELS.items():
    EXPECTED_INVENTORIES[(_D, _model, "standalone", ())] = _ports

_OS10_PORT = re.compile(r"^ethernet1/1/(\d+)$")


def _os10_port_number(name: str) -> int:
    match = _OS10_PORT.match(name)
    assert match, name
    return int(match.group(1))


# Cisco IOS XR -- typed by hand from the family files' sources, each
# model's port groups in PORT-NUMBER order, as (interface type, module,
# first port, count, role).  A port is `<Type>0/0/<module>/<port>`: a
# fixed router is rack 0, slot 0, and a port counts from 0 within its
# module.  The N540X-16Z8Q2C-D has no ports 0 to 3.
_XR = "cisco_iosxr"
_GI, _TE, _TWE, _HU, _FH = (
    "GigabitEthernet", "TenGigE", "TwentyFiveGigE", "HundredGigE", "FourHundredGigE",
)


def _xr(*groups: tuple[str, int, int, int, str]) -> tuple[list[str], list[str]]:
    access: list[str] = []
    uplinks: list[str] = []
    for kind, module, first, count, role in groups:
        names = [f"{kind}0/0/{module}/{port}" for port in range(first, first + count)]
        (access if role == _ACC else uplinks).extend(names)
    return access, uplinks


_XR_PANELS: dict[str, tuple[list[str], list[str]]] = {
    # NCS 540: the N540-24Z8Q2C-SYS's QSFP28 ports are module 1.
    "N540-24Z8Q2C-SYS": _xr((_TE, 0, 0, 24, _ACC), (_TWE, 0, 24, 8, _ACC), (_HU, 1, 0, 2, _UP)),
    "N540-28Z4C-SYS-A": _xr((_TE, 0, 0, 28, _ACC), (_HU, 0, 28, 4, _UP)),
    "N540-12Z20G-SYS-A": _xr((_GI, 0, 0, 20, _ACC), (_TE, 0, 20, 12, _UP)),
    "N540X-12Z16G-SYS-A": _xr((_GI, 0, 0, 16, _ACC), (_TE, 0, 16, 12, _UP)),
    "N540X-16Z4G8Q2C-A": _xr(
        (_GI, 0, 0, 4, _ACC), (_TE, 0, 4, 16, _ACC), (_TWE, 0, 20, 8, _ACC), (_HU, 0, 28, 2, _UP),
    ),
    "N540X-16Z8Q2C-D": _xr((_TE, 0, 4, 16, _ACC), (_TWE, 0, 20, 8, _ACC), (_HU, 0, 28, 2, _UP)),
    # NCS 540 small density: no QSFP-class port, so the uplinks are the
    # ports of the top speed.
    "N540X-6Z18G-SYS-A": _xr((_GI, 0, 0, 18, _ACC), (_TE, 0, 18, 6, _UP)),
    "N540X-4Z14G2Q-A": _xr((_GI, 0, 0, 14, _ACC), (_TE, 0, 14, 4, _ACC), (_TWE, 0, 18, 2, _UP)),
    "N540X-6Z6G-SYS": _xr((_GI, 0, 0, 6, _ACC), (_TE, 0, 6, 6, _UP)),
    # NCS 540 large density: the QSFP-class ports come first.
    "N540-24Q2C2DD-SYS": _xr((_FH, 0, 0, 2, _UP), (_HU, 0, 2, 2, _UP), (_TWE, 0, 4, 24, _ACC)),
    # NCS 5500 fixed-port: the NCS-5501-SE's QSFP28 ports are module 1.
    "NCS-5501-SE": _xr((_TE, 0, 0, 40, _ACC), (_HU, 1, 0, 4, _UP)),
    "NCS-55A1-36H-S": _xr((_HU, 0, 0, 36, _UP)),
    # 8200
    "8201-SYS": _xr((_FH, 0, 0, 24, _UP), (_HU, 0, 24, 12, _UP)),
}
for _model, _ports in _XR_PANELS.items():
    EXPECTED_INVENTORIES[(_XR, _model, "standalone", ())] = _ports

_XR_PORT = re.compile(r"^[A-Za-z]+0/0/(\d)/(\d+)$")


def _xr_port_key(name: str) -> tuple[int, int]:
    match = _XR_PORT.match(name)
    assert match, name
    return int(match.group(1)), int(match.group(2))


# MikroTik RouterOS -- typed by hand from the family files' sources
# (MikroTik's table of each model's interfaces), each model's port
# groups as (interface type, first port, count, role).  A port is its
# type and a number counted from 1 within that type, with no member and
# no slot, and a QSFP port is named by its first lane.  A management
# port on the panel is pinned apart, in EXPECTED_PANEL_MGMT.
_MT = "mikrotik_routeros"
_ETH, _SFPP, _SFP28, _QSFPP, _QSFP28 = "ether", "sfp-sfpplus", "sfp28-", "qsfpplus", "qsfp28-"


def _mt(*groups: tuple[str, int, int, str]) -> tuple[list[str], list[str]]:
    access: list[str] = []
    uplinks: list[str] = []
    for kind, first, count, role in groups:
        lane = "-1" if kind in (_QSFPP, _QSFP28) else ""
        names = [f"{kind}{port}{lane}" for port in range(first, first + count)]
        (access if role == _ACC else uplinks).extend(names)
    return access, uplinks


_MT_PANELS: dict[str, tuple[list[str], list[str]]] = {
    # CRS3xx.  A model of SFP+ ports and one copper management port has
    # no QSFP-class port, so its uplinks are the SFP+ ports, all of them.
    "CRS305-1G-4S+": _mt((_SFPP, 1, 4, _UP)),
    "CRS309-1G-8S+": _mt((_SFPP, 1, 8, _UP)),
    "CRS317-1G-16S+": _mt((_SFPP, 1, 16, _UP)),
    "CRS310-8G+2S+": _mt((_ETH, 1, 8, _ACC), (_SFPP, 1, 2, _UP)),
    "CRS326-24G-2S+": _mt((_ETH, 1, 24, _ACC), (_SFPP, 1, 2, _UP)),
    "CRS328-24P-4S+": _mt((_ETH, 1, 24, _ACC), (_SFPP, 1, 4, _UP)),
    "CRS326-24S+2Q+": _mt((_SFPP, 1, 24, _ACC), (_QSFPP, 1, 2, _UP)),
    # The CRS354's management port is ether49: it does not move the
    # count of the SFP+ ports, which start at 1.
    "CRS354-48G-4S+2Q+": _mt((_ETH, 1, 48, _ACC), (_SFPP, 1, 4, _ACC), (_QSFPP, 1, 2, _UP)),
    "CRS354-48P-4S+2Q+": _mt((_ETH, 1, 48, _ACC), (_SFPP, 1, 4, _ACC), (_QSFPP, 1, 2, _UP)),
    # CRS5xx
    "CRS504-4XQ": _mt((_QSFP28, 1, 4, _UP)),
    "CRS510-8XS-2XQ": _mt((_SFP28, 1, 8, _ACC), (_QSFP28, 1, 2, _UP)),
    "CRS518-16XS-2XQ": _mt((_SFP28, 1, 16, _ACC), (_QSFP28, 1, 2, _UP)),
    # CCR2000
    "CCR2004-1G-12S+2XS": _mt((_SFPP, 1, 12, _ACC), (_SFP28, 1, 2, _UP)),
    "CCR2004-16G-2S+": _mt((_ETH, 1, 16, _ACC), (_SFPP, 1, 2, _UP)),
    "CCR2216-1G-12XS-2XQ": _mt((_SFP28, 1, 12, _ACC), (_QSFP28, 1, 2, _UP)),
}
for _model, _ports in _MT_PANELS.items():
    EXPECTED_INVENTORIES[(_MT, _model, "standalone", ())] = _ports

#: ``(vendor, model key)`` -> the management port on the model's PANEL.
#: A naming rule names it like any other port, and it belongs to the
#: deployment as a whole, which is the one device: RouterOS sets no
#: port apart by its name, and the CRS354's is ether49, after its 48
#: copper switch ports.
EXPECTED_PANEL_MGMT: dict[tuple[str, str], list[str]] = {
    **{
        (_MT, model): ["ether1"]
        for model in (
            "CRS305-1G-4S+", "CRS309-1G-8S+", "CRS317-1G-16S+", "CRS326-24S+2Q+",
            "CRS504-4XQ", "CRS510-8XS-2XQ", "CRS518-16XS-2XQ",
            "CCR2004-1G-12S+2XS", "CCR2216-1G-12XS-2XQ",
        )
    },
    (_MT, "CRS354-48G-4S+2Q+"): ["ether49"],
    (_MT, "CRS354-48P-4S+2Q+"): ["ether49"],
}

_MT_PORT = re.compile(r"^(ether|sfp-sfpplus|sfp28-|qsfpplus|qsfp28-)(\d+)(?:-1)?$")
_MT_TYPE_ORDER = ("ether", "sfp-sfpplus", "sfp28-", "qsfpplus", "qsfp28-")


def _mt_port_key(name: str) -> tuple[int, int]:
    match = _MT_PORT.match(name)
    assert match, name
    return _MT_TYPE_ORDER.index(match.group(1)), int(match.group(2))


# FortiGate: each model's ports as its port-list prints them (Fortinet's
# Hardware Acceleration guide, "fast path architecture" of each model),
# with the role each is given here typed beside it.  The order is the
# device's own, not a sort: a 100E lists dmz and mgmt before wan1.  The
# uplinks are the WAN ports, and on a 100E the two ports that share the
# SFP cages as well, as the older flat profiles have them.
_FG = "fortigate"
_FG_PORT_LISTS: dict[str, list[tuple[str, str]]] = {
    "FG-40F": [("wan", _UP), ("lan1", _ACC), ("lan2", _ACC), ("lan3", _ACC), ("a", _ACC)],
    "FG-60F": [
        ("wan1", _UP), ("wan2", _UP), ("dmz", _ACC),
        *((f"internal{n}", _ACC) for n in range(1, 6)),
        ("a", _ACC), ("b", _ACC),
    ],
    "FG-70G": [
        ("wan1", _UP), ("wan2", _UP),
        *((f"port{n}", _ACC) for n in range(1, 7)),
        ("a", _ACC), ("b", _ACC),
    ],
    "FG-100E": [
        ("dmz", _ACC), ("mgmt", "mgmt"), ("wan1", _UP), ("wan2", _UP),
        ("ha1", _ACC), ("ha2", _ACC),
        *((f"port{n}", _ACC) for n in range(1, 15)),
        ("port15", _UP), ("port16", _UP),
    ],
}
for _model, _listed in _FG_PORT_LISTS.items():
    EXPECTED_INVENTORIES[(_FG, _model, "standalone", ())] = (
        [name for name, role in _listed if role == _ACC],
        [name for name, role in _listed if role == _UP],
    )
EXPECTED_PANEL_MGMT[(_FG, "FG-100E")] = ["mgmt"]

#: Family key -> the ports of the whole deployment, after every
#: member's: a stack has ONE management interface, whichever switch is
#: active.
EXPECTED_DEPLOYMENT_PORTS: dict[str, list[str]] = {
    "cisco_iosxe/C9300": ["GigabitEthernet0/0"],
    "cisco_iosxe/C9300-higher-scale": ["GigabitEthernet0/0"],
    "cisco_iosxe/C9200": ["GigabitEthernet0/0"],
    "cisco_iosxe/C9200-PB": ["GigabitEthernet0/0"],
    "cisco_iosxe/C9200L": ["GigabitEthernet0/0"],
    "cisco_iosxe/C3850": ["GigabitEthernet0/0"],
    "cisco_iosxe/C3650": ["GigabitEthernet0/0"],
    "cisco_iosxe/C9300L": ["GigabitEthernet0/0"],
    "cisco_iosxe/C2960X": ["FastEthernet0"],
    "cisco_iosxe/C2960X-LL": ["FastEthernet0"],
    "cisco_iosxe/C2960S": ["FastEthernet0"],
    "cisco_iosxe/C2960XR": ["FastEthernet0"],
    "cisco_iosxe/C3750X": ["FastEthernet0"],
    "cisco_iosxe/C9500": ["GigabitEthernet0/0"],
    "aruba_aoscx/6300": ["mgmt"],
    "aruba_aoscx/6200": ["mgmt"],
    "arista_eos/7060X": ["Management1"],
    "arista_eos/7050X3": ["Management1"],
    "arista_eos/7280R3": ["Management1"],
    "arista_eos/7050X": ["Management1"],
    **{
        f"{_N}/{family}": ["mgmt0"]
        for family in (
            "9300", "9300-EX", "9300-FX", "9300-FX2", "9300-FX3", "9300-GX",
            "9300-GX2", "9300-H", "93128TX", "9332C-9364C",
        )
    },
    **{f"{_J}/{family}": ["me0"] for family in ("EX2300", "EX3400", "EX4300", "EX4400")},
    **{
        f"{_J}/{family}": ["em0", "em1"]
        for family in (
            "EX4600", "EX4650", "QFX5100", "QFX5110", "QFX5120-48Y", "QFX5120-48YM",
            "QFX5200",
        )
    },
    **{f"{_J}/{family}": ["em0"] for family in ("QFX5120-48T", "QFX5120-32C", "QFX5210")},
    **{
        f"{_D}/{family}": ["mgmt1/1/1"]
        for family in ("S5200", "Z9", "S4100", "S4048", "S3048-S3248T", "N3200")
    },
    **{
        f"{_XR}/{family}": ["MgmtEth0/RP0/CPU0/0"]
        for family in (
            "NCS540", "NCS540-small-density", "NCS540-large-density", "NCS5500", "8200",
        )
    },
}


def _every_combination() -> list[tuple[str, str, str, tuple]]:
    out = []
    for family, model in _every_model():
        for mode_name in family.modes:
            if not family.supports(model, mode_name):
                continue
            for modules in _module_choices(model):
                fitted = tuple(sorted((b, s) for b, s in modules.items() if s))
                out.append((family.vendor, model.model, mode_name, fitted))
    return out


class TestExactInventories:
    def test_every_shipped_combination_is_pinned(self) -> None:
        """A model, a mode or a module added to a family file without
        its ports being written out here is not covered by anything."""
        assert set(_every_combination()) == set(EXPECTED_INVENTORIES)

    @pytest.mark.parametrize(
        "combo", sorted(EXPECTED_INVENTORIES), ids=lambda c: f"{c[1]}-{c[2]}-{c[3]}",
    )
    def test_ports_and_roles(self, combo: tuple[str, str, str, tuple]) -> None:
        vendor, model, mode, fitted = combo
        access, uplinks = EXPECTED_INVENTORIES[combo]
        family = REGISTRY.resolve(vendor, model)[0]
        mgmt = EXPECTED_DEPLOYMENT_PORTS.get(family.key, []) + EXPECTED_PANEL_MGMT.get(
            (vendor, model), [],
        )
        inventory = _compile(vendor, mode, {"model": model, "modules": dict(fitted)})
        assert inventory.names(role="access") == access
        assert inventory.names(role="uplink") == uplinks
        assert inventory.names(role="mgmt") == mgmt
        if vendor == _E:
            # An EOS switch numbers its ports in one run, and on some
            # models the uplinks come first, or between two runs of
            # access ports: the list is in port-NUMBER order, whatever
            # the role.
            assert inventory.names() == (
                sorted(access + uplinks, key=_eos_port_number) + mgmt
            )
        elif vendor == _N:
            # So does a Nexus, module by module: on a 9364D-GX2A the two
            # SFP+ access ports are numbered after the 64 uplinks.
            assert inventory.names() == (
                sorted(access + uplinks, key=_nxos_port_key) + mgmt
            )
        elif vendor == _J:
            # And a Junos switch, PIC by PIC: on a QFX5120-32C the two
            # SFP+ access ports are numbered after the 32 uplinks.
            assert inventory.names() == (
                sorted(access + uplinks, key=_junos_port_key) + mgmt
            )
        elif vendor == _D:
            # And an OS10 switch: on an S4148 the QSFP28 uplinks sit
            # between two runs of access ports, with ports 27 and 28 off.
            assert inventory.names() == (
                sorted(access + uplinks, key=_os10_port_number) + mgmt
            )
        elif vendor == _XR:
            # And an IOS XR router, module by module: on an
            # N540-24Q2C2DD-SYS the QSFP-class uplinks come first.
            assert inventory.names() == (
                sorted(access + uplinks, key=_xr_port_key) + mgmt
            )
        elif vendor == _MT:
            # And a RouterOS device, type by type, its management port
            # among them: on a CRS354, ether49 comes after the 48 copper
            # ports and before the SFP+ ones.
            assert inventory.names() == sorted(access + uplinks + mgmt, key=_mt_port_key)
        elif vendor == _FG:
            # And a FortiGate, in the order its port-list prints: on a
            # 100E the dmz and mgmt ports come before wan1.
            assert inventory.names() == [name for name, _ in _FG_PORT_LISTS[model]]
        else:
            assert inventory.names() == access + uplinks + mgmt

    def test_every_deployment_port_is_pinned(self) -> None:
        assert {
            family.key: [p.name for p in family.deployment_ports]
            for family in REGISTRY.families.values() if family.deployment_ports
        } == EXPECTED_DEPLOYMENT_PORTS

    def test_every_panel_management_port_is_pinned(self) -> None:
        """A management port on a panel is the deployment's, with no
        member rank, so that it pairs with the management port of the
        other side and with no access port."""
        compiled = {}
        for family, model in _every_model():
            if not any(group.role == "mgmt" for group in model.ports):
                continue
            inventory = _compile(family.vendor, family.default_mode, {"model": model.model})
            mgmt = [p for p in inventory.ports if p.role == "mgmt"]
            assert {p.member_rank for p in mgmt} == {None}, model.model
            compiled[(family.vendor, model.model)] = [p.name for p in mgmt]
        assert compiled == EXPECTED_PANEL_MGMT

    @pytest.mark.parametrize(
        ("family", "model"),
        [(f, m) for f, m in _every_model() if f.naming == "aoss"],
        ids=_model_id,
    )
    def test_the_name_says_how_many_access_ports(
        self, family: FamilyDef, model: ModelDef,
    ) -> None:
        """``48G`` in a product name is 48 gigabit access ports, and
        ``8SR`` is eight Smart Rate (multi-gigabit) ones: a 2930M
        "40G 8SR" has 40 + 8, not 40.  A number with no letter after
        the series is that many 10/100 ports: HPE's 2530-48 (J9781A)
        has 48 of them, its 2530-48G (J9775A) 48 gigabit ones.  Catches
        a count typed against the wrong model."""
        gig = re.search(r"-(\d+)G\b", model.display_name)
        smart_rate = re.search(r"-(\d+)SR\b", model.display_name)
        fast = re.search(r"\b\d{4}-(\d+)(?![\dA-Za-z])", model.display_name)
        assert gig or smart_rate or fast, model.display_name
        access = [g for g in model.ports if g.role == "access"]
        assert sum(g.count for g in access if g.speed == "gig") == (
            int(gig.group(1)) if gig else 0
        ), model.display_name
        assert sum(g.count for g in access if g.speed == "fast") == (
            int(fast.group(1)) if fast else 0
        ), model.display_name
        assert sum(g.count for g in access if g.speed not in ("gig", "fast")) == (
            int(smart_rate.group(1)) if smart_rate else 0
        ), model.display_name

    @pytest.mark.parametrize(
        ("family", "model"),
        [(f, m) for f, m in _every_model() if f.naming == "catalyst"],
        ids=_model_id,
    )
    def test_a_catalyst_pid_says_how_many_access_ports(
        self, family: FamilyDef, model: ModelDef,
    ) -> None:
        """``C9300-48UXM`` is 48 access ports, whatever their types, a
        3850's ``12X48U`` is 48 of which twelve are Multigigabit, a
        C9200L's ``-4X`` is its four fixed 10G uplinks, a C9300L's
        ``-2Q`` its two 40G ones, and a C9300X's ``-48HX`` or a 3750-X's
        ``-48PF`` 48 access ports and no fixed uplink.  A 3650's letter
        after its PoE letter is its fixed uplinks, as the hardware
        guide's Table 1-1 gives them for the models modelled: S four 1G,
        D two 1G and two 10G, Q four 10G, R eight 10G.  A 2960-X's,
        2960-XR's or 2960-S's letter after its PoE letters is its fixed
        uplinks, as the hardware guides' Product Overviews give them: D
        two SFP+ (10G), S four SFP (1G), or two on a LAN Lite (``-LL``)
        switch.  A 9500's ``-12Q`` is twelve 40G ports and its ``-40X``
        forty 10G ones, as the hardware guide's Table 1 gives them, and
        none is a fixed uplink."""
        sku = model.skus[0]
        fixed = [(g.count, g.speed) for g in model.ports if g.role == "uplink"]
        if sku.startswith("WS-C3650-"):
            count = re.fullmatch(r"WS-C3650-(?:\d+X(?=\d))?(\d+)[TPFU]([SDQR])M?", sku)
            assert count, sku
            assert fixed == {
                "S": [(4, "gig")], "D": [(2, "gig"), (2, "10gig")],
                "Q": [(4, "10gig")], "R": [(8, "10gig")],
            }[count.group(2)], sku
        elif sku.startswith("C9500-"):
            count = re.fullmatch(r"C9500-(\d+)([QX])", sku)
            assert count, sku
            assert not fixed, sku
            speed = {"Q": "40gig", "X": "10gig"}[count.group(2)]
            assert {g.speed for g in model.ports if g.role == "access"} == {speed}, sku
        elif sku.startswith(("WS-C2960X", "WS-C2960S")):
            count = re.fullmatch(r"WS-C2960(?:XR?|S)-(\d+)(?:FP|LP|P|T)([DS])-(LL|L|I)", sku)
            assert count, sku
            assert fixed == (
                [(2, "10gig")] if count.group(2) == "D"
                else [(2, "gig")] if count.group(3) == "LL"
                else [(4, "gig")]
            ), sku
        else:
            count = re.fullmatch(
                r"(?:C9[23]00(?:LM|L|X)?|WS-C3850|WS-C3750X)-(?:\d+X(?=\d))?(\d+)[A-Z]+(?:-(\d)([GXQY]))?",
                sku,
            )
            assert count, sku
            if count.group(2) is None:
                assert not fixed, sku
            else:
                speed = {"G": "gig", "X": "10gig", "Q": "40gig", "Y": "25gig"}[count.group(3)]
                assert fixed == [(int(count.group(2)), speed)], sku
        assert sum(g.count for g in model.ports if g.role == "access") == int(
            count.group(1)
        ), sku


#: A Catalyst interface type and the top speed it stands for, typed from
#: the configuration guide's list of interface types (HundredGigE from
#: the hardware guide's C9300X network-module tables; FastEthernet, a
#: 2960-X's 10/100 management port, from its configuration guide).  The
#: data says both for every group; they are stated apart, so they can
#: disagree.
_SPEED_OF_TYPE: dict[str, str] = {
    "FastEthernet": "fast",
    "GigabitEthernet": "gig",
    "TwoGigabitEthernet": "2.5gig",
    "FiveGigabitEthernet": "5gig",
    "TenGigabitEthernet": "10gig",
    "TwentyFiveGigE": "25gig",
    "FortyGigabitEthernet": "40gig",
    "HundredGigE": "100gig",
}


class TestCatalystTypeAndSpeed:
    @pytest.mark.parametrize(
        "family",
        [f for f in REGISTRY.families.values() if f.naming == "catalyst"],
        ids=lambda f: f.key,
    )
    def test_every_group_states_the_speed_its_type_names(self, family: FamilyDef) -> None:
        groups = [
            (model.model, group)
            for model in family.models.values() for group in model.ports
        ] + [
            (module.sku, group)
            for module in family.modules.values() for group in module.ports
        ]
        for owner, group in groups:
            assert _SPEED_OF_TYPE[group.prefix] == group.speed, (owner, group.prefix)
        for port in family.deployment_ports:
            prefix = re.match(r"[A-Za-z]+", port.name).group(0)
            assert _SPEED_OF_TYPE[prefix] == port.speed, port.name


# ---------------------------------------------------------------------------
# Grammar round trip
# ---------------------------------------------------------------------------

#: Names the vendor's own classifier does not recognise although the
#: device uses them.  AOS-S names a flexible-module port on a switch that
#: is NOT in stacking mode with a bare letter and number (``A1``); the
#: AOS-S classifier knows the stacked form (``1/A1``) only.  Model-driven
#: mapping does not need a name to classify — an explicit rename entry is
#: applied before classification — so this is a pinned gap, not a
#: blocker.  Rot-fail: when the classifier learns the form, the test
#: below fails and this exception goes in the same change.
_UNCLASSIFIED_BARE_LETTER = re.compile(r"^[A-Z]\d+$")


#: Naming rule -> the codec whose grammar it writes.  Two codecs share
#: the ``cisco_iosxe`` vendor id; the Catalyst names are the CLI's.
_CODEC_OF_RULE: dict[str, str] = {
    "aoss": "aruba_aoss",
    "catalyst": "cisco_iosxe_cli",
    "aoscx": "aruba_aoscx",
    "eos": "arista_eos",
    "nxos": "cisco_nxos",
    "junos": "juniper_junos",
    "os10": "dell_os10",
    "iosxr": "cisco_iosxr",
    "routeros": "mikrotik_routeros",
    "fortios": "fortigate_cli",
}


class TestCompiledNamesRoundTripThroughTheCodec:
    """Will this name survive the render path?  NOT evidence that the
    name is right — the data and the classifier can be wrong together."""

    def test_every_rule_has_its_codec(self) -> None:
        assert set(_CODEC_OF_RULE) == set(dm._naming_rules())
        for rule, codec in _CODEC_OF_RULE.items():
            assert codec in list_public_codecs(), rule

    @pytest.mark.parametrize(("family", "model"), _every_model(), ids=_model_id)
    def test_the_classifier_recovers_member_slot_and_port(
        self, family: FamilyDef, model: ModelDef,
    ) -> None:
        codec = get_codec(_CODEC_OF_RULE[family.naming])
        assert vendor_of(_CODEC_OF_RULE[family.naming]) == family.vendor
        checked = 0
        for mode_name, modules in product(family.modes, _module_choices(model)):
            if not family.supports(model, mode_name):
                continue
            inventory = _compile(
                family.vendor, mode_name,
                {"model": model.model, "modules": modules},
            )
            typed_whole = {p.name for p in family.deployment_ports}
            for port in inventory.ports:
                if port.name in typed_whole:
                    # A port of the whole deployment is typed whole in
                    # the family file; no rule made it.  A management
                    # port on a panel has no member rank either, and a
                    # rule did make it.
                    continue
                identity = codec.classify_port_name(port.name)
                where = (model.model, mode_name, port.name)
                if identity.kind == "unknown":
                    assert port.member_id is None and (
                        _UNCLASSIFIED_BARE_LETTER.match(port.name)
                    ), where
                    continue
                if family.naming == "eos":
                    # The classifier reads a port named by its first
                    # lane as lane 1 of that port; whether the port is
                    # named so is read from the family file's group.
                    by_lane = [g.multi_lane for g in model.ports for _ in range(g.count)]
                    expected = ("breakout", 1) if by_lane[port.index] else ("physical", None)
                    assert (identity.kind, identity.breakout_lane) == expected, where
                    assert (identity.stack, port.member_id, port.slot) == (None, None, ""), where
                    assert identity.port == port.index + 1, where
                    checked += 1
                    continue
                if family.naming == "os10":
                    # A fixed switch is node 1, slot 1, and has no member
                    # number: the classifier reads the node as the stack.
                    # The port's number counts the ports a group passes
                    # over (the S4148's 27 and 28).
                    assert identity.kind == "physical", (*where, identity.kind)
                    assert (identity.stack, port.member_id) == (1, None), where
                    assert (identity.module, port.slot) == (1, ""), where
                    assert identity.port == port.index + 1, where
                    checked += 1
                    continue
                if family.naming == "routeros":
                    # A RouterOS port is its type and a number counted
                    # from 1 within that type, with no member and no
                    # slot.  The classifier reads a port named by its
                    # first lane as lane 1 of that port; whether the
                    # port is named so is read from the family file's
                    # group.
                    by_lane = {g.prefix: g.multi_lane for g in model.ports}
                    prefix = max((p for p in by_lane if port.name.startswith(p)), key=len)
                    expected = ("breakout", 1) if by_lane[prefix] else ("physical", None)
                    assert (identity.kind, identity.breakout_lane) == expected, where
                    assert (identity.stack, port.member_id, port.slot) == (None, None, ""), where
                    assert identity.port == port.index + 1, where
                    checked += 1
                    continue
                if family.naming == "fortios":
                    # A FortiGate port is its word and a number counted
                    # from 1 within that word, or the word alone for a
                    # word with one port; the classifier reads the word
                    # as the port's role (a FortiLink port's is
                    # ``fortilink``), and the management port as one.
                    word = next(g.prefix for g in model.ports if (
                        port.name == g.prefix or (
                            port.name.startswith(g.prefix)
                            and port.name[len(g.prefix):].isdigit()
                        )
                    ))
                    role = "fortilink" if word in ("a", "b") else word
                    expected = "mgmt" if port.role == "mgmt" else "physical"
                    assert identity.kind == expected, (*where, identity.kind)
                    assert identity.meta["fortigate_role"] == role, where
                    assert (identity.stack, port.member_id, port.slot) == (None, None, ""), where
                    if word not in ("a", "b"):
                        assert identity.port == port.index + 1, where
                    checked += 1
                    continue
                if family.naming == "iosxr":
                    # A fixed router is rack 0, slot 0, and has no
                    # member number: the classifier reads the slot as
                    # the stack.  The module is the group's slot (the
                    # panel's own is 0), a port counts from 0 within
                    # it, and its interface type is its speed.
                    assert identity.kind == "physical", (*where, identity.kind)
                    assert (identity.stack, port.member_id) == (0, None), where
                    assert identity.module == int(port.slot or "0"), where
                    assert identity.port == port.index, where
                    assert identity.name_speed_hint == port.speed, where
                    checked += 1
                    continue
                assert identity.kind == "physical", (*where, identity.kind)
                assert identity.stack == port.member_id, where
                if family.naming == "catalyst":
                    assert identity.module == int(port.slot or "0"), where
                elif family.naming == "aoscx":
                    # The slot is always 1: the switch is not modular.
                    assert (identity.module, port.slot) == (1, ""), where
                elif family.naming == "nxos":
                    # The panel is module 1, an uplink module the number
                    # of its bay.
                    assert (identity.module, identity.subslot_letter) == (
                        int(port.slot or "1"), "",
                    ), where
                elif family.naming == "junos":
                    # The slot is the PIC (the panel's own is 0), and a
                    # port counts from 0 within it.
                    assert (identity.module, identity.subslot_letter) == (
                        int(port.slot or "0"), "",
                    ), where
                    assert identity.port == port.index, where
                    checked += 1
                    continue
                else:
                    assert identity.subslot_letter == port.slot, where
                assert identity.port == port.index + 1, where
                checked += 1
        assert checked, f"{model.model}: no name was checked"

    def test_the_bare_letter_gap_is_still_a_gap(self) -> None:
        """Rot-fail for :data:`_UNCLASSIFIED_BARE_LETTER`."""
        assert get_codec("aruba_aoss").classify_port_name("A1").kind == "unknown"


# ---------------------------------------------------------------------------
# Agreement with the flat target profiles
# ---------------------------------------------------------------------------

#: Target profiles that describe a device a family also models, with the
#: deployment that is the profile's stated state — addressed by PART
#: NUMBER, never by key: the legacy keys are not consistent with each
#: other (``2930F-24G`` is the SFP+ model, ``2930F-48G`` the 1G-SFP one).
#: Every such profile must be listed (the completeness test finds them
#: by the part number in their display name, or by a model that is a
#: part number a family models).  A Cisco profile states the network
#: module it preselects (the C9300-NM-8X) and stack member 1.
#:
#: Where both exist, the family is authoritative for port mapping; the
#: profile keeps feeding the older dropdown until it is retired.
PROFILE_AGREES_WITH: dict[str, dict] = {
    "aruba_aoss/2930F-24G": {"mode": "standalone", "members": [{"model": "JL253A"}]},
    "aruba_aoss/2930F-24G-PoEP": {"mode": "standalone", "members": [{"model": "JL255A"}]},
    "aruba_aoss/2930F-48G": {"mode": "standalone", "members": [{"model": "JL260A"}]},
    "aruba_aoss/2930F-48G-PoEP": {"mode": "standalone", "members": [{"model": "JL256A"}]},
    **{
        f"cisco_iosxe/{pid}": {
            "mode": "stack",
            "members": [{"model": pid, "id": 1, "modules": {"1": "C9300-NM-8X"}}],
        }
        for pid in (
            "C9300-24P", "C9300-24U", "C9300-24UX",
            "C9300-48P", "C9300-48U", "C9300-48UXM",
        )
    },
    "aruba_aoscx/6300M-48G-PoE4-SFP56": {"mode": "vsf", "members": [{"model": "JL661A", "id": 1}]},
    **{
        f"arista_eos/{model}": {"mode": "standalone", "members": [{"model": model}]}
        for model in (
            "DCS-7060CX-32S", "DCS-7050CX3-32S", "DCS-7050SX-64", "DCS-7280CR3-32P4",
        )
    },
    # A Juniper profile states its switch on its own (FPC 0), and the
    # EX4300-48T's the SFP+ uplink module it preselects.
    "juniper_junos/EX4300-48T": {
        "mode": "virtual-chassis",
        "members": [{"model": "EX4300-48T", "id": 0, "modules": {"2": "EX-UM-4X4SFP"}}],
    },
    "juniper_junos/EX4600-40F": {
        "mode": "virtual-chassis", "members": [{"model": "EX4600-40F-AFI", "id": 0}],
    },
    "juniper_junos/QFX5120-48Y": {
        "mode": "virtual-chassis", "members": [{"model": "QFX5120-48Y-AFO2", "id": 0}],
    },
    # A MikroTik profile states a device on its own.
    **{
        f"mikrotik_routeros/{model}": {"mode": "standalone", "members": [{"model": model}]}
        for model in ("CCR2004-1G-12S+2XS", "CRS310-8G+2S+")
    },
    # A FortiGate profile states a unit on its own.
    **{
        f"fortigate/{model}": {"mode": "standalone", "members": [{"model": f"FG-{model}"}]}
        for model in ("40F", "60F", "100E")
    },
}

_PART_NUMBER = re.compile(r"\(([A-Z0-9-]+)\)")


def _comparable(inventory: Inventory) -> list[tuple]:
    """The ports as one role's list after another.  A profile lists its
    management port among the chassis ports and a family after every
    member's: where it sits in the list is not something either says."""
    return sorted(
        ((p.role, p.ordinal, p.name, p.speed, p.poe) for p in inventory.ports),
    )


class TestAgreementWithTargetProfiles:
    @pytest.mark.parametrize("key", sorted(PROFILE_AGREES_WITH))
    def test_profile_and_model_describe_the_same_ports(self, key: str) -> None:
        profile = PROFILES[key]
        spec = PROFILE_AGREES_WITH[key]
        compiled = _compile(profile.vendor, spec["mode"], *spec["members"])
        assert _comparable(inventory_from_profile(profile)) == _comparable(compiled), (
            f"{key} and the device model disagree about the same device"
        )

    def test_every_profile_of_a_modelled_device_is_checked(self) -> None:
        """A profile whose display name carries a part number a family
        models must be in :data:`PROFILE_AGREES_WITH` — otherwise the
        two registries can drift apart on that device unnoticed."""
        modelled = set()
        for key, profile in PROFILES.items():
            for part in [*_PART_NUMBER.findall(profile.display_name), profile.model]:
                if REGISTRY.resolve(profile.vendor, part) is not None:
                    modelled.add(key)
        assert modelled == set(PROFILE_AGREES_WITH)

    def test_a_family_key_never_collides_with_an_unrelated_profile_key(self) -> None:
        """A family model may share a key with a profile only when the
        two are the SAME device (listed above).  ``2930F-48G`` as a
        family key for the SFP+ model would silently pair it with the
        legacy 1G-SFP profile of that name."""
        for family, model in _every_model():
            key = f"{family.vendor}/{model.model}"
            if key not in PROFILES:
                continue
            assert key in PROFILE_AGREES_WITH, key
            twin = PROFILE_AGREES_WITH[key]["members"][0]["model"]
            assert REGISTRY.resolve(family.vendor, twin)[1].model == model.model, key


# ---------------------------------------------------------------------------
# Hardware facts, pinned
# ---------------------------------------------------------------------------

#: Part numbers that are NOT port-contributing modules.  The 2026-10
#: registry audit found a stacking module and a power supply listed as
#: 40G uplink modules in the older registry; this keeps the same mistake
#: out of the new one.
_NOT_A_PORT_MODULE = {
    "JL084A",  # 3810M stacking module
    "JL085A",  # 250 W power supply
    "JL325A",  # 2930M stacking module
    "J9733A",  # 2920 stacking module
}


class TestNoStackingModuleOrPowerSupplyIsAPortModule:
    def test_module_keys(self) -> None:
        for family in REGISTRY.families.values():
            assert not _NOT_A_PORT_MODULE & set(family.modules), family.key


class TestAruba2930F:
    """A 2930F has no module slot; its uplinks continue the access
    numbering; and VSF, not the model, decides whether a name carries a
    member number."""

    FAMILY = REGISTRY.families["aruba_aoss/2930F"]

    def test_no_2930f_has_a_bay_or_a_letter_port(self) -> None:
        assert not self.FAMILY.modules
        for model in self.FAMILY.models.values():
            assert not model.bays, model.model
            for mode_name in self.FAMILY.modes:
                names = _compile("aruba_aoss", mode_name, {"model": model.model}).names()
                lettered = [n for n in names if any(ch.isalpha() for ch in n)]
                assert not lettered, (model.model, mode_name, lettered)

    def test_a_lone_vsf_member_need_not_be_member_one(self) -> None:
        inventory = _compile("aruba_aoss", "vsf", {"model": "JL253A", "id": 3})
        assert inventory.names(role="uplink") == ["3/25", "3/26", "3/27", "3/28"]

    def test_a_vsf_fabric_holds_eight_members_and_mixes_models(self) -> None:
        eight = [{"model": "JL260A"}] * 4 + [{"model": "JL253A"}] * 4
        inventory = _compile("aruba_aoss", "vsf", *eight)
        assert inventory.member_count == 8
        assert inventory.names(member_rank=7)[-1] == "8/28"
        with pytest.raises(Exception, match="at most 8 members"):
            _compile("aruba_aoss", "vsf", *eight, {"model": "JL253A"})

    def test_standalone_is_the_default_and_is_one_device(self) -> None:
        assert self.FAMILY.default_mode == "standalone"
        inventory = _compile("aruba_aoss", None, {"model": "JL260A"})
        assert inventory.names()[0] == "1"
        assert inventory.mode_defaulted

    def test_there_are_sixteen_2930f_models(self) -> None:
        """HPE has shipped sixteen 2930F chassis J-numbers (the install
        guide, the QuickSpecs, the configuration guide and the vendor
        MIB each enumerate the same set)."""
        skus = sorted(m.skus[0] for m in self.FAMILY.models.values())
        assert skus == [
            "JL253A", "JL254A", "JL255A", "JL256A", "JL258A", "JL259A",
            "JL260A", "JL261A", "JL262A", "JL263A", "JL264A", "JL557A",
            "JL558A", "JL559A", "JL692A", "JL693A",
        ]

    @pytest.mark.parametrize(
        ("sku", "speed", "cage"),
        [
            # "4SFP" in the product name: 1G SFP cages.
            ("JL259A", "gig", "sfp"), ("JL260A", "gig", "sfp"),
            ("JL261A", "gig", "sfp"), ("JL262A", "gig", "sfp"),
            # The JL557A is 1G SFP although the current QuickSpecs
            # prints "4 SFP+" in its block (the same block gives 104
            # Gb/s, which only 1G uplinks add up to).
            ("JL557A", "gig", "sfp"),
            # "4SFP+" / "2SFP+": 1G/10G SFP+ cages.
            ("JL253A", "10gig", "sfp+"), ("JL254A", "10gig", "sfp+"),
            ("JL255A", "10gig", "sfp+"), ("JL256A", "10gig", "sfp+"),
            ("JL258A", "10gig", "sfp+"), ("JL263A", "10gig", "sfp+"),
            ("JL264A", "10gig", "sfp+"), ("JL692A", "10gig", "sfp+"),
            # The JL558A is SFP+ although the QuickSpecs ordering table
            # gives it the 1G-only transceiver rules (and, in V20,
            # printed "4 SFP 1G ports" for it).
            ("JL558A", "10gig", "sfp+"), ("JL559A", "10gig", "sfp+"),
        ],
    )
    def test_uplink_class(self, sku: str, speed: str, cage: str) -> None:
        uplinks = [
            p for p in _compile("aruba_aoss", None, {"model": sku}).ports
            if p.role == "uplink"
        ]
        assert {(p.speed, p.cage) for p in uplinks} == {(speed, cage)}, sku

    def test_the_12_port_model_has_two_kinds_of_uplink(self) -> None:
        """JL693A: ports 13-14 are copper gigabit WITHOUT PoE, 15-16
        are SFP+.  HPE calls all four uplinks."""
        ports = {p.name: p for p in _compile("aruba_aoss", None, {"model": "JL693A"}).ports}
        assert all(ports[str(n)].poe for n in range(1, 13))
        for name in ("13", "14"):
            assert (ports[name].role, ports[name].speed, ports[name].cage,
                    ports[name].poe) == ("uplink", "gig", "rj45", False)
        for name in ("15", "16"):
            assert (ports[name].role, ports[name].speed, ports[name].cage) == (
                "uplink", "10gig", "sfp+")

    def test_poe_models(self) -> None:
        for model in self.FAMILY.models.values():
            access = [g for g in model.ports if g.role == "access"]
            assert all(g.poe for g in access) == ("PoE" in model.display_name), (
                model.display_name
            )

    def test_a_taa_twin_does_not_inherit_its_siblings_capture(self) -> None:
        """Same ports, different J-number.  A JL692A config identifies
        itself as a JL692A; the committed JL258A capture proves nothing
        about it."""
        twin = _compile("aruba_aoss", "standalone", {"model": "JL692A"})
        captured = _compile("aruba_aoss", "standalone", {"model": "JL258A"})
        assert twin.names() == captured.names()
        assert captured.evidence == "capture"
        assert twin.evidence == "vendor-doc"

    def test_an_ordering_alias_resolves_to_the_same_hardware(self) -> None:
        """``JL256ACM`` is how the JL256A is ordered in the US and
        Canada; an operator reading a purchase order may type it."""
        assert REGISTRY.resolve("aruba_aoss", "JL256ACM")[1].model == (
            REGISTRY.resolve("aruba_aoss", "JL256A")[1].model
        )


class TestAruba2920:
    """A 2920 has two uplink bays, ``A`` and ``B``, each for a two-port
    10G module, and a stacking slot; a stack holds at most four."""

    FAMILY = REGISTRY.families["aruba_aoss/2920"]

    def test_there_are_five_2920_models(self) -> None:
        skus = sorted(m.skus[0] for m in self.FAMILY.models.values())
        assert skus == ["J9726A", "J9727A", "J9728A", "J9729A", "J9836A"]

    def test_every_model_has_bays_a_and_b_taking_the_two_modules(self) -> None:
        """Two bays on every chassis, each taking the SFP+ or the
        10GBASE-T module.  The J9733A is the stacking module and has no
        interface."""
        assert set(self.FAMILY.modules) == {"J9731A", "J9732A"}
        for model in self.FAMILY.models.values():
            assert list(model.bays) == ["A", "B"], model.model
            for bay in ("A", "B"):
                assert model.bays[bay].accepts == ["J9731A", "J9732A"], model.model

    def test_the_fixed_panel_is_all_access_ports(self) -> None:
        for model in self.FAMILY.models.values():
            assert {g.role for g in model.ports} == {"access"}, model.model
            assert sum(g.count for g in model.ports) in (24, 48), model.model

    def test_standalone_is_the_default(self) -> None:
        """A 2920 first powered on without a stacking module has
        stacking disabled, and the module is an option."""
        assert self.FAMILY.default_mode == "standalone"

    def test_a_48_port_poe_with_both_modules_stacked_as_member_3(self) -> None:
        inventory = _compile(
            "aruba_aoss", "stacked",
            {"model": "J9729A", "id": 3, "modules": {"A": "J9731A", "B": "J9732A"}},
        )
        assert inventory.names()[:2] == ["3/1", "3/2"]
        assert inventory.names()[-5:] == ["3/48", "3/A1", "3/A2", "3/B1", "3/B2"]

    def test_bay_b_alone_names_b1_and_b2(self) -> None:
        """A module in bay B with bay A empty is ``B1``-``B2``, not
        ``A1``-``A2``."""
        inventory = _compile(
            "aruba_aoss", "standalone", {"model": "J9726A", "modules": {"B": "J9731A"}},
        )
        assert inventory.names(role="uplink") == ["B1", "B2"]

    def test_a_stack_holds_at_most_four(self) -> None:
        four = [{"model": "J9728A"} for _ in range(4)]
        inventory = _compile("aruba_aoss", "stacked", *four)
        assert inventory.member_count == 4
        assert inventory.names(member_rank=3) == _run(1, 48, "4/")
        with pytest.raises(Exception, match="at most 4 members"):
            _compile("aruba_aoss", "stacked", *four, {"model": "J9726A"})

    def test_a_2920_and_a_2930m_cannot_share_a_deployment(self) -> None:
        """A 2920 stacks only with other 2920s."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("aruba_aoss", "stacked", {"model": "J9729A"}, {"model": "JL322A"})

    def test_the_capture_covers_exactly_what_it_shows(self) -> None:
        """The committed capture is a standalone J9729A with both bays
        empty.  A J9836A -- the same port names -- is a different model;
        the same J9729A with a module, or stacked, is a deployment the
        capture does not show."""
        captured = _compile("aruba_aoss", "standalone", {"model": "J9729A"})
        assert {p.evidence for p in captured.ports} == {"capture"}
        sibling = _compile("aruba_aoss", "standalone", {"model": "J9836A"})
        assert sibling.names() == captured.names()
        assert {p.evidence for p in sibling.ports} == {"inferred"}
        with_module = _compile(
            "aruba_aoss", "standalone", {"model": "J9729A", "modules": {"A": "J9731A"}},
        )
        assert {p.evidence for p in with_module.ports if not p.module} == {"capture"}
        assert {p.evidence for p in with_module.ports if p.module} == {"inferred"}
        stacked = _compile("aruba_aoss", "stacked", {"model": "J9729A", "id": 1})
        assert "capture" not in {p.evidence for p in stacked.ports}


class TestAruba2930M:
    """A 2930M has one uplink bay, ``A``, and names its ports with or
    without a member number depending on whether stacking is enabled —
    a state that depends on the unit's history, not its model."""

    FAMILY = REGISTRY.families["aruba_aoss/2930M"]

    def test_there_are_eight_2930m_models(self) -> None:
        skus = sorted(m.skus[0] for m in self.FAMILY.models.values())
        assert skus == [
            "JL319A", "JL320A", "JL321A", "JL322A", "JL323A", "JL324A",
            "R0M67A", "R0M68A",
        ]

    def test_every_model_has_exactly_bay_a_taking_the_three_modules(self) -> None:
        """One bay, lettered ``A``, on every chassis; it takes the SFP+,
        QSFP+ or Smart Rate module.  The JL079A (2-port QSFP+) is a
        3810M module and is not accepted."""
        assert set(self.FAMILY.modules) == {"JL083A", "JL078A", "JL081A"}
        for model in self.FAMILY.models.values():
            assert list(model.bays) == ["A"], model.model
            assert model.bays["A"].accepts == ["JL083A", "JL078A", "JL081A"]

    def test_the_fixed_panel_is_all_access_ports(self) -> None:
        """The dual-personality ports are access ports.  As uplinks
        they would take a 2930F's 49-52 ahead of the SFP+ module and
        push four access ports off the end."""
        for model in self.FAMILY.models.values():
            assert {g.role for g in model.ports} == {"access"}, model.model
            assert not any(g.slot for g in model.ports), model.model

    def test_a_48_port_poe_with_the_sfp_plus_module_stacked(self) -> None:
        """2930M-48G-PoE+ with a JL083A, stacking enabled, one unit:
        ``1/1``-``1/48`` and ``1/A1``-``1/A4``."""
        inventory = _compile(
            "aruba_aoss", "stacked",
            {"model": "JL322A", "modules": {"A": "JL083A"}},
        )
        assert inventory.names(role="access") == _run(1, 48, "1/")
        assert inventory.names(role="uplink") == ["1/A1", "1/A2", "1/A3", "1/A4"]
        assert inventory.evidence == "vendor-doc"

    def test_the_same_unit_with_stacking_disabled(self) -> None:
        inventory = _compile(
            "aruba_aoss", "standalone",
            {"model": "JL322A", "modules": {"A": "JL083A"}},
        )
        assert inventory.names() == [*_run(1, 48), "A1", "A2", "A3", "A4"]

    def test_stacking_is_the_default_and_the_inventory_says_so(self) -> None:
        inventory = _compile("aruba_aoss", None, {"model": "JL322A"})
        assert (inventory.mode, inventory.mode_defaulted) == ("stacked", True)
        assert inventory.names()[0] == "1/1"
        assert any("No deployment mode was stated" in c for c in inventory.caveats)

    def test_an_empty_bay_has_no_uplinks(self) -> None:
        inventory = _compile("aruba_aoss", "stacked", {"model": "JL322A", "modules": {"A": None}})
        assert inventory.names(role="uplink") == []
        assert len(inventory.ports) == 48

    def test_the_qsfp_module_is_one_port(self) -> None:
        inventory = _compile(
            "aruba_aoss", "stacked", {"model": "JL322A", "modules": {"A": "JL078A"}},
        )
        (port,) = [p for p in inventory.ports if p.role == "uplink"]
        assert (port.name, port.speed, port.cage) == ("1/A1", "40gig", "qsfp+")

    def test_smart_rate_ports_come_first_on_the_40g_8sr_models(self) -> None:
        """The chassis prints "HPE Smart Rate ... Ports (1-8)" and
        "10/100/1000 BASE-T ... Ports (9-48T)".  HPE's QuickSpecs lists
        the port types in another order (36, 4 combo, 8 Smart Rate),
        which is a listing order and not the faceplate."""
        for sku in ("JL323A", "R0M67A"):
            ports = _compile("aruba_aoss", "standalone", {"model": sku}).ports
            assert {p.speed for p in ports[:8]} == {"10gig"}, sku
            assert {p.speed for p in ports[8:]} == {"gig"}, sku
            assert {p.cage for p in ports[44:]} == {"combo"}, sku
            assert {p.cage for p in ports[:44]} == {"rj45"}, sku

    @pytest.mark.parametrize(
        ("sku", "combo"),
        [("JL319A", _run(21, 4)), ("JL320A", _run(21, 4)),
         ("JL321A", _run(45, 4)), ("JL322A", _run(45, 4)),
         ("JL324A", []), ("R0M68A", [])],
    )
    def test_dual_personality_ports_are_the_last_four(
        self, sku: str, combo: list[str],
    ) -> None:
        ports = _compile("aruba_aoss", "standalone", {"model": sku}).ports
        assert [p.name for p in ports if p.cage == "combo"] == combo

    def test_the_all_smart_rate_models_top_out_at_five_gig(self) -> None:
        """JL324A / R0M68A Smart Rate ports are 1/2.5/5G — "no 10G
        support" (install guide, Table 3 note)."""
        for sku in ("JL324A", "R0M68A"):
            ports = _compile("aruba_aoss", "standalone", {"model": sku}).ports
            assert {p.speed for p in ports} == {"5gig"}, sku

    def test_a_stack_holds_ten_members_and_mixes_models(self) -> None:
        ten = [{"model": "JL322A", "modules": {"A": "JL083A"}}] * 5 + [{"model": "JL319A"}] * 5
        inventory = _compile("aruba_aoss", "stacked", *ten)
        assert inventory.member_count == 10
        assert inventory.names(member_rank=0)[-1] == "1/A4"
        assert inventory.names(member_rank=9) == _run(1, 24, "10/")
        with pytest.raises(Exception, match="at most 10 members"):
            _compile("aruba_aoss", "stacked", *ten, {"model": "JL319A"})

    def test_a_2930m_and_a_2930f_cannot_share_a_deployment(self) -> None:
        """HPE: "You cannot stack a 2930M with a 2920 switch. You can
        only stack similar switches"."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("aruba_aoss", "stacked", {"model": "JL322A"}, {"model": "JL260A"})

    def test_the_capture_covers_exactly_what_it_shows(self) -> None:
        """The committed capture is a JL323A + JL083A as member 1.  A
        JL322A — the same port names — is a different model; the same
        JL323A with the QSFP+ module, or as member 2, is a deployment
        the capture does not show."""
        captured = _compile(
            "aruba_aoss", "stacked",
            {"model": "JL323A", "id": 1, "modules": {"A": "JL083A"}},
        )
        assert {p.evidence for p in captured.ports} == {"capture"}
        sibling = _compile(
            "aruba_aoss", "stacked", {"model": "JL322A", "modules": {"A": "JL083A"}},
        )
        assert sibling.names() == captured.names()
        assert "capture" not in {p.evidence for p in sibling.ports}
        other_module = _compile(
            "aruba_aoss", "stacked", {"model": "JL323A", "modules": {"A": "JL078A"}},
        )
        assert {p.evidence for p in other_module.ports if not p.module} == {"capture"}
        assert {p.evidence for p in other_module.ports if p.module} == {"vendor-doc"}
        as_member_two = _compile(
            "aruba_aoss", "stacked",
            {"model": "JL323A", "id": 2, "modules": {"A": "JL083A"}},
        )
        assert "capture" not in {p.evidence for p in as_member_two.ports}


# ---------------------------------------------------------------------------
# Part numbers and grades, pinned
# ---------------------------------------------------------------------------

#: Part number -> model key, typed by hand from the vendor's own lists
#: (the install guides' Table 3 and the QuickSpecs).  A comment beside a
#: panel table is not a guard: two J-numbers swapped in a family file
#: would compile a 48-port switch as a 24-port one with every other
#: test green.
EXPECTED_PART_NUMBERS: dict[tuple[str, str], str] = {
    # Aruba 2930F
    ("aruba_aoss", "JL253A"): "2930F-24G-4SFPP",
    ("aruba_aoss", "JL254A"): "2930F-48G-4SFPP",
    ("aruba_aoss", "JL255A"): "2930F-24G-PoEP-4SFPP",
    ("aruba_aoss", "JL256A"): "2930F-48G-PoEP-4SFPP",
    ("aruba_aoss", "JL258A"): "2930F-8G-PoEP-2SFPP",
    ("aruba_aoss", "JL259A"): "2930F-24G-4SFP",
    ("aruba_aoss", "JL260A"): "2930F-48G-4SFP",
    ("aruba_aoss", "JL261A"): "2930F-24G-PoEP-4SFP",
    ("aruba_aoss", "JL262A"): "2930F-48G-PoEP-4SFP",
    ("aruba_aoss", "JL263A"): "2930F-24G-PoEP-4SFPP-TAA",
    ("aruba_aoss", "JL264A"): "2930F-48G-PoEP-4SFPP-TAA",
    ("aruba_aoss", "JL557A"): "2930F-48G-740W-PoEP-4SFP",
    ("aruba_aoss", "JL558A"): "2930F-48G-740W-PoEP-4SFPP",
    ("aruba_aoss", "JL559A"): "2930F-48G-740W-PoEP-4SFPP-TAA",
    ("aruba_aoss", "JL692A"): "2930F-8G-PoEP-2SFPP-TAA",
    ("aruba_aoss", "JL693A"): "2930F-12G-PoEP-2G-2SFPP",
    # HP / Aruba 2530
    ("aruba_aoss", "J9772A"): "2530-48G-PoEP",
    ("aruba_aoss", "J9773A"): "2530-24G-PoEP",
    ("aruba_aoss", "J9774A"): "2530-8G-PoEP",
    ("aruba_aoss", "J9775A"): "2530-48G",
    ("aruba_aoss", "J9776A"): "2530-24G",
    ("aruba_aoss", "J9777A"): "2530-8G",
    ("aruba_aoss", "J9778A"): "2530-48-PoEP",
    ("aruba_aoss", "J9779A"): "2530-24-PoEP",
    ("aruba_aoss", "J9780A"): "2530-8-PoEP",
    ("aruba_aoss", "J9781A"): "2530-48",
    ("aruba_aoss", "J9782A"): "2530-24",
    ("aruba_aoss", "J9783A"): "2530-8",
    ("aruba_aoss", "JL070A"): "2530-8-PoEP-Internal-PS",
    ("aruba_aoss", "J9853A"): "2530-48G-PoEP-2SFPP",
    ("aruba_aoss", "J9854A"): "2530-24G-PoEP-2SFPP",
    ("aruba_aoss", "J9855A"): "2530-48G-2SFPP",
    ("aruba_aoss", "J9856A"): "2530-24G-2SFPP",
    # Aruba 2540
    ("aruba_aoss", "JL354A"): "2540-24G-4SFPP",
    ("aruba_aoss", "JL355A"): "2540-48G-4SFPP",
    ("aruba_aoss", "JL356A"): "2540-24G-PoEP-4SFPP",
    ("aruba_aoss", "JL357A"): "2540-48G-PoEP-4SFPP",
    # HP / Aruba 2920
    ("aruba_aoss", "J9726A"): "2920-24G",
    ("aruba_aoss", "J9727A"): "2920-24G-PoEP",
    ("aruba_aoss", "J9728A"): "2920-48G",
    ("aruba_aoss", "J9729A"): "2920-48G-PoEP",
    ("aruba_aoss", "J9836A"): "2920-48G-PoEP-740W",
    # Aruba 2930M
    ("aruba_aoss", "JL319A"): "2930M-24G",
    ("aruba_aoss", "JL320A"): "2930M-24G-PoEP",
    ("aruba_aoss", "JL321A"): "2930M-48G",
    ("aruba_aoss", "JL322A"): "2930M-48G-PoEP",
    ("aruba_aoss", "JL323A"): "2930M-40G-8SR-PoEP",
    ("aruba_aoss", "JL324A"): "2930M-24SR-PoEP",
    ("aruba_aoss", "R0M67A"): "2930M-40G-8SR-PoE-Class6",
    ("aruba_aoss", "R0M68A"): "2930M-24SR-PoE-Class6",
    # Cisco Catalyst 9300 and 9300X: the PID is the model key.
    **{
        ("cisco_iosxe", pid): pid
        for pid in (
            "C9300-24T", "C9300-48T", "C9300-24P", "C9300-48P",
            "C9300-24U", "C9300-48U", "C9300-24H", "C9300-48H",
            "C9300-24S", "C9300-48S", "C9300-24UX", "C9300-48UXM",
            "C9300-48UN", "C9300-24UB", "C9300-48UB", "C9300-24UXB",
            "C9300X-12Y", "C9300X-24Y", "C9300X-24HX", "C9300X-48HX", "C9300X-48TX",
        )
    },
    # Cisco Catalyst 9200, 9200L, 3850, 3650, 9300L, 9300LM, 2960-X,
    # 2960-XR, 2960-S, 3750-X and 9500: the PID is the model key (a
    # 3850's, 3650's, 3750-X's or 9500's without its license suffix; a
    # 2960-X's or 2960-S's with it, since it is part of the PID).
    **{
        ("cisco_iosxe", pid): pid
        for pid in (
            *_C9200_PANELS, *_C9200L, *_C3850_PANELS, *_C3650, *_C9300L,
            *_C2960X, *_C2960X_LL, *_C2960XR, *_C2960S, *_C3750X_PANELS,
            *_C9500_PANELS,
        )
    },
    # Aruba CX 6300, 6200, 6100 and 6000: the part number is the model
    # key.
    **{
        (_X, part): part
        for part in (
            *_CX6300_PARTS, *_CX6200_PARTS, *_CX6100_PARTS, *_CX6100_12_PARTS,
            *_CX6000_PARTS,
        )
    },
    # Arista: the name a switch prints on its `! device:` line is the
    # model key.
    **{(_E, model): model for model in _EOS_PANELS},
    # Cisco Nexus: the product ID is the model key.
    **{(_N, model): model for model in _NXOS_PANELS},
    # Juniper: the model's name is its key, and its first part number is
    # that name or, where every part carries a suffix, the first of them.
    **{(_J, _JUNOS_FIRST_PART.get(model, model)): model for model in _JUNOS_PANELS},
    # Dell: the name a switch prints as its System Type is the model key.
    **{(_D, model): model for model in _OS10_PANELS},
    # Cisco IOS XR: the first part number is the model key.
    **{(_XR, model): model for model in _XR_PANELS},
    # MikroTik: the name RouterOS prints on its `# model =` line is the
    # model key.
    **{(_MT, model): model for model in _MT_PANELS},
    # FortiGate: the model's name, as Fortinet prints it, is its key.
    **{(_FG, model): model for model in _FG_PORT_LISTS},
}

#: Parts graded ``inferred``, as ``family key / kind / name``.  Every
#: other graded part is ``vendor-doc``.  A part that is lowered to
#: ``inferred``, or raised out of it, changes this set in the same
#: review.
KNOWN_INFERRED_PARTS: set[str] = {
    # Twelve Multigigabit ports, which Cisco's "41-48" for a 48-port
    # switch cannot hold; 37-48 is read from the TenGigabitEthernet
    # range of the command reference.
    "cisco_iosxe/C9200L / panel / C9200L-48PXG-4X",
    # Twelve Multigigabit ports that Cisco numbers nowhere; 37-48 is read
    # from the command reference's TenGigabitEthernet range and the
    # configuration guide's example of port 37.
    "cisco_iosxe/C3850 / panel / WS-C3850-12X48U",
    # Two 1G slots on the left, two 1G/10G on the right, and no name
    # for any of the four in a Cisco document read.
    "cisco_iosxe/C3850 / module / C3850-NM-2-10G",
    # Two 1G and two 10G uplinks that Cisco labels G1-G4, the two on the
    # right also TE3 and TE4, and names in no interface list.
    *(
        f"cisco_iosxe/C3650 / panel / {pid}"
        for pid in (
            "WS-C3650-24TD", "WS-C3650-48TD", "WS-C3650-24PD",
            "WS-C3650-48PD", "WS-C3650-48FD", "WS-C3650-24PDM",
        )
    ),
    # Twelve Multigigabit ports that Cisco numbers nowhere; 37-48 is read
    # from the command reference's TenGigabitEthernet range and the
    # configuration guide's examples of ports 37 and 43.
    "cisco_iosxe/C3650 / panel / WS-C3650-12X48UQ",
    "cisco_iosxe/C3650 / panel / WS-C3650-12X48UR",
    # Multigigabit ports that Cisco numbers nowhere (and that the
    # configuration guide says a C9300L does not have), taken as the
    # last ports of the panel; and the C9300LM's four 25G uplinks, where
    # the command reference numbers TwentyFiveGigE ports 1 to 2 only.
    *(
        f"cisco_iosxe/C9300L / panel / {pid}"
        for pid in (
            "C9300L-24UXG-4X", "C9300L-24UXG-2Q", "C9300L-48UXG-4X", "C9300L-48UXG-2Q",
            "C9300LM-48T-4Y", "C9300LM-24U-4Y", "C9300LM-48U-4Y", "C9300LM-48UX-4Y",
        )
    ),
    # The ports of a C9300X's own panel, which no Cisco document read
    # names: the command reference names no C9300X, and its ranges hold
    # neither a TwentyFiveGigE port of module 0 nor ports 25-36.
    *(
        f"cisco_iosxe/C9300 / panel / {pid}"
        for pid in ("C9300X-12Y", "C9300X-24Y", "C9300X-24HX", "C9300X-48HX", "C9300X-48TX")
    ),
    # A 2960-X's or 2960-XR's two SFP+ uplinks, which no sentence of
    # its configuration guides numbers, and which their examples name
    # on module 0 in one release and on module 1 in the next.
    *(f"cisco_iosxe/C2960X / panel / {pid}" for pid in _C2960X if "D-" in pid),
    *(f"cisco_iosxe/C2960XR / panel / {pid}" for pid in _C2960XR if "D-" in pid),
    # A 2960-S's two SFP+ uplinks, which its configuration guide names
    # nowhere; its hardware guide labels the slots 1 and 2.
    *(f"cisco_iosxe/C2960S / panel / {pid}" for pid in _C2960S if "D-" in pid),
    # A 2960-X LAN Lite switch's names: the interface chapters of the
    # 2960-X guides give only names with a switch number and say
    # nothing of LAN Lite, and the 2960-S guide names a port of a LAN
    # Lite 2960-S with none.
    "cisco_iosxe/C2960X-LL / mode naming / standalone",
    # A 3750-X module's ports that no Cisco document read names (the
    # C3KX-NM-1G's four, the C3KX-NM-10GT's two), and the SFP downlinks
    # of the 12S and 24S, which its guides number nowhere.
    "cisco_iosxe/C3750X / module / C3KX-NM-1G",
    "cisco_iosxe/C3750X / module / C3KX-NM-10GT",
    "cisco_iosxe/C3750X / panel / WS-C3750X-12S",
    "cisco_iosxe/C3750X / panel / WS-C3750X-24S",
    # A 9500's 10G ports that no page read names: the front panel of a
    # C9500-16X or -40X, and a C9500-NM-8X.  Their configuration guide
    # gives a 10G port of module 0 or 1 the type TenGigabitEthernet only
    # as a breakout port.
    "cisco_iosxe/C9500 / panel / C9500-16X",
    "cisco_iosxe/C9500 / panel / C9500-40X",
    "cisco_iosxe/C9500 / module / C9500-NM-8X",
    # An Aruba CX 6300's or 6200's RJ45 ports: HPE numbers the four
    # uplinks after them, and no text read numbers the RJ45 ports
    # themselves.  A JL658A's SFP+ ports are numbered (1-24).
    *(f"aruba_aoscx/6300 / panel / {part}" for part in _CX6300_PARTS if part != "JL658A"),
    *(f"aruba_aoscx/6200 / panel / {part}" for part in _CX6200_PARTS),
    # A CX 6000 of revision A, and the R9Y03A: HPE photographs only the
    # B revision (R9Y03B), which its installation guide describes under
    # the same label.
    *(
        f"aruba_aoscx/6000 / panel / {part}"
        for part in ("R8N85A", "R8N86A", "R9Y03A", "R8N87A", "R8N88A", "R8N89A")
    ),
    # An Arista 7050SX3-48C8's ports, numbered only by a quick start
    # guide figure that is the 7050SX3-48YC8's drawing.
    "arista_eos/7050X3 / panel / DCS-7050SX3-48C8",
    # A 7050QX-32's ports 25-32, which run at 40G only: no Arista text
    # read names such a port, and two public running-configs print
    # them with no lane.
    "arista_eos/7050X / panel / DCS-7050QX-32",
    # A Nexus 9300 whose ports Cisco numbers in a figure, or in no text
    # read: the counts are its data sheet's, and the numbers follow the
    # slot/port rule from 1/1, the uplinks after the access ports (on a
    # GX2 or a 9332C, 9364C or 9332D-H2R the two SFP+ ports after the
    # uplinks, as on the 9364D-GX2A and 9364C-H1, whose guides number
    # them).
    "cisco_nxos/9300-EX / panel / N9K-C93180YC-EX",
    "cisco_nxos/9300-EX / panel / N9K-C93108TC-EX",
    *(
        f"cisco_nxos/9300-FX / panel / {model}"
        for model in (
            "N9K-C93180YC-FX", "N9K-C93108TC-FX", "N9K-C9348GC-FXP",
            "N9K-C9348GC-FXP-B1",
        )
    ),
    "cisco_nxos/9300-FX2 / panel / N9K-C93240YC-FX2",
    "cisco_nxos/9300-FX2 / panel / N9K-C93216TC-FX2",
    "cisco_nxos/9300-FX3 / panel / N9K-C93108TC-FX3",
    "cisco_nxos/9300-FX3 / panel / N9K-C9348GC-FX3",
    "cisco_nxos/9300-FX3 / panel / N9K-C9348GC-FX3PH",
    "cisco_nxos/9300-GX2 / panel / N9K-C9348D-GX2A",
    "cisco_nxos/9300-GX2 / panel / N9K-C9332D-GX2B",
    "cisco_nxos/9300-GX2 / panel / N9K-C9332D-GX2B-M",
    "cisco_nxos/9332C-9364C / panel / N9K-C9332C",
    "cisco_nxos/9332C-9364C / panel / N9K-C9364C",
    "cisco_nxos/9300-H / panel / N9K-C9332D-H2R",
    *(
        f"cisco_nxos/9300 / panel / {model}"
        for model in (
            "N9K-C9372PX-E", "N9K-C9372TX", "N9K-C9372TX-E", "N9K-C93120TX",
            "N9K-C9396PX", "N9K-C9396TX",
        )
    ),
    "cisco_nxos/93128TX / panel / N9K-C93128TX",
    # A first-generation uplink module whose `2/` prefix Cisco prints
    # for the 12-port module only, and the CFP2 module, whose port
    # numbers no text read gives.
    "cisco_nxos/9300 / module / N9K-M6PQ",
    "cisco_nxos/9300 / module / N9K-M6PQ-E",
    "cisco_nxos/9300 / module / N9K-M4PC-CFP2",
    "cisco_nxos/93128TX / module / N9K-M6PQ",
    "cisco_nxos/93128TX / module / N9K-M6PQ-E",
    # An EX2300's uplink names are Juniper's, and its access-port names
    # are printed for the EX2300-24P alone; and the EX2300's, EX3400's
    # and EX4300's me0 rests on Juniper's generic page for switches.
    *(
        f"juniper_junos/EX2300 / panel / {model}"
        for model in _JUNOS_PANELS
        if model.startswith("EX2300-") and model != "EX2300-24P"
    ),
    "juniper_junos/EX2300 / deployment port / me0",
    "juniper_junos/EX3400 / deployment port / me0",
    "juniper_junos/EX4300 / deployment port / me0",
    # Modules whose port names Juniper prints nowhere.
    "juniper_junos/EX4300 / module / EX-UM-2QSFP",
    "juniper_junos/EX4300 / module / EX-UM-8X8SFP",
    "juniper_junos/EX4300 / module / EX-UM-2QSFP-MR",
    "juniper_junos/EX4600 / module / QFX-EM-4Q",
    "juniper_junos/EX4600 / module / EX4600-EM-8F",
    # Two EX4400 models of Junos 24.2R1-S1, whose port names Juniper
    # prints nowhere.
    "juniper_junos/EX4400 / panel / EX4400-48XP",
    "juniper_junos/EX4400 / panel / EX4400-48MXP",
    # The EX4650's other management port, which its guide never names.
    "juniper_junos/EX4650 / deployment port / em1",
    # Dell switches whose names no Dell text read establishes: their
    # port numbers, or that a port is named whole, are inferred, and
    # each caveat says which.
    "dell_os10/S5200 / panel / S5212F-ON",
    "dell_os10/S5200 / panel / S5224F-ON",
    "dell_os10/S5200 / panel / S5296F-ON",
    "dell_os10/Z9 / panel / Z9332F-ON",
    "dell_os10/Z9 / panel / Z9432F-ON",
    "dell_os10/S4100 / panel / S4148T-ON",
    "dell_os10/S4100 / panel / S4128F-ON",
    "dell_os10/S4100 / panel / S4128T-ON",
    "dell_os10/S4100 / panel / S4112F-ON",
    "dell_os10/S4100 / panel / S4112T-ON",
    "dell_os10/S4048 / panel / S4048-ON",
    "dell_os10/S4048 / panel / S4048T-ON",
    "dell_os10/S3048-S3248T / panel / S3048-ON",
    "dell_os10/S3048-S3248T / panel / S3248T-ON",
    "dell_os10/N3200 / panel / N3248TE-ON",
    # IOS XR: a panel whose ports Cisco numbers and gives no interface
    # type, or types only in configurations that state no model; and
    # a management port that no text read names for the family.
    "cisco_iosxr/NCS540 / panel / N540X-12Z16G-SYS-A",
    "cisco_iosxr/NCS540 / panel / N540X-16Z8Q2C-D",
    "cisco_iosxr/NCS540 / deployment port / MgmtEth0/RP0/CPU0/0",
    "cisco_iosxr/NCS540-small-density / panel / N540X-4Z14G2Q-A",
    "cisco_iosxr/NCS540-small-density / deployment port / MgmtEth0/RP0/CPU0/0",
    "cisco_iosxr/NCS540-large-density / panel / N540-24Q2C2DD-SYS",
    "cisco_iosxr/NCS540-large-density / deployment port / MgmtEth0/RP0/CPU0/0",
    "cisco_iosxr/NCS5500 / panel / NCS-5501-SE",
    "cisco_iosxr/NCS5500 / panel / NCS-55A1-36H-S",
    "cisco_iosxr/8200 / panel / 8201-SYS",
    # RouterOS: a panel whose 10/100 port no MikroTik text read calls a
    # management port, and the CRS326-24G-2S+, whose second SFP+ port
    # MikroTik's table and the exports of the model name differently.
    "mikrotik_routeros/CRS3xx / panel / CRS326-24G-2S+",
    "mikrotik_routeros/CRS3xx / panel / CRS326-24S+2Q+",
    "mikrotik_routeros/CRS3xx / panel / CRS354-48G-4S+2Q+",
    "mikrotik_routeros/CRS3xx / panel / CRS354-48P-4S+2Q+",
    "mikrotik_routeros/CRS5xx / panel / CRS510-8XS-2XQ",
    "mikrotik_routeros/CRS5xx / panel / CRS518-16XS-2XQ",
    # A 2920's names, standalone and stacked: no HPE document that prints
    # them was read, and they rest on the AOS-S rule HPE documents for
    # the 2930M and on public 2920 output.  The committed standalone
    # J9729A retires that for its own deployment only.
    "aruba_aoss/2920 / mode naming / standalone",
    "aruba_aoss/2920 / mode naming / stacked",
    # The JL070A: the installation guide numbers the dual-personality
    # ports of the 2530-8 and 2530-8-PoE+, and lists the JL070A only
    # among the switches it covers.
    "aruba_aoss/2530 / panel / 2530-8-PoEP-Internal-PS",
    # A 2540's names: HPE's installation guide prints the port NUMBERS
    # on its faceplate drawings, and no HPE document that prints the
    # names was read.
    "aruba_aoss/2540 / mode naming / standalone",
}


def _graded_parts() -> dict[str, str]:
    parts: dict[str, str] = {}
    for family in REGISTRY.families.values():
        for name, mode in family.modes.items():
            parts[f"{family.key} / mode naming / {name}"] = mode.naming.grade
            if mode.bay_naming is not None:
                parts[f"{family.key} / mode bay naming / {name}"] = mode.bay_naming.grade
        for sku, module in family.modules.items():
            parts[f"{family.key} / module / {sku}"] = module.inventory.grade
        for key, model in family.models.items():
            parts[f"{family.key} / panel / {key}"] = model.panel.grade
        for port in family.deployment_ports:
            parts[f"{family.key} / deployment port / {port.name}"] = port.naming.grade
    return parts


class TestPinnedIdentityAndGrades:
    def test_every_part_number_is_the_model_it_should_be(self) -> None:
        for (vendor, sku), key in EXPECTED_PART_NUMBERS.items():
            hit = REGISTRY.resolve(vendor, sku)
            assert hit is not None and hit[1].model == key, (sku, key)
            assert hit[1].skus[0] == sku, (sku, hit[1].skus)

    def test_every_shipped_model_is_in_the_table(self) -> None:
        shipped = {
            (family.vendor, model.skus[0]): model.model
            for family, model in _every_model()
        }
        assert shipped == EXPECTED_PART_NUMBERS

    def test_the_grades_are_the_ones_we_expect(self) -> None:
        parts = _graded_parts()
        assert set(parts.values()) <= {"vendor-doc", "inferred"}
        assert {name for name, grade in parts.items() if grade == "inferred"} == (
            KNOWN_INFERRED_PARTS
        )


class TestAruba2930MPowerAndModules:
    FAMILY = REGISTRY.families["aruba_aoss/2930M"]

    def test_poe_models(self) -> None:
        """Every fixed port of a PoE chassis is powered and none of a
        non-PoE one is.  A JL322A that lost its flag would raise a
        "lands on a port without PoE" warning for every PoE source port
        moved onto it."""
        for model in self.FAMILY.models.values():
            assert {g.poe for g in model.ports} == {"PoE" in model.display_name}, (
                model.display_name
            )

    @pytest.mark.parametrize(
        ("sku", "count", "speed", "cage"),
        [
            ("JL083A", 4, "10gig", "sfp+"),
            ("JL078A", 1, "40gig", "qsfp+"),
            ("JL081A", 4, "10gig", "rj45"),
        ],
    )
    def test_what_each_module_contributes(
        self, sku: str, count: int, speed: str, cage: str,
    ) -> None:
        ports = [
            p for p in _compile(
                "aruba_aoss", "stacked", {"model": "JL322A", "modules": {"A": sku}},
            ).ports
            if p.module == sku
        ]
        assert len(ports) == count
        assert {(p.role, p.speed, p.cage) for p in ports} == {("uplink", speed, cage)}

    def test_the_smart_rate_modules_power_is_said_to_be_unmodelled(self) -> None:
        """The JL081A supplies PoE+ in a PoE chassis and none in a
        JL319A or JL321A.  A port has one ``poe`` flag and the module
        one definition, so the ports are listed without PoE -- and the
        inventory has to say that the flag is not to be relied on."""
        inventory = _compile(
            "aruba_aoss", "stacked", {"model": "JL322A", "modules": {"A": "JL081A"}},
        )
        uplinks = [p for p in inventory.ports if p.role == "uplink"]
        assert {p.poe for p in uplinks} == {False}
        assert {p.notes for p in uplinks} == {"HPE Smart Rate; PoE+ depends on the chassis"}
        assert any(c.startswith("JL081A: its ports supply PoE+") for c in inventory.caveats)
        other = _compile(
            "aruba_aoss", "stacked", {"model": "JL322A", "modules": {"A": "JL083A"}},
        )
        assert not any(c.startswith("JL081A") for c in other.caveats)

    @pytest.mark.parametrize(
        "sku", ["JL319A", "JL320A", "JL321A", "JL322A", "JL323A", "R0M67A"],
    )
    def test_positions_read_from_photographs_are_said_to_be(self, sku: str) -> None:
        """Where the dual-personality and Smart Rate ports sit within
        the numbering is not in an HPE document; each model that
        depends on it says so, the captured one included -- a capture
        proves the names, not the cage behind each."""
        inventory = _compile("aruba_aoss", "standalone", {"model": sku})
        assert any("read from product photographs" in c for c in inventory.caveats), sku

    @pytest.mark.parametrize("sku", ["JL324A", "R0M68A"])
    def test_a_uniform_panel_has_no_position_to_doubt(self, sku: str) -> None:
        inventory = _compile("aruba_aoss", "standalone", {"model": sku})
        assert not any("read from product photographs" in c for c in inventory.caveats)


class TestCiscoC9300:
    """A Catalyst 9300 name always carries the switch number, a panel of
    two speeds is two interface types numbered straight through, and a
    stack has one management interface."""

    FAMILY = REGISTRY.families["cisco_iosxe/C9300"]
    HIGHER_SCALE = REGISTRY.families["cisco_iosxe/C9300-higher-scale"]

    def test_the_models(self) -> None:
        assert sorted(self.FAMILY.models) == sorted([
            "C9300-24T", "C9300-48T", "C9300-24P", "C9300-48P",
            "C9300-24U", "C9300-48U", "C9300-24H", "C9300-48H",
            "C9300-24S", "C9300-48S", "C9300-24UX", "C9300-48UXM",
            "C9300-48UN",
            "C9300X-12Y", "C9300X-24Y", "C9300X-24HX", "C9300X-48HX", "C9300X-48TX",
        ])
        assert sorted(self.HIGHER_SCALE.models) == [
            "C9300-24UB", "C9300-24UXB", "C9300-48UB",
        ]

    def test_every_model_has_bay_1_taking_its_own_series_modules(self) -> None:
        """A C9300 takes the five C9300 modules; a C9300X the C9300X
        modules only (the hardware guide: "C9300X network modules are
        supported only on C9300X switches"), and the C9300X-NM-4C only
        on a C9300X-24Y, -48HX or -48TX (the data sheet)."""
        modules = ["C9300-NM-4G", "C9300-NM-4M", "C9300-NM-8X", "C9300-NM-2Q", "C9300-NM-2Y"]
        x_modules = ["C9300X-NM-8M", "C9300X-NM-8Y", "C9300X-NM-2C", "C9300X-NM-4C"]
        assert list(self.FAMILY.modules) == modules + x_modules
        assert list(self.HIGHER_SCALE.modules) == modules
        for family in (self.FAMILY, self.HIGHER_SCALE):
            for model in family.models.values():
                assert list(model.bays) == ["1"], model.model
                if not model.model.startswith("C9300X-"):
                    expected = modules
                elif model.model in {"C9300X-24Y", "C9300X-48HX", "C9300X-48TX"}:
                    expected = x_modules
                else:
                    expected = x_modules[:3]
                assert model.bays["1"].accepts == expected, model.model

    def test_stack_is_the_only_mode_and_the_default(self) -> None:
        for family in (self.FAMILY, self.HIGHER_SCALE):
            assert list(family.modes) == ["stack"]
            inventory = _compile("cisco_iosxe", None, {"model": next(iter(family.models))})
            assert (inventory.mode, inventory.mode_defaulted) == ("stack", True)

    def test_a_lone_switch_can_be_switch_3(self) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": "C9300-24T", "id": 3})
        assert inventory.names(role="access") == _run(1, 24, "GigabitEthernet3/0/")
        assert inventory.names(role="mgmt") == ["GigabitEthernet0/0"]

    def test_a_stack_holds_eight_members_and_mixes_models(self) -> None:
        eight = [{"model": "C9300-48P", "modules": {"1": "C9300-NM-8X"}}] * 4 + [
            {"model": "C9300-24UX"}
        ] * 4
        inventory = _compile("cisco_iosxe", "stack", *eight)
        assert inventory.member_count == 8
        assert inventory.names(member_rank=0)[-1] == "TenGigabitEthernet1/1/8"
        assert inventory.names(member_rank=7) == _run(1, 24, "TenGigabitEthernet8/0/")
        with pytest.raises(Exception, match="at most 8 members"):
            _compile("cisco_iosxe", "stack", *eight, {"model": "C9300-24T"})

    def test_one_management_port_for_the_whole_stack_after_every_member(self) -> None:
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "C9300-48P"}, {"model": "C9300-48P"},
            {"model": "C9300-48P"},
        )
        assert inventory.names(role="mgmt") == ["GigabitEthernet0/0"]
        last = inventory.ports[-1]
        assert (last.name, last.member_rank, last.member_id) == ("GigabitEthernet0/0", None, None)

    def test_a_higher_scale_model_stacks_only_with_its_own(self) -> None:
        """Data sheet: higher-scale SKUs "need to be stacked with other
        higher-scale models"."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": "C9300-48UB"}, {"model": "C9300-48P"})
        both = _compile("cisco_iosxe", "stack", {"model": "C9300-48UB"}, {"model": "C9300-24UXB"})
        assert both.names(member_rank=1)[0] == "TenGigabitEthernet2/0/1"

    def test_a_c9300x_stacks_with_a_c9300(self) -> None:
        """Data sheet: a C9300X "Stacks with C9300 SKUs at StackWise-480
        speeds"."""
        inventory = _compile(
            "cisco_iosxe", "stack",
            {"model": "C9300X-48HX", "modules": {"1": "C9300X-NM-2C"}},
            {"model": "C9300-48P", "modules": {"1": "C9300-NM-8X"}},
        )
        assert inventory.names(member_rank=0) == [
            *_run(1, 48, "TenGigabitEthernet1/0/"), "HundredGigE1/1/1", "HundredGigE1/1/2",
        ]
        assert inventory.names(member_rank=1)[-1] == "TenGigabitEthernet2/1/8"
        assert inventory.names(role="mgmt") == ["GigabitEthernet0/0"]

    @pytest.mark.parametrize("other", ["C9300-48UB", "C9300L-24P-4G"])
    def test_a_c9300x_stacks_with_neither_a_higher_scale_model_nor_a_c9300l(
        self, other: str,
    ) -> None:
        """Data sheet: a C9300X does not stack with a higher-scale
        model, and a C9300L stacks only with a C9300L or C9300LM."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": "C9300X-24Y"}, {"model": other})

    @pytest.mark.parametrize(
        ("model", "module"),
        [
            ("C9300X-48HX", "C9300-NM-8X"), ("C9300-48P", "C9300X-NM-8Y"),
            ("C9300X-12Y", "C9300X-NM-4C"), ("C9300X-24HX", "C9300X-NM-4C"),
        ],
    )
    def test_a_bay_refuses_a_module_of_the_other_series(self, model: str, module: str) -> None:
        with pytest.raises(Exception, match="does not take"):
            _compile("cisco_iosxe", "stack", {"model": model, "modules": {"1": module}})

    def test_the_nm_4c_is_where_the_data_sheet_says_and_the_guide_is_said(self) -> None:
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "C9300X-48TX", "modules": {"1": "C9300X-NM-4C"}},
        )
        uplinks = [p for p in inventory.ports if p.role == "uplink"]
        assert [p.name for p in uplinks] == _run(1, 4, "HundredGigE1/1/")
        assert {(p.speed, p.cage) for p in uplinks} == {("100gig", "qsfp28")}
        assert any("supported only on the C9300X-24Y" in c for c in inventory.caveats)

    @pytest.mark.parametrize("pid", ["C9300X-12Y", "C9300X-24Y", "C9300X-24HX", "C9300X-48HX", "C9300X-48TX"])
    def test_a_c9300x_panel_is_inferred_and_says_why(self, pid: str) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": pid})
        assert any(
            c.startswith(f"{pid}: no Cisco document read names") and "is inferred" in c
            for c in inventory.caveats
        ), pid

    def test_what_is_not_modelled_of_the_c9300x_is_said(self) -> None:
        assert REGISTRY.resolve("cisco_iosxe", "C9300X-48HXN") is None
        text = (FAMILIES_DIR / "cisco_iosxe_c9300.yaml").read_text(encoding="utf-8")
        assert "The C9300X-48HXN." in text
        caveat = self.FAMILY.modes["stack"].caveat
        assert "Whether a C9300X config does the same is not established" in caveat
        assert "license is not checked here" in caveat

    def test_the_48uxm_is_two_types_numbered_straight_through(self) -> None:
        ports = {p.name: p for p in _compile("cisco_iosxe", "stack", {"model": "C9300-48UXM"}).ports}
        assert ports["TwoGigabitEthernet1/0/36"].speed == "2.5gig"
        assert ports["TenGigabitEthernet1/0/37"].speed == "10gig"
        assert "TwoGigabitEthernet1/0/37" not in ports
        assert "TenGigabitEthernet1/0/1" not in ports
        assert not any(n.startswith("GigabitEthernet1/") for n in ports)

    def test_a_module_is_module_1_of_its_switch_and_its_ports_are_uplinks(self) -> None:
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "C9300-24P"},
            {"model": "C9300-24P", "modules": {"1": "C9300-NM-2Y"}},
        )
        uplinks = [p for p in inventory.ports if p.role == "uplink"]
        assert [p.name for p in uplinks] == ["TwentyFiveGigE2/1/1", "TwentyFiveGigE2/1/2"]
        assert {(p.module, p.speed, p.cage, p.member_rank) for p in uplinks} == {
            ("C9300-NM-2Y", "25gig", "sfp28", 1),
        }

    def test_poe_models(self) -> None:
        unpowered = {
            "C9300-24T", "C9300-48T", "C9300-24S", "C9300-48S",
            "C9300X-12Y", "C9300X-24Y", "C9300X-48TX",
        }
        for family in (self.FAMILY, self.HIGHER_SCALE):
            for model in family.models.values():
                assert {g.poe for g in model.ports} == {model.model not in unpowered}, model.model

    def test_the_swapped_hardware_guide_rows_are_said(self) -> None:
        """The hardware guide's Product Overview table gives the 48UN
        and the 48UXM each other's ports; the inventory says which
        source it follows."""
        for pid in ("C9300-48UN", "C9300-48UXM"):
            inventory = _compile("cisco_iosxe", "stack", {"model": pid})
            assert any("Product Overview table" in c for c in inventory.caveats), pid

    def test_a_model_nobody_has_seen_a_config_of_says_so(self) -> None:
        unseen = {
            "C9300-24S", "C9300-48S", "C9300-24UB", "C9300-48UB", "C9300-24UXB",
            "C9300X-12Y", "C9300X-24Y", "C9300X-24HX", "C9300X-48HX", "C9300X-48TX",
        }
        for family in (self.FAMILY, self.HIGHER_SCALE):
            for model in family.models.values():
                said = "no configuration of a" in (model.caveat or "")
                assert said == (model.model in unseen), model.model

    def test_unfitted_modules_names_are_said_not_to_be_ports(self) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": "C9300-48P", "modules": {"1": "C9300-NM-8X"}})
        assert "FortyGigabitEthernet1/1/1" not in inventory.names()
        assert any("fitted or not" in c for c in inventory.caveats)


class TestCiscoC9200:
    """A Catalyst 9200 is named as a C9300 is; Cisco stacks it with
    neither a C9200L nor the PB models, and a C9200L's fixed uplinks
    are module 1 of the switch."""

    FAMILY = REGISTRY.families["cisco_iosxe/C9200"]
    PB = REGISTRY.families["cisco_iosxe/C9200-PB"]
    FIXED = REGISTRY.families["cisco_iosxe/C9200L"]

    def test_the_models(self) -> None:
        assert sorted(self.FAMILY.models) == sorted([
            "C9200-24T", "C9200-48T", "C9200-24P", "C9200-48P", "C9200-48PL",
            "C9200-24PXG", "C9200-48PXG",
        ])
        assert sorted(self.PB.models) == ["C9200-24PB", "C9200-48PB"]
        assert sorted(self.FIXED.models) == sorted([
            "C9200L-24T-4G", "C9200L-48T-4G", "C9200L-24P-4G", "C9200L-48P-4G",
            "C9200L-48PL-4G", "C9200L-24T-4X", "C9200L-48T-4X", "C9200L-24P-4X",
            "C9200L-48P-4X", "C9200L-48PL-4X", "C9200L-24PXG-4X", "C9200L-48PXG-4X",
            "C9200L-24PXG-2Y", "C9200L-48PXG-2Y",
        ])

    def test_the_bay_takes_what_the_data_sheet_says(self) -> None:
        """Data sheet, Table 3: the NM-2Y only on a PXG, the NM-4G on
        anything but; the NM-2Q is not modelled, its ports being named
        by no Catalyst 9200 document."""
        for family in (self.FAMILY, self.PB):
            assert "C9200-NM-2Q" not in family.modules
            for model in family.models.values():
                expected = (
                    ["C9200-NM-4X", "C9200-NM-2Y"] if "PXG" in model.model
                    else ["C9200-NM-4G", "C9200-NM-4X"]
                )
                assert list(model.bays) == ["1"], model.model
                assert model.bays["1"].accepts == expected, model.model
        assert not self.FIXED.modules
        assert not any(model.bays for model in self.FIXED.models.values())

    def test_stack_is_the_only_mode_and_the_default(self) -> None:
        for family in (self.FAMILY, self.PB, self.FIXED):
            assert list(family.modes) == ["stack"]
            assert family.modes["stack"].member_ids == (1, 8)
            inventory = _compile("cisco_iosxe", None, {"model": next(iter(family.models))})
            assert (inventory.mode, inventory.mode_defaulted) == ("stack", True)

    @pytest.mark.parametrize(("one", "other"), [
        ("C9200-24PB", "C9200-24P"),
        ("C9200L-24P-4G", "C9200-24P"),
        ("C9200L-24P-4G", "C9200-48PB"),
        ("C9200L-24P-4X", "C9300-24P"),
    ])
    def test_the_stacks_cisco_does_not_build_are_refused(self, one: str, other: str) -> None:
        """Stacking and High Availability Configuration Guide (Catalyst
        9200): "Do not stack Cisco Catalyst 9200L Series Switches with
        Cisco Catalyst 9200 Series Switches"; the PB models "can only
        be stacked with each other"."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": one}, {"model": other})

    def test_the_pb_models_stack_with_each_other(self) -> None:
        both = _compile("cisco_iosxe", "stack", {"model": "C9200-24PB"}, {"model": "C9200-48PB"})
        assert both.names(member_rank=1)[0] == "GigabitEthernet2/0/1"

    def test_a_fixed_uplink_is_module_1_and_an_uplink(self) -> None:
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "C9200L-24P-4G"}, {"model": "C9200L-48PXG-2Y", "id": 3},
        )
        uplinks = [(p.name, p.slot, p.module, p.speed, p.cage) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            *((f"GigabitEthernet1/1/{n}", "1", "", "gig", "sfp") for n in range(1, 5)),
            ("TwentyFiveGigE3/1/1", "1", "", "25gig", "sfp28"),
            ("TwentyFiveGigE3/1/2", "1", "", "25gig", "sfp28"),
        ]
        assert inventory.names(role="mgmt") == ["GigabitEthernet0/0"]

    @pytest.mark.parametrize(("pid", "last_gig", "first_ten"), [
        ("C9200-24PXG", 16, 17), ("C9200-48PXG", 40, 41),
        ("C9200L-24PXG-4X", 16, 17), ("C9200L-24PXG-2Y", 16, 17),
        ("C9200L-48PXG-2Y", 40, 41), ("C9200L-48PXG-4X", 36, 37),
    ])
    def test_a_pxg_panel_is_two_types_numbered_straight_through(
        self, pid: str, last_gig: int, first_ten: int,
    ) -> None:
        ports = {p.name: p for p in _compile("cisco_iosxe", "stack", {"model": pid}).ports}
        assert ports[f"GigabitEthernet1/0/{last_gig}"].speed == "gig"
        assert ports[f"TenGigabitEthernet1/0/{first_ten}"].speed == "10gig"
        assert ports[f"TenGigabitEthernet1/0/{first_ten}"].notes == "Multigigabit"
        assert f"GigabitEthernet1/0/{first_ten}" not in ports
        assert f"TenGigabitEthernet1/0/{last_gig}" not in ports

    def test_the_inferred_multigigabit_range_is_said(self) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": "C9200L-48PXG-4X"})
        assert any("37-48 is inferred" in c for c in inventory.caveats)
        assert {p.evidence for p in inventory.ports if p.member_rank is not None} == {"inferred"}
        other = _compile("cisco_iosxe", "stack", {"model": "C9200L-48PXG-2Y"})
        assert not any("inferred" in c for c in other.caveats)

    def test_poe_models(self) -> None:
        for family in (self.FAMILY, self.PB, self.FIXED):
            for model in family.models.values():
                panel = [g for g in model.ports if g.role == "access"]
                powered = "-24T" not in model.model and "-48T" not in model.model
                assert {g.poe for g in panel} == {powered}, model.model
                assert not any(g.poe for g in model.ports if g.role == "uplink"), model.model

    def test_no_configuration_was_seen_and_that_is_said(self) -> None:
        for family in (self.FAMILY, self.PB, self.FIXED):
            assert "No configuration of a Catalyst 9200" in family.modes["stack"].caveat, family.key


class TestCiscoC3850:
    """A Catalyst 3850 is named as a C9300 is, in a stack of up to nine;
    two of its parts are inferred and say so, and what no document read
    names is not modelled."""

    FAMILY = REGISTRY.families["cisco_iosxe/C3850"]

    def test_the_models(self) -> None:
        assert sorted(self.FAMILY.models) == sorted(_C3850_PANELS)
        assert "WS-C3850-48XS" not in self.FAMILY.models

    def test_the_bay_takes_what_the_data_sheet_says(self) -> None:
        """Data sheet, Table 2, less the C3850-NM-2-40G, whose ports no
        Catalyst 3850 document read names."""
        assert sorted(self.FAMILY.modules) == sorted([
            "C3850-NM-4-1G", "C3850-NM-2-10G", "C3850-NM-4-10G", "C3850-NM-8-10G",
        ])
        for key, model in self.FAMILY.models.items():
            assert list(model.bays) == ["1"], key
            assert model.bays["1"].accepts == [
                fitted[0][1] for fitted in _C3850_TAKES[key] if fitted
            ], key

    def test_a_stack_of_nine(self) -> None:
        assert list(self.FAMILY.modes) == ["stack"]
        assert self.FAMILY.modes["stack"].member_ids == (1, 9)
        inventory = _compile("cisco_iosxe", None, {"model": "WS-C3850-24P", "id": 9})
        assert (inventory.mode, inventory.mode_defaulted) == ("stack", True)
        assert inventory.names()[0] == "GigabitEthernet9/0/1"
        with pytest.raises(Exception, match="outside 1-9"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C3850-24P", "id": 10})

    def test_what_is_not_checked_is_said(self) -> None:
        caveat = self.FAMILY.modes["stack"].caveat
        assert "maximum of 8 switches" in caveat and "not checked here" in caveat
        assert "No configuration of a Catalyst 3850 was seen" in caveat

    @pytest.mark.parametrize("other", ["C9300-24P", "C9200-24P", "C9200L-24P-4G"])
    def test_a_3850_stacks_with_no_catalyst_9000(self, other: str) -> None:
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C3850-24P"}, {"model": other})

    def test_the_nm_2_10g_is_two_types_and_inferred(self) -> None:
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "WS-C3850-48P", "modules": {"1": "C3850-NM-2-10G"}},
        )
        uplinks = [(p.name, p.speed, p.cage, p.evidence) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            ("GigabitEthernet1/1/1", "gig", "sfp", "inferred"),
            ("GigabitEthernet1/1/2", "gig", "sfp", "inferred"),
            ("TenGigabitEthernet1/1/3", "10gig", "sfp+", "inferred"),
            ("TenGigabitEthernet1/1/4", "10gig", "sfp+", "inferred"),
        ]
        assert any("is inferred" in c and "C3850-NM-2-10G" in c for c in inventory.caveats)
        assert {p.evidence for p in inventory.ports if p.role == "access"} == {"vendor-doc"}

    def test_the_12x48u_panel_is_inferred_and_says_so(self) -> None:
        ports = {p.name: p for p in _compile("cisco_iosxe", "stack", {"model": "WS-C3850-12X48U"}).ports}
        assert ports["GigabitEthernet1/0/36"].speed == "gig"
        assert ports["TenGigabitEthernet1/0/37"].speed == "10gig"
        assert ports["TenGigabitEthernet1/0/37"].notes == "Multigigabit"
        assert {p.evidence for p in ports.values() if p.member_rank is not None} == {"inferred"}
        other = _compile("cisco_iosxe", "stack", {"model": "WS-C3850-24XU"})
        assert {p.evidence for p in other.ports} == {"vendor-doc"}
        assert not any("inferred" in c for c in other.caveats)

    def test_poe_models(self) -> None:
        for key, model in self.FAMILY.models.items():
            powered = key.endswith(("P", "F", "U"))
            assert {g.poe for g in model.ports} == {powered}, key
        for module in self.FAMILY.modules.values():
            assert not any(g.poe for g in module.ports)


#: The 3650 models the family leaves out, each for a reason its YAML
#: gives.
_C3650_NOT_MODELLED = (
    "WS-C3650-8X24PD", "WS-C3650-8X24UQ", "WS-C3650-12X48FD", "WS-C3650-12X48UZ",
)
_C3650_TWO_AND_TWO_MODELS = (
    "WS-C3650-24TD", "WS-C3650-48TD", "WS-C3650-24PD",
    "WS-C3650-48PD", "WS-C3650-48FD", "WS-C3650-24PDM",
)


class TestCiscoC3650:
    """A Catalyst 3650 has fixed uplinks, module 1 of the switch, in a
    stack of up to nine; what is inferred says so, and a model whose
    ports no document read places is not modelled."""

    FAMILY = REGISTRY.families["cisco_iosxe/C3650"]

    def test_the_models(self) -> None:
        assert sorted(self.FAMILY.models) == sorted(_C3650)
        text = (FAMILIES_DIR / "cisco_iosxe_c3650.yaml").read_text(encoding="utf-8")
        for left_out in _C3650_NOT_MODELLED:
            assert left_out not in self.FAMILY.models
            assert left_out in text, left_out

    def test_no_bay_and_no_module(self) -> None:
        assert not self.FAMILY.modules
        assert not any(model.bays for model in self.FAMILY.models.values())

    def test_a_stack_of_nine(self) -> None:
        assert list(self.FAMILY.modes) == ["stack"]
        assert self.FAMILY.modes["stack"].member_ids == (1, 9)
        inventory = _compile("cisco_iosxe", None, {"model": "WS-C3650-48PS", "id": 9})
        assert (inventory.mode, inventory.mode_defaulted) == ("stack", True)
        assert inventory.names()[0] == "GigabitEthernet9/0/1"
        with pytest.raises(Exception, match="outside 1-9"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C3650-48PS", "id": 10})

    @pytest.mark.parametrize("other", ["WS-C3850-48P", "C9300-24P", "C9200L-24P-4G"])
    def test_a_3650_stacks_with_neither_a_3850_nor_a_catalyst_9000(self, other: str) -> None:
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C3650-24PS"}, {"model": other})

    def test_a_fixed_uplink_is_module_1_and_an_uplink(self) -> None:
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "WS-C3650-24PS"}, {"model": "WS-C3650-48PQ", "id": 2},
        )
        uplinks = [(p.name, p.slot, p.module, p.speed, p.cage) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            *((f"GigabitEthernet1/1/{n}", "1", "", "gig", "sfp") for n in range(1, 5)),
            *((f"TenGigabitEthernet2/1/{n}", "1", "", "10gig", "sfp+") for n in range(1, 5)),
        ]
        assert inventory.names(role="mgmt") == ["GigabitEthernet0/0"]
        assert {p.evidence for p in inventory.ports} == {"vendor-doc"}
        assert not any("inferred" in c for c in inventory.caveats)

    @pytest.mark.parametrize("pid", _C3650_TWO_AND_TWO_MODELS)
    def test_two_and_two_uplinks_are_inferred_and_say_so(self, pid: str) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": pid})
        uplinks = [(p.name, p.speed, p.cage) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            ("GigabitEthernet1/1/1", "gig", "sfp"),
            ("GigabitEthernet1/1/2", "gig", "sfp"),
            ("TenGigabitEthernet1/1/3", "10gig", "sfp+"),
            ("TenGigabitEthernet1/1/4", "10gig", "sfp+"),
        ]
        assert {p.evidence for p in inventory.ports if p.member_rank is not None} == {"inferred"}
        assert any(c.startswith(f"{pid}: ") and "is inferred" in c for c in inventory.caveats)

    @pytest.mark.parametrize("pid", ["WS-C3650-12X48UQ", "WS-C3650-12X48UR"])
    def test_the_multigigabit_range_is_inferred_and_said(self, pid: str) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": pid})
        ports = {p.name: p for p in inventory.ports}
        assert ports["GigabitEthernet1/0/36"].speed == "gig"
        assert ports["TenGigabitEthernet1/0/37"].speed == "10gig"
        assert ports["TenGigabitEthernet1/0/37"].notes == "Multigigabit"
        assert "GigabitEthernet1/0/37" not in ports
        assert {p.evidence for p in ports.values() if p.member_rank is not None} == {"inferred"}
        assert any("37-48 is inferred" in c for c in inventory.caveats)

    def test_what_is_not_checked_is_said(self) -> None:
        caveat = self.FAMILY.modes["stack"].caveat
        assert "LAN Base" in caveat and "not checked here" in caveat
        assert "No configuration of a Catalyst 3650 was seen" in caveat

    def test_poe_models(self) -> None:
        for key, model in self.FAMILY.models.items():
            powered = re.search(r"\d[PFU][SDQR]M?$", key) is not None
            assert {g.poe for g in model.ports if g.role == "access"} == {powered}, key
            assert not any(g.poe for g in model.ports if g.role == "uplink"), key


_C2960X_FAMILIES = (
    ("cisco_iosxe/C2960X", "stack"),
    ("cisco_iosxe/C2960X-LL", "standalone"),
    ("cisco_iosxe/C2960XR", "stack"),
)
_C2960X_INFERRED = tuple(pid for pid in (*_C2960X, *_C2960XR) if "D-" in pid)


class TestCiscoC2960X:
    """A Catalyst 2960-X or 2960-XR has fixed uplinks, module 0 of the
    switch, and one management port, FastEthernet0.  A LAN Base 2960-X
    and a 2960-XR stack eight each and not together, a LAN Lite switch
    does not stack, what is inferred says so, and a model whose ports
    no document read places is not modelled."""

    BASE = REGISTRY.families["cisco_iosxe/C2960X"]
    LITE = REGISTRY.families["cisco_iosxe/C2960X-LL"]
    XR = REGISTRY.families["cisco_iosxe/C2960XR"]

    def test_the_models(self) -> None:
        assert sorted(self.BASE.models) == sorted(_C2960X)
        assert sorted(self.LITE.models) == sorted(_C2960X_LL)
        assert sorted(self.XR.models) == sorted(_C2960XR)

    def test_the_24psq_is_not_modelled_and_said(self) -> None:
        text = (FAMILIES_DIR / "cisco_iosxe_c2960x.yaml").read_text(encoding="utf-8")
        assert "WS-C2960X-24PSQ-L" in text
        assert REGISTRY.resolve("cisco_iosxe", "WS-C2960X-24PSQ-L") is None

    def test_no_bay_and_no_module(self) -> None:
        for family in (self.BASE, self.LITE, self.XR):
            assert not family.modules, family.key
            assert not any(model.bays for model in family.models.values()), family.key

    @pytest.mark.parametrize("pid", ["WS-C2960X-48TS-L", "WS-C2960XR-24TD-I"])
    def test_a_stack_of_eight(self, pid: str) -> None:
        family = REGISTRY.resolve("cisco_iosxe", pid)[0]
        assert list(family.modes) == ["stack"]
        assert family.modes["stack"].member_ids == (1, 8)
        inventory = _compile("cisco_iosxe", None, {"model": pid, "id": 8})
        assert (inventory.mode, inventory.mode_defaulted) == ("stack", True)
        assert inventory.names()[0] == "GigabitEthernet8/0/1"
        with pytest.raises(Exception, match="outside 1-8"):
            _compile("cisco_iosxe", "stack", {"model": pid, "id": 9})

    def test_a_lan_lite_switch_is_alone_and_number_1(self) -> None:
        """FAQ: the LAN Lite models do not stack."""
        assert list(self.LITE.modes) == ["standalone"]
        assert self.LITE.modes["standalone"].member_ids == (1, 1)
        inventory = _compile("cisco_iosxe", None, {"model": "WS-C2960X-24TS-LL"})
        assert (inventory.mode, inventory.mode_defaulted) == ("standalone", True)
        assert inventory.names()[0] == "GigabitEthernet1/0/1"
        with pytest.raises(Exception, match="outside 1-1"):
            _compile("cisco_iosxe", None, {"model": "WS-C2960X-24TS-LL", "id": 2})
        with pytest.raises(Exception, match="allows at most 1 members"):
            _compile(
                "cisco_iosxe", None,
                {"model": "WS-C2960X-24TS-LL"}, {"model": "WS-C2960X-48TS-LL", "id": 2},
            )
        with pytest.raises(Exception, match="has no mode 'stack'"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C2960X-24TS-LL"})

    @pytest.mark.parametrize(("first", "other"), [
        ("WS-C2960X-48TS-L", "WS-C2960XR-48TS-I"),
        ("WS-C2960XR-48TS-I", "WS-C2960X-24TS-L"),
        ("WS-C2960X-48TS-L", "WS-C2960X-48TS-LL"),
        ("WS-C2960X-48TS-L", "WS-C3650-24PS"),
        ("WS-C2960XR-48TS-I", "C9200L-24P-4G"),
    ])
    def test_the_stacks_cisco_does_not_build_are_refused(self, first: str, other: str) -> None:
        """FAQ: a 2960-X and a 2960-XR "can't be stacked together"."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": first}, {"model": other, "id": 2})

    def test_a_fixed_uplink_is_module_0_and_an_uplink(self) -> None:
        inventory = _compile(
            "cisco_iosxe", "stack",
            {"model": "WS-C2960X-48FPD-L"}, {"model": "WS-C2960X-24TS-L", "id": 2},
        )
        uplinks = [(p.name, p.slot, p.speed, p.cage) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            ("TenGigabitEthernet1/0/1", "0", "10gig", "sfp+"),
            ("TenGigabitEthernet1/0/2", "0", "10gig", "sfp+"),
            *((f"GigabitEthernet2/0/{n}", "", "gig", "sfp") for n in range(25, 29)),
        ]
        assert inventory.names(role="mgmt") == ["FastEthernet0"]

    @pytest.mark.parametrize("pid", _C2960X_INFERRED)
    def test_what_is_inferred_says_so(self, pid: str) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": pid})
        assert {p.evidence for p in inventory.ports if p.member_rank is not None} == {"inferred"}
        caveat = next(c for c in inventory.caveats if c.startswith(f"{pid}: "))
        assert "is inferred" in caveat
        assert "tengigabitethernet1/1/1 - 2" in caveat

    def test_what_is_not_inferred_says_nothing_of_it(self) -> None:
        for key, mode in _C2960X_FAMILIES:
            if key == self.LITE.key:
                continue
            for pid in REGISTRY.families[key].models:
                if pid in _C2960X_INFERRED:
                    continue
                inventory = _compile("cisco_iosxe", mode, {"model": pid})
                assert {p.evidence for p in inventory.ports} == {"vendor-doc"}, pid
                assert not any("inferred" in c for c in inventory.caveats), pid

    @pytest.mark.parametrize("pid", sorted(_C2960X_LL))
    def test_a_lan_lite_switchs_names_are_inferred(self, pid: str) -> None:
        """The 2960-X guides' interface chapters name every port with its
        switch number and say nothing of LAN Lite; the 2960-S guide names a port of a LAN
        Lite 2960-S ``gigabitethernet0/4``.  The names are kept and
        graded, not swapped for the other form, and the management
        port's own grade is untouched."""
        inventory = _compile("cisco_iosxe", None, {"model": pid})
        assert inventory.names()[0] == "GigabitEthernet1/0/1"
        assert {p.evidence for p in inventory.ports if p.member_rank is not None} == {"inferred"}
        caveat = next(c for c in inventory.caveats if c.startswith("C2960X-LL: "))
        assert "GigabitEthernet1/0/N are inferred" in caveat
        assert "gigabitethernet0/4" in caveat and "is not established" in caveat
        assert [(p.name, p.evidence) for p in inventory.ports if p.member_rank is None] == [
            ("FastEthernet0", "vendor-doc"),
        ]

    def test_the_management_port_is_fast_ethernet(self) -> None:
        for key, _mode in _C2960X_FAMILIES:
            ports = REGISTRY.families[key].deployment_ports
            assert [(p.name, p.role, p.speed, p.cage) for p in ports] == [
                ("FastEthernet0", "mgmt", "fast", "rj45"),
            ], key

    def test_what_is_not_checked_is_said(self) -> None:
        base = self.BASE.modes["stack"].caveat
        assert "the 2960-S is a family of its own" in base
        assert "No configuration of a Catalyst 2960-X was seen" in base
        assert "No configuration of a Catalyst 2960-XR was seen" in self.XR.modes["stack"].caveat
        lite = self.LITE.modes["standalone"].caveat
        assert "does not stack" in lite
        assert "No configuration of a Catalyst 2960-X LAN Lite switch was seen" in lite

    def test_poe_models(self) -> None:
        for key, _mode in _C2960X_FAMILIES:
            for pid, model in REGISTRY.families[key].models.items():
                powered = re.search(r"-\d+(?:FP|LP|P)[DS]-", pid) is not None
                assert {g.poe for g in model.ports if g.role == "access"} == {powered}, pid
                assert not any(g.poe for g in model.ports if g.role == "uplink"), pid


_C2960S_INFERRED = tuple(pid for pid in _C2960S if "D-" in pid)
#: The 2960-S part numbers of the end-of-sale announcement that are not
#: modelled: the LAN Lite models, the 2960-SF and the 48TS-J1.
_C2960S_NOT_MODELLED = (
    "WS-C2960S-48TS-S", "WS-C2960S-24TS-S", "WS-C2960S-48TS-J1",
    "WS-C2960S-F48FPS-L", "WS-C2960S-F48LPS-L", "WS-C2960S-F48TS-L", "WS-C2960S-F48TS-S",
    "WS-C2960S-F24PS-L", "WS-C2960S-F24TS-L", "WS-C2960S-F24TS-S",
)


class TestCiscoC2960S:
    """A Catalyst 2960-S LAN Base switch is named as a 2960-X's is, in a
    FlexStack stack of up to four, with one management port,
    FastEthernet0.  A D model's SFP+ uplinks are inferred and say so;
    the LAN Lite models, the 2960-SF and the 48TS-J1 are not modelled,
    and the YAML says why."""

    FAMILY = REGISTRY.families["cisco_iosxe/C2960S"]

    def test_the_models(self) -> None:
        assert sorted(self.FAMILY.models) == sorted(_C2960S)
        assert not self.FAMILY.modules
        assert not any(model.bays for model in self.FAMILY.models.values())

    @pytest.mark.parametrize("pid", _C2960S_NOT_MODELLED)
    def test_what_is_not_modelled_is_not_resolved(self, pid: str) -> None:
        assert REGISTRY.resolve("cisco_iosxe", pid) is None

    def test_what_is_not_modelled_is_said(self) -> None:
        text = (FAMILIES_DIR / "cisco_iosxe_c2960s.yaml").read_text(encoding="utf-8")
        for pid in ("WS-C2960S-48TS-S", "WS-C2960S-24TS-S", "WS-C2960S-48TS-J1", "WS-C2960S-F48FPS-L"):
            assert pid in text, pid
        assert "gigabitethernet0/4" in text

    def test_a_stack_of_four(self) -> None:
        """SCG: "A switch stack is a set of up to four Catalyst 2960-S
        switches"."""
        assert list(self.FAMILY.modes) == ["stack"]
        assert self.FAMILY.modes["stack"].member_ids == (1, 4)
        inventory = _compile("cisco_iosxe", None, {"model": "WS-C2960S-48TS-L", "id": 4})
        assert (inventory.mode, inventory.mode_defaulted) == ("stack", True)
        assert inventory.names()[0] == "GigabitEthernet4/0/1"
        with pytest.raises(Exception, match="outside 1-4"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C2960S-48TS-L", "id": 5})

    @pytest.mark.parametrize(
        "other", ["WS-C2960X-48TS-L", "WS-C2960XR-48TS-I", "WS-C2960X-24TS-LL", "WS-C3750X-48P"],
    )
    def test_a_2960s_stacks_with_no_other_family(self, other: str) -> None:
        """Cisco stacks a 2960-S with a 2960-X LAN Base switch; that
        stack is not modelled, so it is refused, as is any other."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C2960S-48TS-L"}, {"model": other, "id": 2})

    def test_the_uplinks(self) -> None:
        inventory = _compile(
            "cisco_iosxe", "stack",
            {"model": "WS-C2960S-48FPD-L"}, {"model": "WS-C2960S-24TS-L", "id": 2},
        )
        uplinks = [(p.name, p.slot, p.speed, p.cage) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            ("TenGigabitEthernet1/0/1", "0", "10gig", "sfp+"),
            ("TenGigabitEthernet1/0/2", "0", "10gig", "sfp+"),
            *((f"GigabitEthernet2/0/{n}", "", "gig", "sfp") for n in range(25, 29)),
        ]
        assert inventory.names(role="mgmt") == ["FastEthernet0"]

    @pytest.mark.parametrize("pid", _C2960S_INFERRED)
    def test_what_is_inferred_says_so(self, pid: str) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": pid})
        assert {p.evidence for p in inventory.ports if p.member_rank is not None} == {"inferred"}
        caveat = next(c for c in inventory.caveats if c.startswith(f"{pid}: "))
        assert "is inferred" in caveat
        assert "module slot numbers as 1 and 2" in caveat

    def test_what_is_not_inferred_says_nothing_of_it(self) -> None:
        for pid in self.FAMILY.models:
            if pid in _C2960S_INFERRED:
                continue
            inventory = _compile("cisco_iosxe", "stack", {"model": pid})
            assert {p.evidence for p in inventory.ports} == {"vendor-doc"}, pid
            assert not any("inferred" in c for c in inventory.caveats), pid

    def test_the_management_port_is_fast_ethernet(self) -> None:
        assert [(p.name, p.role, p.speed, p.cage) for p in self.FAMILY.deployment_ports] == [
            ("FastEthernet0", "mgmt", "fast", "rj45"),
        ]

    def test_what_is_not_checked_is_said(self) -> None:
        caveat = self.FAMILY.modes["stack"].caveat
        assert "the 2960-X is a family of its own" in caveat
        assert "The LAN Lite models" in caveat and "2960-SF are not modelled" in caveat
        assert "No configuration of a Catalyst 2960-S was seen" in caveat

    def test_poe_models(self) -> None:
        for pid, model in self.FAMILY.models.items():
            powered = re.search(r"-\d+(?:FP|LP|P)[DS]-", pid) is not None
            assert {g.poe for g in model.ports if g.role == "access"} == {powered}, pid
            assert not any(g.poe for g in model.ports if g.role == "uplink"), pid


_C3750X_MODULES = ["C3KX-NM-1G", "C3KX-NM-10G", "C3KX-NM-10GT", "C3KX-SM-10G"]


class TestCiscoC3750X:
    """A Catalyst 3750-X is named as a 3850 is, in a stack of up to nine,
    with one management port, FastEthernet0.  A port of its 10-Gigabit
    modules has two names, by the optic in it, and a module is described
    in one state and says which; what no document read names is
    inferred and says so."""

    FAMILY = REGISTRY.families["cisco_iosxe/C3750X"]

    def _uplinks(self, model: str, module: str) -> list[tuple]:
        inventory = _compile("cisco_iosxe", "stack", {"model": model, "modules": {"1": module}})
        return [(p.name, p.speed, p.cage, p.evidence) for p in inventory.ports if p.role == "uplink"]

    def test_the_models(self) -> None:
        assert sorted(self.FAMILY.models) == sorted(_C3750X_PANELS)
        # The 3560-X does not stack and has no switch number in its names.
        assert REGISTRY.resolve("cisco_iosxe", "WS-C3560X-48P") is None

    def test_every_bay_takes_the_four_modules(self) -> None:
        """The blank module has no ports: a switch with it fitted is
        declared with its bay empty."""
        assert sorted(self.FAMILY.modules) == sorted(_C3750X_MODULES)
        for key, model in self.FAMILY.models.items():
            assert list(model.bays) == ["1"], key
            assert model.bays["1"].accepts == _C3750X_MODULES, key

    def test_a_stack_of_nine(self) -> None:
        assert list(self.FAMILY.modes) == ["stack"]
        assert self.FAMILY.modes["stack"].member_ids == (1, 9)
        inventory = _compile("cisco_iosxe", None, {"model": "WS-C3750X-24P", "id": 9})
        assert (inventory.mode, inventory.mode_defaulted) == ("stack", True)
        assert inventory.names()[0] == "GigabitEthernet9/0/1"
        with pytest.raises(Exception, match="outside 1-9"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C3750X-24P", "id": 10})

    @pytest.mark.parametrize("module", ["C3KX-NM-10G", "C3KX-SM-10G"])
    def test_a_10g_module_is_described_with_an_sfp_plus_and_says_so(self, module: str) -> None:
        assert self._uplinks("WS-C3750X-48P", module) == [
            ("TenGigabitEthernet1/1/1", "10gig", "sfp+", "vendor-doc"),
            ("TenGigabitEthernet1/1/2", "10gig", "sfp+", "vendor-doc"),
        ]
        caveat = self.FAMILY.modules[module].caveat
        assert caveat.startswith(f"{module}: described with a 10-Gigabit SFP+ module")
        assert "is a GigabitEthernet port" in caveat and "declare the bay empty" in caveat
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "WS-C3750X-48P", "modules": {"1": module}},
        )
        assert caveat in inventory.caveats
        assert not any("inferred" in c for c in inventory.caveats)

    def test_what_is_inferred_says_so(self) -> None:
        assert self._uplinks("WS-C3750X-24T", "C3KX-NM-1G") == [
            (f"GigabitEthernet1/1/{n}", "gig", "sfp", "inferred") for n in range(1, 5)
        ]
        assert self._uplinks("WS-C3750X-24T", "C3KX-NM-10GT") == [
            (f"TenGigabitEthernet1/1/{n}", "10gig", "rj45", "inferred") for n in (1, 2)
        ]
        for module in ("C3KX-NM-1G", "C3KX-NM-10GT"):
            inventory = _compile(
                "cisco_iosxe", "stack", {"model": "WS-C3750X-24T", "modules": {"1": module}},
            )
            assert any(c.startswith(f"{module}: ") and "is inferred" in c for c in inventory.caveats)
        assert "1 Gb/s is not established" in self.FAMILY.modules["C3KX-NM-10GT"].inventory.caveat
        for pid in ("WS-C3750X-12S", "WS-C3750X-24S"):
            inventory = _compile("cisco_iosxe", "stack", {"model": pid})
            assert {p.evidence for p in inventory.ports if p.role == "access"} == {"inferred"}
            assert {p.cage for p in inventory.ports if p.role == "access"} == {"sfp"}
            assert any(c.startswith(f"{pid}: ") and "is inferred" in c for c in inventory.caveats)

    def test_what_is_not_inferred_says_nothing_of_it(self) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": "WS-C3750X-48PF"})
        assert {p.evidence for p in inventory.ports} == {"vendor-doc"}
        assert not any("inferred" in c for c in inventory.caveats)

    def test_the_management_port_is_fast_ethernet(self) -> None:
        assert [(p.name, p.role, p.speed, p.cage) for p in self.FAMILY.deployment_ports] == [
            ("FastEthernet0", "mgmt", "fast", "rj45"),
        ]
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "WS-C3750X-24P"}, {"model": "WS-C3750X-48U"},
        )
        assert [p.name for p in inventory.ports if p.role == "mgmt"] == ["FastEthernet0"]

    @pytest.mark.parametrize("other", ["WS-C3850-24P", "WS-C3650-24PS", "C9300-24P", "WS-C2960X-24PS-L"])
    def test_a_3750x_stacks_with_no_other_family(self, other: str) -> None:
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": "WS-C3750X-24P"}, {"model": other})

    def test_a_3850_module_is_refused(self) -> None:
        with pytest.raises(Exception, match="does not take 'C3850-NM-4-10G'"):
            _compile(
                "cisco_iosxe", "stack",
                {"model": "WS-C3750X-48P", "modules": {"1": "C3850-NM-4-10G"}},
            )

    def test_what_is_not_checked_is_said(self) -> None:
        caveat = self.FAMILY.modes["stack"].caveat
        assert "is not checked here" in caveat and "3750-E" in caveat
        assert "C3KX-NM_BLNK" in caveat
        assert "No configuration of a Catalyst 3750-X was seen" in caveat

    def test_poe_models(self) -> None:
        for key, model in self.FAMILY.models.items():
            powered = re.search(r"-\d+(?:PF|P|U)$", key) is not None
            assert {g.poe for g in model.ports} == {powered}, key
        for module in self.FAMILY.modules.values():
            assert not any(g.poe for g in module.ports)


_C9500_INFERRED = ("C9500-16X", "C9500-40X")
#: Part numbers of a Catalyst 9500 that no family models: the bundles of
#: the hardware guide's Table 2 (a base model with a module fitted), and
#: the High Performance models of its Table 1.
_C9500_NOT_MODELLED = (
    "C9500-16X-2Q", "C9500-40X-2Q", "C9500-24X", "C9500-48X",
    "C9500-32C", "C9500-32QC", "C9500-48Y4C", "C9500-24Y4C",
)


class TestCiscoC9500:
    """A Catalyst 9500 (UADP 2.0) is alone or one of a StackWise Virtual
    pair, switch 1 or 2, of one model, with one management port,
    GigabitEthernet0/0.  The 40G ports of a C9500-12Q, -24Q and
    C9500-NM-2Q are Cisco's own names; the 10G ports of a C9500-16X,
    -40X and C9500-NM-8X are inferred and say so; a breakout is not
    modelled, and says so."""

    FAMILY = REGISTRY.families["cisco_iosxe/C9500"]
    MODE = "stackwise-virtual"

    def test_the_models(self) -> None:
        """The hardware guide's Installing a Network Module: the
        C9500-NM-8X and C9500-NM-2Q are supported on the C9500-16X and
        C9500-40X; the 12Q and 24Q take none."""
        assert sorted(self.FAMILY.models) == sorted(_C9500_PANELS)
        assert list(self.FAMILY.modules) == ["C9500-NM-8X", "C9500-NM-2Q"]
        for key, model in self.FAMILY.models.items():
            if key.endswith("X"):
                assert list(model.bays) == ["1"], key
                assert model.bays["1"].accepts == ["C9500-NM-8X", "C9500-NM-2Q"], key
            else:
                assert not model.bays, key

    @pytest.mark.parametrize("pid", _C9500_NOT_MODELLED)
    def test_what_is_not_modelled_is_not_resolved(self, pid: str) -> None:
        assert REGISTRY.resolve("cisco_iosxe", pid) is None

    def test_what_is_not_modelled_is_said(self) -> None:
        text = (FAMILIES_DIR / "cisco_iosxe_c9500.yaml").read_text(encoding="utf-8")
        for pid in _C9500_NOT_MODELLED:
            assert pid in text, pid
        assert "A breakout" in text and "declare the base model and the module" in text

    def test_a_pair_of_two(self) -> None:
        """HA: "The valid values for the new switch number are 1 and 2",
        and a switch that is alone is switch 1."""
        assert list(self.FAMILY.modes) == [self.MODE]
        assert self.FAMILY.modes[self.MODE].member_ids == (1, 2)
        alone = _compile("cisco_iosxe", None, {"model": "C9500-24Q"})
        assert (alone.mode, alone.mode_defaulted) == (self.MODE, True)
        assert alone.names()[0] == "FortyGigabitEthernet1/0/1"
        pair = _compile("cisco_iosxe", self.MODE, {"model": "C9500-24Q"}, {"model": "C9500-24Q"})
        assert pair.names(role="access")[24] == "FortyGigabitEthernet2/0/1"
        with pytest.raises(Exception, match="outside 1-2"):
            _compile("cisco_iosxe", self.MODE, {"model": "C9500-24Q", "id": 3})

    @pytest.mark.parametrize("other", ["C9300-48P", "WS-C3850-24P", "WS-C2960X-48TS-L"])
    def test_a_9500_pairs_with_no_other_family(self, other: str) -> None:
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", self.MODE, {"model": "C9500-40X"}, {"model": other})

    def test_the_modules(self) -> None:
        inventory = _compile(
            "cisco_iosxe", self.MODE,
            {"model": "C9500-40X", "modules": {"1": "C9500-NM-8X"}},
            {"model": "C9500-40X", "modules": {"1": "C9500-NM-2Q"}},
        )
        uplinks = [(p.name, p.speed, p.cage, p.evidence) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            *((f"TenGigabitEthernet1/1/{n}", "10gig", "sfp+", "inferred") for n in range(1, 9)),
            *((f"FortyGigabitEthernet2/1/{n}", "40gig", "qsfp+", "vendor-doc") for n in (1, 2)),
        ]
        assert inventory.names(role="mgmt") == ["GigabitEthernet0/0"]
        with pytest.raises(Exception, match="does not take 'C9300-NM-8X'"):
            _compile("cisco_iosxe", self.MODE, {"model": "C9500-16X", "modules": {"1": "C9300-NM-8X"}})

    @pytest.mark.parametrize("pid", _C9500_INFERRED)
    def test_what_is_inferred_says_so(self, pid: str) -> None:
        inventory = _compile("cisco_iosxe", self.MODE, {"model": pid})
        assert {p.evidence for p in inventory.ports if p.member_rank is not None} == {"inferred"}
        caveat = next(c for c in inventory.caveats if c.startswith(f"{pid}: "))
        assert "no page of Cisco's read names its ports" in caveat and "It is inferred" in caveat
        assert "1-Gigabit SFP module" in caveat
        module = self.FAMILY.modules["C9500-NM-8X"].inventory
        assert module.grade == "inferred" and "no page of Cisco's read names its ports" in module.caveat

    def test_what_is_not_inferred_says_nothing_of_it(self) -> None:
        for pid in ("C9500-12Q", "C9500-24Q"):
            inventory = _compile("cisco_iosxe", self.MODE, {"model": pid})
            assert {p.evidence for p in inventory.ports} == {"vendor-doc"}, pid
            assert not any("inferred" in c for c in inventory.caveats), pid
        nm_2q = self.FAMILY.modules["C9500-NM-2Q"]
        assert nm_2q.inventory.grade == "vendor-doc" and "inferred" not in nm_2q.caveat

    def test_a_breakout_is_not_modelled_and_says_so(self) -> None:
        """CG: with only 40G QSFP modules, configure the 40G ports and
        "disregard" the TenGigabitEthernet names of their breakout."""
        for pid in ("C9500-12Q", "C9500-24Q"):
            assert "a breakout of them is not modelled" in self.FAMILY.models[pid].panel.caveat, pid
        assert "a breakout of them" in self.FAMILY.modules["C9500-NM-2Q"].caveat
        caveat = self.FAMILY.modes[self.MODE].caveat
        assert "disregard" in caveat and "TenGigabitEthernet1/0/1-48 on a C9500-12Q" in caveat
        assert "those names are not ports of this inventory" in caveat

    def test_the_management_port(self) -> None:
        """MGMT: the switches of a pair "use a single management plane"."""
        assert [(p.name, p.role, p.speed, p.cage) for p in self.FAMILY.deployment_ports] == [
            ("GigabitEthernet0/0", "mgmt", "gig", "rj45"),
        ]
        pair = _compile("cisco_iosxe", self.MODE, {"model": "C9500-16X"}, {"model": "C9500-16X"})
        assert [p.name for p in pair.ports if p.role == "mgmt"] == ["GigabitEthernet0/0"]

    def test_what_is_not_checked_is_said(self) -> None:
        caveat = self.FAMILY.modes[self.MODE].caveat
        assert "must be of the same switch model" in caveat and "neither is checked here" in caveat
        assert "No configuration of a Catalyst 9500 was seen" in caveat

    def test_no_poe(self) -> None:
        for model in self.FAMILY.models.values():
            assert not any(g.poe for g in model.ports)
        for module in self.FAMILY.modules.values():
            assert not any(g.poe for g in module.ports)


_C9300L_INFERRED = (
    "C9300L-24UXG-4X", "C9300L-24UXG-2Q", "C9300L-48UXG-4X", "C9300L-48UXG-2Q",
    "C9300LM-48T-4Y", "C9300LM-24U-4Y", "C9300LM-48U-4Y", "C9300LM-48UX-4Y",
)


class TestCiscoC9300L:
    """A Catalyst 9300L or 9300LM has fixed uplinks, module 1 of the
    switch, in a StackWise-320 stack of up to eight that Cisco builds of
    the two series and of nothing else; what is inferred says so."""

    FAMILY = REGISTRY.families["cisco_iosxe/C9300L"]

    def test_the_models(self) -> None:
        assert sorted(self.FAMILY.models) == sorted(_C9300L)

    def test_no_bay_and_no_module(self) -> None:
        assert not self.FAMILY.modules
        assert not any(model.bays for model in self.FAMILY.models.values())

    def test_a_stack_of_eight(self) -> None:
        assert list(self.FAMILY.modes) == ["stack"]
        assert self.FAMILY.modes["stack"].member_ids == (1, 8)
        inventory = _compile("cisco_iosxe", None, {"model": "C9300L-48P-4X", "id": 8})
        assert (inventory.mode, inventory.mode_defaulted) == ("stack", True)
        assert inventory.names()[0] == "GigabitEthernet8/0/1"
        with pytest.raises(Exception, match="outside 1-8"):
            _compile("cisco_iosxe", "stack", {"model": "C9300L-48P-4X", "id": 9})

    def test_a_c9300l_and_a_c9300lm_stack_together(self) -> None:
        """Data sheet: each "Stacks with other Catalyst 9300L and 9300LM
        models with same license level"."""
        inventory = _compile(
            "cisco_iosxe", "stack", {"model": "C9300L-24P-4G"}, {"model": "C9300LM-48UX-4Y", "id": 2},
        )
        uplinks = [(p.name, p.slot, p.speed, p.cage) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            *((f"GigabitEthernet1/1/{n}", "1", "gig", "sfp") for n in range(1, 5)),
            *((f"TwentyFiveGigE2/1/{n}", "1", "25gig", "sfp28") for n in range(1, 5)),
        ]
        assert inventory.names(role="mgmt") == ["GigabitEthernet0/0"]

    @pytest.mark.parametrize("other", ["C9300-24P", "C9300-24UB", "C9200L-24P-4G", "WS-C3850-24P"])
    def test_the_stacks_cisco_does_not_build_are_refused(self, other: str) -> None:
        """Data sheet: "You cannot stack fixed uplink models (C9300L SKUs)
        with modular uplink models (C9300 SKUs)"."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("cisco_iosxe", "stack", {"model": "C9300L-24P-4G"}, {"model": other})

    @pytest.mark.parametrize("pid", ["C9300L-24UXG-2Q", "C9300L-48UXG-2Q"])
    def test_a_2q_is_two_forty_gig_uplinks(self, pid: str) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": pid})
        uplinks = [(p.name, p.speed, p.cage) for p in inventory.ports if p.role == "uplink"]
        assert uplinks == [
            ("FortyGigabitEthernet1/1/1", "40gig", "qsfp+"),
            ("FortyGigabitEthernet1/1/2", "40gig", "qsfp+"),
        ]

    @pytest.mark.parametrize("pid", _C9300L_INFERRED)
    def test_what_is_inferred_says_so(self, pid: str) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": pid})
        assert {p.evidence for p in inventory.ports if p.member_rank is not None} == {"inferred"}
        assert any(c.startswith(f"{pid}: ") and "is inferred" in c for c in inventory.caveats)

    def test_what_is_not_inferred_says_nothing_of_it(self) -> None:
        for key in self.FAMILY.models:
            if key in _C9300L_INFERRED:
                continue
            inventory = _compile("cisco_iosxe", "stack", {"model": key})
            assert {p.evidence for p in inventory.ports} == {"vendor-doc"}, key
            assert not any("inferred" in c for c in inventory.caveats), key

    @pytest.mark.parametrize(("pid", "last_gig", "first_ten"), [
        ("C9300L-24UXG-4X", 16, 17), ("C9300L-48UXG-2Q", 36, 37), ("C9300LM-48UX-4Y", 40, 41),
    ])
    def test_the_multigigabit_ports_are_the_last(self, pid: str, last_gig: int, first_ten: int) -> None:
        inventory = _compile("cisco_iosxe", "stack", {"model": pid})
        ports = {p.name: p for p in inventory.ports}
        assert ports[f"GigabitEthernet1/0/{last_gig}"].speed == "gig"
        assert ports[f"TenGigabitEthernet1/0/{first_ten}"].notes == "Multigigabit"
        assert f"GigabitEthernet1/0/{first_ten}" not in ports
        if pid.startswith("C9300L-"):
            assert any("does not support Multigigabit" in c for c in inventory.caveats)

    def test_what_is_not_checked_is_said(self) -> None:
        caveat = self.FAMILY.modes["stack"].caveat
        assert "license is not checked here" in caveat
        assert "No configuration of a Catalyst 9300L or 9300LM was seen" in caveat

    def test_poe_models(self) -> None:
        for key, model in self.FAMILY.models.items():
            powered = re.search(r"-\d+T-", key) is None
            assert {g.poe for g in model.ports if g.role == "access"} == {powered}, key
            assert not any(g.poe for g in model.ports if g.role == "uplink"), key


# What the two families leave out, as their files name it: a part named
# here is in the file's text, and resolves to no model.
_CX6300_NOT_MODELLED = (
    "S3L75A", "S3L76A", "S3L77A",
    "S4P41A", "S4P42A", "R8S91A", "S6X58A",
    "R8S89A", "R8S90A", "R8S92A", "S4P43A", "S4P44A", "S6X59A", "S6X60A",
    "S0E91A", "S0E92A", "S4P45A", "S4P49A", "R9F63A",
    "S0F99A", "S0G00A", "S0G06A", "S0G95A", "S0G98A", "S0X44A",
)
_CX6200_NOT_MODELLED = (
    "R8Q71A", "R8Q72A", "R8V08A", "R8V13A", "S0M86A", "S0M90A", "S0G13A", "S0G17A",
)


class TestArubaCX6300And6200:
    """An Aruba CX 6300 or 6200 is a fixed-port switch, alone or one of a
    VSF stack (up to ten 6300s, up to eight 6200s), whose ports are named
    ``<member>/1/<port>``, and whose stack has one management interface,
    ``mgmt``.  HPE numbers each model's four uplinks; that the RJ45 ports
    before them are 1-24 or 1-48 is inferred, and says so."""

    CX6300 = REGISTRY.families["aruba_aoscx/6300"]
    CX6200 = REGISTRY.families["aruba_aoscx/6200"]

    def test_the_models(self) -> None:
        assert list(self.CX6300.models) == list(_CX6300_PARTS)
        assert list(self.CX6200.models) == list(_CX6200_PARTS)
        typed = [part for parts in _AOSCX_ACCESS_PORTS.values() for part in parts]
        assert sorted(typed) == sorted((*_CX6300_PARTS, *_CX6200_PARTS))
        assert not self.CX6300.modules and not self.CX6200.modules
        for family in (self.CX6300, self.CX6200):
            for key, model in family.models.items():
                assert model.skus == [key] and not model.bays, key
                assert f"({key})" in model.display_name, key

    @pytest.mark.parametrize("part", [*_CX6300_NOT_MODELLED, *_CX6200_NOT_MODELLED])
    def test_what_is_not_modelled_is_not_resolved(self, part: str) -> None:
        assert REGISTRY.resolve("aruba_aoscx", part) is None

    def test_what_is_not_modelled_is_said(self) -> None:
        for name, parts in (
            ("aruba_aoscx_6300.yaml", _CX6300_NOT_MODELLED),
            ("aruba_aoscx_6200.yaml", _CX6200_NOT_MODELLED),
        ):
            text = (FAMILIES_DIR / name).read_text(encoding="utf-8")
            for part in parts:
                assert part in text, (name, part)

    def test_the_stacks(self) -> None:
        """VSF, Identifying switch ports and interfaces: a 6300's member
        is 1 to 10, a 6200's 1 to 8, and a switch that is alone is
        member 1."""
        assert list(self.CX6300.modes) == ["vsf"] and list(self.CX6200.modes) == ["vsf"]
        assert self.CX6300.modes["vsf"].member_ids == (1, 10)
        assert self.CX6200.modes["vsf"].member_ids == (1, 8)
        alone = _compile("aruba_aoscx", None, {"model": "JL728A"})
        assert (alone.mode, alone.mode_defaulted) == ("vsf", True)
        assert alone.names()[0] == "1/1/1"
        assert _compile("aruba_aoscx", "vsf", {"model": "JL661A", "id": 10}).names()[0] == "10/1/1"
        with pytest.raises(Exception, match="outside 1-10"):
            _compile("aruba_aoscx", "vsf", {"model": "JL661A", "id": 11})
        with pytest.raises(Exception, match="outside 1-8"):
            _compile("aruba_aoscx", "vsf", {"model": "JL728A", "id": 9})

    def test_the_type_commands_example(self) -> None:
        """VSF's example of the `type` command: member 1 a JL661A, member
        2 a JL662A."""
        inventory = _compile(
            "aruba_aoscx", "vsf", {"model": "JL661A", "id": 1}, {"model": "JL662A", "id": 2},
        )
        assert inventory.names(role="access") == [*_run(1, 48, "1/1/"), *_run(1, 24, "2/1/")]
        assert inventory.names(role="uplink") == [*_run(49, 4, "1/1/"), *_run(25, 4, "2/1/")]
        assert inventory.names(role="mgmt") == ["mgmt"]

    def test_the_one_virtual_device_example(self) -> None:
        """VSF's example of two JL666A: `link 1 2/1/25` is an SFP56 port
        of member 2, and `interface 2/1/1` one of its RJ45 ports."""
        inventory = _compile(
            "aruba_aoscx", "vsf", {"model": "JL666A", "id": 1}, {"model": "JL666A", "id": 2},
        )
        ports = {p.name: p for p in inventory.ports}
        assert (ports["2/1/25"].role, ports["2/1/25"].speed, ports["2/1/25"].cage) == (
            "uplink", "50gig", "sfp56",
        )
        assert (ports["2/1/1"].role, ports["2/1/1"].speed) == ("access", "gig")

    def test_a_standalone_jl728a_has_the_ports_arubas_template_names(self) -> None:
        """Aruba's onboarding template for a standalone JL728A (aruba/
        central-python-workflows) configures `interface mgmt` and every
        one of 1/1/1 to 1/1/52."""
        inventory = _compile("aruba_aoscx", "vsf", {"model": "JL728A"})
        assert sorted(inventory.names()) == sorted(["mgmt", *(f"1/1/{n}" for n in range(1, 53))])

    def test_a_6200_and_a_6300_are_two_families(self) -> None:
        """VSF, Interoperation: stacking is not supported across switch
        families."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("aruba_aoscx", "vsf", {"model": "JL728A"}, {"model": "JL661A", "id": 2})

    def test_poe(self) -> None:
        """HPE's names say which models power their RJ45 ports; no
        uplink is powered."""
        for family in (self.CX6300, self.CX6200):
            for key, model in family.models.items():
                powered = "PoE" in model.display_name
                assert {g.poe for g in model.ports if g.role == "access"} == {powered}, key
                assert not any(g.poe for g in model.ports if g.role == "uplink"), key

    def test_the_uplinks(self) -> None:
        """A 6300's four uplinks are SFP56, 50G; a 6200's SFP+, 10G, but
        an S0M81A to S0M85A's, which are 1G SFP."""
        for family in (self.CX6300, self.CX6200):
            for key, model in family.models.items():
                uplinks = [(g.count, g.speed, g.cage) for g in model.ports if g.role == "uplink"]
                if family is self.CX6300:
                    expected = (4, "50gig", "sfp56")
                elif key.startswith("S0M"):
                    expected = (4, "gig", "sfp")
                else:
                    expected = (4, "10gig", "sfp+")
                assert uplinks == [expected], key

    def test_the_management_interface_is_the_stacks(self) -> None:
        inventory = _compile(
            "aruba_aoscx", "vsf", *({"model": "JL663A", "id": n} for n in range(1, 11)),
        )
        mgmt = [p for p in inventory.ports if p.role == "mgmt"]
        assert [(p.name, p.member_id, p.cage) for p in mgmt] == [("mgmt", None, "rj45")]


# What the 6000 family leaves out, as its file names it.
_CX6000_NOT_MODELLED = (
    "S4R20A", "S4R21A", "S4R24A", "S4R25A", "S4R26A", "S4R27A", "S4R28A", "S4R29A",
    "S4U59A",
)


class TestArubaCX6100And6000:
    """An Aruba CX 6100 is a fixed-port switch, alone or one of a VSF
    stack of up to six; a 12-port 6100 stacks only with its own kind.  A
    CX 6000 does not stack: its member is always 1.  Neither has an
    out-of-band management port."""

    CX6100 = REGISTRY.families["aruba_aoscx/6100"]
    CX6100_12 = REGISTRY.families["aruba_aoscx/6100-12"]
    CX6000 = REGISTRY.families["aruba_aoscx/6000"]

    def test_the_models(self) -> None:
        assert list(self.CX6100.models) == list(_CX6100_PARTS)
        assert list(self.CX6100_12.models) == list(_CX6100_12_PARTS)
        assert list(self.CX6000.models) == list(_CX6000_PARTS)
        assert sorted(_CX6100_6000_PANELS) == sorted(
            (*_CX6100_PARTS, *_CX6100_12_PARTS, *_CX6000_PARTS)
        )
        for family in (self.CX6100, self.CX6100_12, self.CX6000):
            assert not family.modules and not family.deployment_ports, family.key
            for key, model in family.models.items():
                assert model.skus == [key] and not model.bays, key
                assert f"({key})" in model.display_name, key

    @pytest.mark.parametrize("part", _CX6000_NOT_MODELLED)
    def test_what_is_not_modelled_is_not_resolved(self, part: str) -> None:
        assert REGISTRY.resolve("aruba_aoscx", part) is None

    def test_what_is_not_modelled_is_said(self) -> None:
        text = (FAMILIES_DIR / "aruba_aoscx_6000.yaml").read_text(encoding="utf-8")
        for part in _CX6000_NOT_MODELLED:
            assert part in text, part

    def test_the_6100_stacks(self) -> None:
        """VSF, Identifying switch ports and interfaces: a 6100's member
        is 1 to 6, and a switch that is alone is member 1."""
        for family in (self.CX6100, self.CX6100_12):
            assert list(family.modes) == ["vsf"], family.key
            assert family.modes["vsf"].member_ids == (1, 6), family.key
        alone = _compile("aruba_aoscx", None, {"model": "JL675A"})
        assert (alone.mode, alone.mode_defaulted) == ("vsf", True)
        assert alone.names()[0] == "1/1/1"
        stack = _compile(
            "aruba_aoscx", "vsf", {"model": "R9Y04A", "id": 1}, {"model": "JL677A", "id": 6},
        )
        assert stack.names(role="uplink") == [*_run(49, 4, "1/1/"), *_run(25, 4, "6/1/")]
        with pytest.raises(Exception, match="outside 1-6"):
            _compile("aruba_aoscx", "vsf", {"model": "JL676A", "id": 7})

    def test_a_12_port_6100_stacks_only_with_its_own_kind(self) -> None:
        """VSF: a 12-port switch forms a VSF stack only with other
        12-port switches."""
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("aruba_aoscx", "vsf", {"model": "JL679A"}, {"model": "JL678A", "id": 2})
        two = _compile("aruba_aoscx", "vsf", {"model": "JL679A"}, {"model": "JL679A", "id": 2})
        assert two.names(role="access") == [*_run(1, 12, "1/1/"), *_run(1, 12, "2/1/")]

    def test_a_6000_is_member_1_and_nothing_else(self) -> None:
        """CLI, Identifying switch ports and interfaces: on a 6000 the
        member is always 1."""
        assert list(self.CX6000.modes) == ["standalone"]
        assert self.CX6000.modes["standalone"].member_ids == (1, 1)
        alone = _compile("aruba_aoscx", None, {"model": "S4R22A"})
        assert alone.names() == _run(1, 10, "1/1/")
        with pytest.raises(Exception, match="outside 1-1"):
            _compile("aruba_aoscx", "standalone", {"model": "S4R22A", "id": 2})

    def test_a_6100_and_a_6000_are_two_families(self) -> None:
        with pytest.raises(Exception, match="cannot share a deployment"):
            _compile("aruba_aoscx", "vsf", {"model": "JL675A"}, {"model": "R8N85B", "id": 2})

    def test_no_management_port(self) -> None:
        """No front-panel table of HPE's installation guide lists one;
        the VSF guide applies the management interface to the 6200 and
        6300 only."""
        for model in ("JL675A", "JL679A", "R8N85B", "S4R23A"):
            inventory = _compile("aruba_aoscx", None, {"model": model})
            assert not [p for p in inventory.ports if p.role == "mgmt"], model

    def test_poe(self) -> None:
        """HPE's names say which models power their RJ45 ports; no
        uplink is listed as powered."""
        for family in (self.CX6100, self.CX6100_12, self.CX6000):
            for key, model in family.models.items():
                powered = "PoE" in model.display_name
                assert {g.poe for g in model.ports if g.role == "access"} == {powered}, key
                assert not any(g.poe for g in model.ports if g.role == "uplink"), key

    def test_the_uplinks(self) -> None:
        """A 6100's SFP+ ports are 1G/10G and a 6000's SFP ports 1G
        (QuickSpecs, Technical Specifications); a 12-port model has two
        gigabit RJ45 uplinks before them."""
        for family, cage, speed in (
            (self.CX6100, "sfp+", "10gig"),
            (self.CX6100_12, "sfp+", "10gig"),
            (self.CX6000, "sfp", "gig"),
        ):
            for key, model in family.models.items():
                uplinks = [(g.count, g.speed, g.cage) for g in model.ports if g.role == "uplink"]
                access = sum(g.count for g in model.ports if g.role == "access")
                if access == 12:
                    expected = [(2, "gig", "rj45"), (2, speed, cage)]
                elif access == 8:
                    expected = [(2, speed, cage)]
                else:
                    expected = [(4, speed, cage)]
                assert uplinks == expected, key


class TestAristaEos:
    """The Arista fixed switches: each one switch, its ports numbered in
    one run, a multi-lane port named by its first lane."""

    FAMILIES = [f for f in REGISTRY.families.values() if f.vendor == _E]

    def test_the_families(self) -> None:
        assert sorted(f.family for f in self.FAMILIES) == ["7050X", "7050X3", "7060X", "7280R3"]

    def test_every_switch_stands_alone(self) -> None:
        for family in self.FAMILIES:
            assert (family.naming, list(family.modes)) == ("eos", ["standalone"]), family.key
            assert family.modes["standalone"].member_ids is None, family.key
            assert not family.modules, family.key
            for key, model in family.models.items():
                assert not model.bays, key

    def test_a_member_number_is_refused(self) -> None:
        """Two switches of an MLAG pair are two devices: declare each."""
        with pytest.raises(dm.DeploymentError):
            _compile(_E, "standalone", {"model": "DCS-7060CX-32S", "id": 1})
        with pytest.raises(dm.DeploymentError):
            _compile(_E, "standalone", {"model": "DCS-7060CX-32S"}, {"model": "DCS-7060CX-32S"})

    def test_an_ordering_variant_is_the_same_switch(self) -> None:
        """A part's -F or -R is another ordering variant of the same
        part, and a switch can print it (a public running-config of a
        7050TX-64 prints DCS-7050TX-64-F)."""
        for family in self.FAMILIES:
            for key, model in family.models.items():
                assert model.skus[0] == key
                for sku in model.skus[1:]:
                    assert sku in (f"{key}-F", f"{key}-R"), (key, sku)
                    assert REGISTRY.resolve(_E, sku)[1].model == key
        assert REGISTRY.resolve(_E, "DCS-7050TX-64-F")[1].model == "DCS-7050TX-64"

    def test_speed_follows_the_cage(self) -> None:
        """A cage holds one speed in these files: the port's speed as
        one interface."""
        speed_of = {
            "sfp+": "10gig", "rj45": "10gig", "sfp28": "25gig", "qsfp+": "40gig",
            "qsfp28": "100gig", "osfp": "400gig", "qsfp-dd": "400gig",
        }
        for family in self.FAMILIES:
            for key, model in family.models.items():
                for group in model.ports:
                    assert group.speed == speed_of[group.cage], (key, group)
                    assert not group.poe, (key, group)

    def test_only_a_wide_cage_is_named_by_lane(self) -> None:
        """Every multi-lane group is a QSFP+, QSFP100, OSFP or QSFP-DD
        cage, and every other group a single-lane cage, but the
        7050QX-32's eight QSFP+ ports that run at 40G only."""
        wide = {"qsfp+", "qsfp28", "osfp", "qsfp-dd"}
        for family in self.FAMILIES:
            for key, model in family.models.items():
                for group in model.ports:
                    if group.multi_lane:
                        assert group.cage in wide, (key, group)
                    elif group.cage in wide:
                        assert (key, group.count) == ("DCS-7050QX-32", 8), (key, group)

    def test_the_40g_only_ports_have_no_lane(self) -> None:
        names = _compile(_E, None, {"model": "DCS-7050QX-32"}).names()
        assert names[22:26] == ["Ethernet23/1", "Ethernet24/1", "Ethernet25", "Ethernet26"]

    def test_the_96yc8s_sfp_plus_ports_follow_its_uplinks(self) -> None:
        inventory = _compile(_E, None, {"model": "DCS-7050SX3-96YC8"})
        assert [(p.name, p.role, p.cage) for p in inventory.ports[-4:]] == [
            ("Ethernet104/1", "uplink", "qsfp28"),
            ("Ethernet105", "access", "sfp+"),
            ("Ethernet106", "access", "sfp+"),
            ("Management1", "mgmt", "rj45"),
        ]

    def test_the_mode_says_what_is_not_modelled(self) -> None:
        for family in self.FAMILIES:
            mode = family.modes["standalone"]
            assert "first lane" in mode.label, family.key
            assert "broken out" in mode.caveat and "MLAG" in mode.caveat, family.key


class TestCiscoNexus:
    """The Cisco Nexus 9300 switches: each one switch, its panel module
    1, a first-generation uplink module module 2."""

    FAMILIES = [f for f in REGISTRY.families.values() if f.vendor == _N]

    def test_the_families(self) -> None:
        assert sorted(f.family for f in self.FAMILIES) == [
            "9300", "9300-EX", "9300-FX", "9300-FX2", "9300-FX3", "9300-GX",
            "9300-GX2", "9300-H", "93128TX", "9332C-9364C",
        ]

    def test_every_switch_stands_alone(self) -> None:
        bayed = {}
        for family in self.FAMILIES:
            assert (family.naming, list(family.modes)) == ("nxos", ["standalone"]), family.key
            assert family.modes["standalone"].member_ids is None, family.key
            for key, model in family.models.items():
                assert model.skus == [key], key
                if model.bays:
                    bayed[key] = list(model.bays)
        assert bayed == {
            "N9K-C9396PX": ["2"], "N9K-C9396TX": ["2"], "N9K-C93128TX": ["2"],
        }

    def test_a_member_number_is_refused(self) -> None:
        """Two switches of a vPC pair are two devices: declare each."""
        with pytest.raises(dm.DeploymentError):
            _compile(_N, "standalone", {"model": "N9K-C93180YC-FX3", "id": 1})
        with pytest.raises(dm.DeploymentError):
            _compile(
                _N, "standalone",
                {"model": "N9K-C93180YC-FX3"}, {"model": "N9K-C93180YC-FX3"},
            )

    def test_speed_follows_the_cage(self) -> None:
        """A cage holds one speed in these files: the port's speed as
        one interface.  The CFP2 module has no cage of the schema's,
        and says CFP2 in its notes."""
        speed_of = {
            "sfp+": {"10gig"}, "sfp28": {"25gig"}, "sfp56": {"50gig"},
            "qsfp+": {"40gig"}, "qsfp28": {"100gig"}, "qsfp-dd": {"400gig"},
            "rj45": {"fast", "gig", "10gig"}, "": {"100gig"},
        }
        groups = [
            (key, group)
            for family in self.FAMILIES
            for key, part in (*family.models.items(), *family.modules.items())
            for group in part.ports
        ]
        for key, group in groups:
            assert group.speed in speed_of[group.cage], (key, group)
            if not group.cage:
                assert group.notes == "CFP2", (key, group)

    def test_an_uplink_is_a_wide_cage(self) -> None:
        """Which ports are uplinks follows the cage, and no port is named
        by lane or with a prefix."""
        wide = {"qsfp+", "qsfp28", "qsfp-dd", ""}
        for family in self.FAMILIES:
            for key, part in (*family.models.items(), *family.modules.items()):
                for group in part.ports:
                    assert (group.role == "uplink") == (group.cage in wide), (key, group)
                    assert not group.multi_lane and not group.prefix, (key, group)

    def test_the_management_port(self) -> None:
        for family in self.FAMILIES:
            assert [
                (p.name, p.role, p.cage) for p in family.deployment_ports
            ] == [("mgmt0", "mgmt", "rj45")], family.key

    def test_an_uplink_module_is_module_2(self) -> None:
        names = _compile(
            _N, None, {"model": "N9K-C9396PX", "modules": {"2": "N9K-M12PQ"}},
        ).names()
        assert names[47:50] == ["Ethernet1/48", "Ethernet2/1", "Ethernet2/2"]
        assert names[-2:] == ["Ethernet2/12", "mgmt0"]

    def test_a_93128tx_has_eight_ports_of_the_12_port_module(self) -> None:
        inventory = _compile(
            _N, None, {"model": "N9K-C93128TX", "modules": {"2": "N9K-M12PQ"}},
        )
        assert inventory.names(role="uplink") == _run(1, 8, "Ethernet2/")

    def test_the_cfp2_module_is_not_offered_in_a_93128tx(self) -> None:
        """Cisco's guide gives its two active ports in this switch two
        ways; rather than pick one, the bay does not take it."""
        family, model = REGISTRY.resolve(_N, "N9K-C93128TX")
        assert "N9K-M4PC-CFP2" not in model.bays["2"].accepts
        assert "N9K-M4PC-CFP2" not in family.modules
        with pytest.raises(dm.DeploymentError):
            _compile(
                _N, None, {"model": "N9K-C93128TX", "modules": {"2": "N9K-M4PC-CFP2"}},
            )

    def test_the_gx2s_sfp_plus_ports_follow_its_uplinks(self) -> None:
        inventory = _compile(_N, None, {"model": "N9K-C9364D-GX2A"})
        assert [(p.name, p.role, p.cage) for p in inventory.ports[-4:]] == [
            ("Ethernet1/64", "uplink", "qsfp-dd"),
            ("Ethernet1/65", "access", "sfp+"),
            ("Ethernet1/66", "access", "sfp+"),
            ("mgmt0", "mgmt", "rj45"),
        ]

    def test_the_mode_says_what_is_not_modelled(self) -> None:
        for family in self.FAMILIES:
            caveat = family.modes["standalone"].caveat
            assert "broken out" in caveat and "vPC" in caveat, family.key


class TestCiscoIosXr:
    #: Every part number of the IOS XR families -> its model, typed by
    #: hand from Cisco's lists of each router's variants.  The -A and -D
    #: variants (AC and DC power) list the same ports.
    PARTS = {
        "N540-24Z8Q2C-SYS": "N540-24Z8Q2C-SYS",
        "N540X-ACC-SYS": "N540-24Z8Q2C-SYS",
        "N540-ACC-SYS": "N540-24Z8Q2C-SYS",
        "N540-28Z4C-SYS-A": "N540-28Z4C-SYS-A",
        "N540-28Z4C-SYS-D": "N540-28Z4C-SYS-A",
        "N540-12Z20G-SYS-A": "N540-12Z20G-SYS-A",
        "N540-12Z20G-SYS-D": "N540-12Z20G-SYS-A",
        "N540X-12Z16G-SYS-A": "N540X-12Z16G-SYS-A",
        "N540X-12Z16G-SYS-D": "N540X-12Z16G-SYS-A",
        "N540X-16Z4G8Q2C-A": "N540X-16Z4G8Q2C-A",
        "N540X-16Z4G8Q2C-D": "N540X-16Z4G8Q2C-A",
        "N540X-16Z8Q2C-D": "N540X-16Z8Q2C-D",
        "N540X-6Z18G-SYS-A": "N540X-6Z18G-SYS-A",
        "N540X-6Z18G-SYS-D": "N540X-6Z18G-SYS-A",
        "N540X-4Z14G2Q-A": "N540X-4Z14G2Q-A",
        "N540X-4Z14G2Q-D": "N540X-4Z14G2Q-A",
        "N540X-6Z6G-SYS": "N540X-6Z6G-SYS",
        "N540-24Q2C2DD-SYS": "N540-24Q2C2DD-SYS",
        "NCS-5501-SE": "NCS-5501-SE",
        "NCS-55A1-36H-S": "NCS-55A1-36H-S",
        "NCS-55A1-36H-SE-S": "NCS-55A1-36H-S",
        "8201-SYS": "8201-SYS",
    }

    #: Routers the family files say are not modelled.  Each is named
    #: there, so that nobody adds it by guessing, and none resolves.
    NOT_MODELLED = (
        "N540X-8Z16G-SYS-A", "N540-24Q8L2DD-SYS", "NCS-5501", "NCS-5502", "NCS-5502-SE",
        "NCS-55A1-24H", "NCS-55A1-48Q6H", "NCS-55A1-24Q6H-S", "8201-32FH", "8201-24H8FH",
        "8202", "8202-32FH-M", "8212-48FH-M",
    )

    def _models(self) -> list[ModelDef]:
        return [model for family, model in _every_model() if family.vendor == _XR]

    def test_every_part_number_is_its_model(self) -> None:
        for sku, key in self.PARTS.items():
            hit = REGISTRY.resolve(_XR, sku)
            assert hit is not None and hit[1].model == key, (sku, key)
        assert {sku for model in self._models() for sku in model.skus} == set(self.PARTS)

    def test_what_is_not_modelled_is_said_and_does_not_resolve(self) -> None:
        said = "\n".join(
            path.read_text(encoding="utf-8") for path in FAMILY_FILES
            if path.name.startswith(f"{_XR}_")
        )
        for pid in self.NOT_MODELLED:
            assert REGISTRY.resolve(_XR, pid) is None, pid
            assert re.search(rf"(?<![\w-]){re.escape(pid)}(?![\w-])", said), pid

    def test_an_uplink_is_of_the_models_fastest_class_of_cage(self) -> None:
        """The QSFP-class ports where a router has any, otherwise the
        ports of its top speed: the role says which ports are the
        fastest, nothing about how a router is cabled."""
        for model in self._models():
            qsfp = any(group.cage.startswith("qsfp") for group in model.ports)
            top = max(SPEED_RANK[group.speed] for group in model.ports)
            for group in model.ports:
                fastest = (
                    group.cage.startswith("qsfp") if qsfp
                    else SPEED_RANK[group.speed] == top
                )
                assert (group.role == "uplink") == fastest, (model.model, group.prefix)

    def test_the_management_port_is_the_codecs(self) -> None:
        identity = get_codec(_XR).classify_port_name("MgmtEth0/RP0/CPU0/0")
        assert identity.kind == "mgmt"

    def test_the_mode_says_what_is_not_modelled(self) -> None:
        for family in REGISTRY.families.values():
            if family.vendor != _XR:
                continue
            caveat = family.modes["standalone"].naming.caveat
            assert "follows the optic" in caveat and "declare each router" in caveat, family.key


class TestMikroTikRouterOs:
    #: Every part number of the RouterOS families -> its model, typed by
    #: hand from MikroTik's product pages.  The key is the name RouterOS
    #: prints on its `# model =` line; the product code adds -RM or -IN.
    PARTS = {
        "CRS305-1G-4S+": "CRS305-1G-4S+",
        "CRS305-1G-4S+IN": "CRS305-1G-4S+",
        "CRS309-1G-8S+": "CRS309-1G-8S+",
        "CRS309-1G-8S+IN": "CRS309-1G-8S+",
        "CRS317-1G-16S+": "CRS317-1G-16S+",
        "CRS317-1G-16S+RM": "CRS317-1G-16S+",
        "CRS310-8G+2S+": "CRS310-8G+2S+",
        "CRS310-8G+2S+IN": "CRS310-8G+2S+",
        "CRS326-24G-2S+": "CRS326-24G-2S+",
        "CRS326-24G-2S+RM": "CRS326-24G-2S+",
        "CRS328-24P-4S+": "CRS328-24P-4S+",
        "CRS328-24P-4S+RM": "CRS328-24P-4S+",
        "CRS326-24S+2Q+": "CRS326-24S+2Q+",
        "CRS326-24S+2Q+RM": "CRS326-24S+2Q+",
        "CRS354-48G-4S+2Q+": "CRS354-48G-4S+2Q+",
        "CRS354-48G-4S+2Q+RM": "CRS354-48G-4S+2Q+",
        "CRS354-48P-4S+2Q+": "CRS354-48P-4S+2Q+",
        "CRS354-48P-4S+2Q+RM": "CRS354-48P-4S+2Q+",
        "CRS504-4XQ": "CRS504-4XQ",
        "CRS504-4XQ-IN": "CRS504-4XQ",
        "CRS510-8XS-2XQ": "CRS510-8XS-2XQ",
        "CRS510-8XS-2XQ-IN": "CRS510-8XS-2XQ",
        "CRS518-16XS-2XQ": "CRS518-16XS-2XQ",
        "CRS518-16XS-2XQ-RM": "CRS518-16XS-2XQ",
        "CCR2004-1G-12S+2XS": "CCR2004-1G-12S+2XS",
        "CCR2004-16G-2S+": "CCR2004-16G-2S+",
        "CCR2216-1G-12XS-2XQ": "CCR2216-1G-12XS-2XQ",
    }

    #: Devices the family files say are not modelled.  Each is named
    #: there, so that nobody adds it by guessing, and none resolves.
    NOT_MODELLED = (
        "CRS312-4C+8XG", "CRS328-4C-20S-4S+", "CRS326-4C+20G+2Q+", "CRS520-4XS-16XQ",
        "CRS504-4XQ-OUT", "CCR2116-12G-4S+", "CCR2004-16G-2S+PC", "CCR2004-1G-2XS-PCIe",
    )

    #: A token of a MikroTik product name -> the ports it counts, as
    #: (speed, cage, PoE): ``24P`` is 24 Gigabit PoE-out ports, ``8G+``
    #: eight 2.5 Gigabit ones, ``XS`` and ``XQ`` 25G SFP28 and 100G
    #: QSFP28.  A 10/100 port is in no token.
    TOKENS = {
        "G": ("gig", "rj45", False),
        "P": ("gig", "rj45", True),
        "G+": ("2.5gig", "rj45", False),
        "S+": ("10gig", "sfp+", False),
        "XS": ("25gig", "sfp28", False),
        "Q+": ("40gig", "qsfp+", False),
        "XQ": ("100gig", "qsfp28", False),
    }
    _TOKEN = re.compile(r"(\d+)(G\+|XS|XQ|S\+|Q\+|G|P)")

    def _models(self) -> list[ModelDef]:
        return [model for family, model in _every_model() if family.vendor == _MT]

    def test_every_part_number_is_its_model(self) -> None:
        for sku, key in self.PARTS.items():
            hit = REGISTRY.resolve(_MT, sku)
            assert hit is not None and hit[1].model == key, (sku, key)
        assert {sku for model in self._models() for sku in model.skus} == set(self.PARTS)

    def test_what_is_not_modelled_is_said_and_does_not_resolve(self) -> None:
        said = "\n".join(
            path.read_text(encoding="utf-8") for path in FAMILY_FILES
            if path.name.startswith(f"{_MT}_")
        )
        for pid in self.NOT_MODELLED:
            assert REGISTRY.resolve(_MT, pid) is None, pid
            assert re.search(rf"(?<![\w-]){re.escape(pid)}(?![\w-])", said), pid

    def test_the_name_counts_every_port_but_a_10_100_one(self) -> None:
        """``CRS354-48G-4S+2Q+`` is 48 Gigabit, four SFP+ and two QSFP+
        ports, and its 10/100 port is in no token.  A group of the
        wrong count, speed, cage or PoE fails here."""
        for model in self._models():
            rest = model.model.split("-", 1)[1]
            assert re.fullmatch(r"(?:-?\d+(?:G\+|XS|XQ|S\+|Q\+|G|P))+", rest), model.model
            named: dict[tuple, int] = {}
            for count, token in self._TOKEN.findall(rest):
                named[self.TOKENS[token]] = named.get(self.TOKENS[token], 0) + int(count)
            panel: dict[tuple, int] = {}
            for group in model.ports:
                if group.speed != "fast":
                    kind = (group.speed, group.cage, group.poe)
                    panel[kind] = panel.get(kind, 0) + group.count
            assert panel == named, model.model

    def test_an_uplink_is_of_the_models_fastest_class_of_cage(self) -> None:
        """The QSFP-class ports where a device has any, otherwise the
        ports of its top speed; the management port is neither."""
        for model in self._models():
            data = [group for group in model.ports if group.role != "mgmt"]
            qsfp = any(group.cage.startswith("qsfp") for group in data)
            top = max(SPEED_RANK[group.speed] for group in data)
            for group in data:
                fastest = (
                    group.cage.startswith("qsfp") if qsfp
                    else SPEED_RANK[group.speed] == top
                )
                assert (group.role == "uplink") == fastest, (model.model, group.prefix)

    def test_the_management_port_is_one_ethernet_port_apart(self) -> None:
        """A 10/100 port is never a switch port here, and a Gigabit
        management port is the ``1G`` of a name like ``CRS305-1G-4S+``:
        the model's only copper port."""
        for model in self._models():
            assert all(
                group.role == "mgmt" for group in model.ports if group.speed == "fast"
            ), model.model
            mgmt = [group for group in model.ports if group.role == "mgmt"]
            if not mgmt:
                continue
            (group,) = mgmt
            assert (group.count, group.prefix, group.cage) == (1, "ether", "rj45"), model.model
            if group.speed != "fast":
                assert group.speed == "gig" and "-1G-" in model.model, model.model
                assert [g for g in model.ports if g.prefix == "ether"] == [group], model.model

    def test_the_model_line_of_an_export_is_the_key(self) -> None:
        """A RouterOS export prints ``# model = CRS310-8G+2S+``, with no
        -IN: that is the key a device is declared by.  The RouterBOARD
        routers of the other committed exports are not modelled."""
        resolved = {}
        for path in sorted((REPO_ROOT / "tests/fixtures/real/mikrotik").glob("*.rsc")):
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("# model = "):
                    hit = REGISTRY.resolve(_MT, line.removeprefix("# model = "))
                    resolved[path.name] = hit[1].model if hit else None
        assert resolved == {
            "ntc_ip_address_export.rsc": None,
            "routeros_diff_verbose_export.rsc": None,
            "user_contrib_crs310_ros7.rsc": "CRS310-8G+2S+",
        }

    def test_the_mode_says_what_is_not_modelled(self) -> None:
        for family in REGISTRY.families.values():
            if family.vendor != _MT:
                continue
            caveat = family.modes["standalone"].naming.caveat
            assert "broken out" in caveat and "default-name" in caveat, family.key
            assert "RouterOS names no member and no slot" in caveat, family.key


class TestFortiGate:
    #: Every part number of the FortiGate family -> its model, typed by
    #: hand: Fortinet's model names, a 61F and a 101E being the 60F and
    #: the 100E with internal storage, and the token a configuration's
    #: `#config-version=` line opens with on the two models a committed
    #: configuration shows (FGT70G, FG100E).
    PARTS = {
        "FG-40F": "FG-40F",
        "FG-60F": "FG-60F",
        "FG-61F": "FG-60F",
        "FG-70G": "FG-70G",
        "FG-71G": "FG-70G",
        "FGT70G": "FG-70G",
        "FG-100E": "FG-100E",
        "FG-101E": "FG-100E",
        "FG100E": "FG-100E",
    }

    #: Devices the family file says are not modelled.  Each is named
    #: there, so that nobody adds it by guessing, and none resolves.
    NOT_MODELLED = (
        "FWF-40F", "FWF-60F", "FWF-61F", "40F-3G4G", "70G-POE", "100EF", "140E-POE",
    )

    def _models(self) -> list[ModelDef]:
        return [model for family, model in _every_model() if family.vendor == _FG]

    def test_every_part_number_is_its_model(self) -> None:
        for sku, key in self.PARTS.items():
            hit = REGISTRY.resolve(_FG, sku)
            assert hit is not None and hit[1].model == key, (sku, key)
        assert {sku for model in self._models() for sku in model.skus} == set(self.PARTS)

    def test_what_is_not_modelled_is_said_and_does_not_resolve(self) -> None:
        said = "\n".join(
            path.read_text(encoding="utf-8") for path in FAMILY_FILES
            if path.name.startswith(f"{_FG}_")
        )
        for pid in self.NOT_MODELLED:
            assert REGISTRY.resolve(_FG, pid) is None, pid
            assert REGISTRY.resolve(_FG, f"FG-{pid}") is None, pid
            assert re.search(rf"(?<![\w-]){re.escape(pid)}(?![\w-])", said), pid

    def test_a_token_no_configuration_shows_is_not_listed(self) -> None:
        """A 40F's or a 60F's token is in no committed configuration
        and in no Fortinet document read, so neither is guessed."""
        for token in ("FGT40F", "FG40F", "FGT60F", "FG60F", "FGT100E", "FG70G"):
            assert REGISTRY.resolve(_FG, token) is None, token

    def test_every_port_is_gigabit_copper_but_the_100es_shared_two(self) -> None:
        """Every port of these four panels is a Gigabit RJ45 port; a
        100E's port15 and port16 each share a GE SFP cage, one at a
        time, and no port of these models gives PoE."""
        for model in self._models():
            inventory = _compile(_FG, "standalone", {"model": model.model})
            for port in inventory.ports:
                shared = model.model == "FG-100E" and port.name in ("port15", "port16")
                assert port.speed == "gig", (model.model, port.name)
                assert port.cage == ("combo" if shared else "rj45"), (model.model, port.name)
                assert not port.poe, (model.model, port.name)
