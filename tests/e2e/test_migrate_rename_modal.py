"""
E2E tests for the Tier 3 port-rename modal on /migrate.

Covers:
  * Modal open/close + visibility gating (button only appears after a
    translation that produced port-rename diagnostics)
  * Collapsible per-kind sections render
  * User override applied to a row updates the live preview
  * Collision detection disables the Apply button
  * Apply button re-runs translation with rename_map; output
    re-renders with the new names
"""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.drawn import (
    alike,
    choose_override,
    ink,
    override_options,
    painted_background,
    painted_token,
    png_pixels,
    shot,
    token_ink,
)
from tests.e2e.helpers import MigratePage

pytestmark = pytest.mark.e2e

#: What the banner and the notice above the table are painted on.
TOP = "#mig-rename-modal-top"


_CISCO_SRC = """hostname test-sw
!
vlan 10
 name users
!
interface GigabitEthernet1/0/1
 switchport mode access
 switchport access vlan 10
!
interface GigabitEthernet1/0/2
 channel-group 1 mode active
!
interface Port-channel1
 switchport mode trunk
 switchport trunk allowed vlan 10
!
interface Loopback0
 ip address 1.1.1.1 255.255.255.255
!
end
"""


@pytest.fixture()
def migrate_with_cisco_to_aruba(page: Page, live_server_url: str):
    """Open /migrate, run a Cisco→Aruba translation, return a
    MigratePage instance on the results view."""
    mp = MigratePage(page)
    page.goto(live_server_url + "/migrate")
    mp.source_select.wait_for(state="visible", timeout=5_000)
    mp.pick_source("cisco_iosxe_cli")
    mp.pick_target("aruba_aoss")
    mp.fill_raw(_CISCO_SRC)
    mp.submit_and_wait()
    return mp


class TestRenameModalVisibility:
    def test_button_hidden_on_fresh_page(self, page: Page, live_server_url: str):
        page.goto(live_server_url + "/migrate")
        btn = page.locator('[data-testid="migrate-rename-open-btn"]')
        # Button is present in DOM but style="display:none" hides it.
        expect(btn).to_be_hidden()

    def test_button_appears_after_translation_with_renames(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        btn = page.locator('[data-testid="migrate-rename-open-btn"]')
        expect(btn).to_be_visible()

    def test_modal_opens_and_closes(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        modal = page.locator('[data-testid="migrate-rename-modal"]')
        expect(modal).to_be_visible()
        # Close via the X button.
        page.locator('[data-testid="migrate-rename-modal-close"]').click()
        expect(modal).to_be_hidden()


class TestRenameModalContent:
    def test_table_shows_physical_section_with_renamed_ports(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        physical = page.locator(
            '[data-testid="migrate-rename-section-physical"]'
        )
        expect(physical).to_be_visible()
        # Rows are keyed by source port name.
        gi1_row = page.locator(
            '[data-testid="migrate-rename-row-GigabitEthernet1/0/1"]'
        )
        expect(gi1_row).to_be_visible()
        # Row contains the auto-target cell showing "1/1".
        expect(gi1_row).to_contain_text("1/1")


class TestRenameModalApply:
    def test_override_updates_preview_and_apply_regenerates_output(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # Override Gi1/0/1 → "1/42".  The physical section uses
        # free-form input when no target profile is picked.
        override_input = page.locator(
            '[data-testid="migrate-rename-override-GigabitEthernet1/0/1"]'
        )
        override_input.fill("1/42")
        # Preview pane shows the override.
        preview = page.locator('[data-testid="migrate-rename-preview"]')
        expect(preview).to_contain_text("1/42")
        # Apply → pipeline re-runs.
        page.locator('[data-testid="migrate-rename-apply-btn"]').click()
        # Wait for the status text to update.
        status = page.locator('[data-testid="migrate-rename-status"]')
        expect(status).to_contain_text("Applied", timeout=5_000)
        # Main output pane reflects the override.
        page.locator('[data-testid="migrate-rename-modal-close"]').click()
        output = page.locator('[data-testid="migrate-output"]')
        expect(output).to_contain_text("1/42")


class TestRenameModalDrop:
    """Dropping an interface removes it from the rendered output.

    Two paths:
      * Auto-drop (default) — the server leaves out a name the target
        has no form for (a tunnel, on AOS-S) before render.  The
        rendered output is already without it; the modal shows the
        row as "auto-dropped", with a link that keeps it instead.
        A loopback is not one of these on AOS-S, which has loopback
        interfaces of its own.
      * Explicit drop — operator clicks the row's drop link to
        remove a name that would otherwise auto-translate.
    """

    def test_a_loopback_is_renamed_not_dropped(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        # ``Loopback0`` is AOS-S loopback 0 (a loopback keeps its
        # number) and is rendered with its address, which AOS-S takes
        # with no mask; the job drops nothing for this config.  (That
        # the source name is not in the output says nothing: no AOS-S
        # output has it.)
        output = page.locator('[data-testid="migrate-output"]')
        rendered = (output.text_content() or "").splitlines()
        assert "interface loopback 0" in rendered
        assert "   ip address 1.1.1.1" in rendered
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # Its row says so.  (A section with nothing to attend to
        # starts folded, so the row is read, not looked for on screen.)
        row = page.locator('[data-testid="migrate-rename-row-Loopback0"]')
        expect(row).to_have_count(1)
        assert "has-auto-drop" not in (row.get_attribute("class") or "").split()
        expect(
            page.locator('[data-testid="migrate-rename-auto-Loopback0"]')
        ).to_have_text("loopback0")
        expect(
            page.locator('[data-testid="migrate-rename-drop-Loopback0"]')
        ).to_have_text("drop")

    def test_a_name_with_no_target_form_is_dropped(
        self, page: Page, live_server_url: str,
    ):
        # A tunnel has no AOS-S form.  The server leaves it out before
        # render, without any action of the operator's; its row says
        # it was dropped, and its link offers to keep the name.
        mp = MigratePage(page)
        page.goto(live_server_url + "/migrate")
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("cisco_iosxe_cli")
        mp.pick_target("aruba_aoss")
        mp.fill_raw(_CISCO_SRC.replace(
            "end\n", "interface Tunnel0\n ip address 10.9.9.1 255.255.255.252\n!\nend\n",
        ))
        mp.submit_and_wait()
        output = page.locator('[data-testid="migrate-output"]')
        rendered = output.text_content() or ""
        assert "interface loopback 0" in rendered.splitlines()
        assert "tunnel" not in rendered.lower() and "10.9.9.1" not in rendered
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        row = page.locator('[data-testid="migrate-rename-row-Tunnel0"]')
        expect(row).to_have_count(1)
        assert "has-auto-drop" in (row.get_attribute("class") or "").split()
        expect(
            page.locator('[data-testid="migrate-rename-auto-Tunnel0"]')
        ).to_have_text("(auto-dropped \u2014 won't render)")
        expect(
            page.locator('[data-testid="migrate-rename-drop-Tunnel0"]')
        ).to_have_text("keep verbatim")

    def test_explicit_drop_link_removes_interface(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        # Drop a source that WOULD auto-translate (Gi1/0/1 → 1/1);
        # user explicitly says "don't render this".
        output = page.locator('[data-testid="migrate-output"]')
        # Before the drop the port is rendered: its place in the VLAN.
        # (It has no stanza of its own, as on the device: enabled and
        # unnamed, it has nothing to say in one.)
        rendered = (output.text_content() or "").splitlines()
        assert "   untagged 1/1" in rendered and "interface 1/1" not in rendered
        assert "trunk 1/2 trk1 lacp" in rendered
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        drop_link = page.locator(
            '[data-testid="migrate-rename-drop-GigabitEthernet1/0/1"]'
        )
        expect(drop_link).to_be_visible()
        # For rows that auto-translated successfully, link says "drop"
        # -- and once dropped, the same link undoes it.
        expect(drop_link).to_have_text("drop")
        drop_link.click()
        expect(drop_link).to_have_text("un-drop")
        summary = page.locator('[data-testid="migrate-rename-summary"]')
        expect(summary).to_contain_text("1 drop")
        page.locator('[data-testid="migrate-rename-apply-btn"]').click()
        expect(
            page.locator('[data-testid="migrate-rename-status"]')
        ).to_contain_text("Applied", timeout=5_000)
        page.locator('[data-testid="migrate-rename-modal-close"]').click()
        # The source name is never in an AOS-S output; what the drop
        # takes out is the port's target-side membership, the one
        # line that named it.  (Whole lines: "1/1" alone is also the
        # start of other names.)
        rendered = (output.text_content() or "").splitlines()
        assert "interface 1/1" not in rendered
        assert "   untagged 1/1" not in rendered
        assert not [line for line in rendered if "1/1" in line.replace(",", " ").split()]
        # ... and the port beside it is where it was.
        assert "trunk 1/2 trk1 lacp" in rendered


class TestRenameModalTargetProfileTwoStage:
    """Target profile selector is two-stage: Vendor dropdown first,
    then Model dropdown filtered to that vendor's profiles.  Tests
    the initial state, vendor-picks-gate-models behaviour, and that
    selecting a model drives the per-row dropdown options."""

    def test_model_disabled_until_vendor_picked(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        vendor = page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        )
        model = page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        )
        expect(vendor).to_be_visible()
        expect(model).to_be_visible()
        # The vendor auto-suggests "aruba_aoss" because the target
        # codec is aruba_aoss, so the model dropdown becomes active
        # on modal open.  Verify by resetting to "(none)" and
        # confirming model disables.
        vendor.select_option(value="")
        expect(model).to_be_disabled()

    def test_vendor_pick_populates_model_options(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        vendor = page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        )
        vendor.select_option(value="aruba_aoss")
        model = page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        )
        # Model dropdown now contains all Aruba AOS-S profiles we shipped.
        options = model.locator("option").all_text_contents()
        assert any("2930F-48G-PoE+" in o for o in options)
        assert any("3810M-48G-PoE" in o for o in options)
        # The CX 6300M runs AOS-CX and is no longer offered here.
        assert not any("6300M" in o for o in options), options

    def test_aoscx_profile_offers_lag_names_the_codec_accepts(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """The CX 6300M is filed under Aruba AOS-CX, and its LAG
        options are spelled the way AOS-CX writes them -- ``lag 1``,
        with a space.  The modal builds the option as prefix + number,
        so this proves the profile's trailing-space prefix survives the
        loader, the API and the option value: ``lag1`` is not a LAG
        name the aruba_aoscx codec recognises."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoscx")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="6300M-48G-PoE4-SFP56")
        values = [value for value, _text in override_options(page, "Port-channel1")]
        assert "lag 1" in values and "lag 256" in values, values[:6]
        assert "lag1" not in values
        # Access rows are offered member/slot/port names.
        access_values = [
            value for value, _text in override_options(page, "GigabitEthernet1/0/1")
        ]
        assert "1/1/1" in access_values and "1/1/48" in access_values
        assert "1/A1" not in access_values

    def test_junos_profile_offers_lags_from_ae0(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Junos numbers its LAGs from 0 (``ae0``), and its profiles say
        so with ``first: 0``.  Offered from 1, ``ae0`` was not among the
        options and was marked as a name the profile does not have."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="juniper_junos")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="EX4300-48T")
        values = [value for value, _text in override_options(page, "Port-channel1")]
        lags = {v for v in values if re.fullmatch(r"ae\d+", v)}
        assert {"ae0", "ae127"} <= lags, sorted(lags)[:3]
        assert "ae128" not in lags
        assert len(lags) == 128


class TestRenameModalOrphanedOverride:
    """When the operator sets an override under one target profile,
    then switches profiles, their override value might not exist in
    the new profile's port list.  The UI preserves the override and
    surfaces it as a ``(custom: X — not in profile)`` dropdown option
    so the operator can see and correct it."""

    def test_override_surfaces_as_custom_when_not_in_new_profile(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # Pick a profile and set an override on a physical port.
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoss")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="2930F-48G-PoEP")
        # Override GigabitEthernet1/0/1 → 12 (valid on the standalone
        # 2930F-48G-PoEP, whose ports are bare numbers).
        choose_override(page, "GigabitEthernet1/0/1", "12")
        # Now switch profile to one that has DIFFERENT port names
        # (Cisco uses GigabitEthernet1/0/N style).
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="cisco_iosxe")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="C9300-24UX")
        # The override of "12" doesn't exist in Cisco C9300-24UX
        # (ports are "TenGigabitEthernet1/0/N").  Dropdown should
        # surface it as "(custom: 12 — not in profile)".
        override = page.locator(
            '[data-testid="migrate-rename-override-GigabitEthernet1/0/1"]'
        )
        options_text = override.locator("option").all_text_contents()
        assert any(
            "custom: 12 " in o and "not in profile" in o
            for o in options_text
        ), f"expected orphaned-override custom option; got: {options_text}"


class TestRenameModalCollisionDetection:
    def test_same_target_on_two_sources_disables_apply(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # Set both Gi1/0/1 and Gi1/0/2 to the same target → collision.
        page.locator(
            '[data-testid="migrate-rename-override-GigabitEthernet1/0/1"]'
        ).fill("1/99")
        page.locator(
            '[data-testid="migrate-rename-override-GigabitEthernet1/0/2"]'
        ).fill("1/99")
        # Summary shows collisions.
        summary = page.locator('[data-testid="migrate-rename-summary"]')
        expect(summary).to_contain_text("collision")
        # Apply button is disabled.
        apply_btn = page.locator('[data-testid="migrate-rename-apply-btn"]')
        expect(apply_btn).to_be_disabled()


#: An AOS-S LAG as the device writes it: ``trk1`` where it is defined,
#: ``Trk1`` in its own interface stanza and in a VLAN's port list.
_AOSS_ONE_LAG = """; JL260A Configuration Editor; Created on release #WC.16.07.0002
hostname "sw"
trunk 51-52 trk1 lacp
interface Trk1
   name "uplink"
   exit
vlan 1
   name "DEFAULT_VLAN"
   untagged 1-50
   tagged Trk1
   exit
"""


class TestRenameModalAosSLag:
    """The two spellings of one LAG used to be two rows aimed at one
    target: both drawn as a collision, and an Apply button that stayed
    disabled until one of them was dropped -- for an AOS-S config that
    names a LAG outside its ``trunk`` line (a VLAN that lists it, its
    own ``interface`` stanza), onto any other vendor."""

    @pytest.mark.parametrize("target", ["juniper_junos", "cisco_iosxe_cli", "arista_eos", "aruba_aoss"])
    def test_a_lag_is_one_row_and_apply_works(
        self, page: Page, live_server_url: str, target: str,
    ):
        mp = MigratePage(page)
        page.goto(live_server_url + "/migrate")
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("aruba_aoss")
        mp.pick_target(target)
        mp.fill_raw(_AOSS_ONE_LAG)
        mp.submit_and_wait()
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # One row, under the name the config's ``trunk`` line gave it.  (A
        # section with nothing to attend to starts folded, so the row is
        # counted, not looked for on screen.)  Onto AOS-S itself the
        # job renames no name; the row is there all the same, drawn
        # from the job's list of the names that are no hardware port.
        expect(page.locator('[data-testid="migrate-rename-row-trk1"]')).to_have_count(1)
        expect(page.locator('[data-testid="migrate-rename-row-Trk1"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-rename-row-51"]')).to_have_count(1)
        expect(page.locator(".has-collision")).to_have_count(0)
        expect(page.locator('[data-testid="migrate-rename-summary"]')).not_to_contain_text("collision")
        expect(page.locator('[data-testid="migrate-rename-apply-btn"]')).to_be_enabled()


#: A Junos config with one port and a loopback.
_JUNOS_WITH_A_LOOPBACK = (
    "set system host-name r1\n"
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24\n"
    "set interfaces lo0 unit 0 family inet address 192.0.2.1/32\n"
)

#: A Junos config that is a loopback and nothing else: no port, no
#: VLAN, no user, no community.
_JUNOS_ONLY_A_LOOPBACK = (
    "set interfaces lo0 unit 0 family inet address 192.0.2.1/32\n"
)

#: A RouterOS 7 router with an address on its own loopback, ``lo``, and
#: on an empty bridge ``loopback0``.  On VyOS both are loopback 0, which
#: is ``lo`` there too: ``lo`` keeps its name and the bridge is put on it.
_ROS_LO_AND_A_BRIDGE_LOOPBACK = (
    "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n"
    "/interface bridge\n"
    "add name=loopback0\n"
    "/ip address\n"
    "add address=192.0.2.1/32 interface=lo network=192.0.2.1\n"
    "add address=192.0.2.2/32 interface=loopback0 network=192.0.2.2\n"
)

#: An EOS port-channel with two members.
_EOS_PORT_CHANNEL = """hostname sw
!
interface Port-Channel1
   description uplink
   switchport mode trunk
!
interface Ethernet1
   channel-group 1 mode active
!
interface Ethernet2
   channel-group 1 mode active
!
end
"""


#: An IOS-XE config whose VLAN interface and loopback have the same
#: names on EOS, beside two ports that have others.
_IOS_WITH_AN_SVI = """hostname sw
!
vlan 10
 name users
!
interface GigabitEthernet1/0/1
 switchport mode access
 switchport access vlan 10
!
interface GigabitEthernet1/0/2
 switchport mode access
 switchport access vlan 10
!
interface Vlan10
 ip address 10.10.0.1 255.255.255.0
!
interface Loopback0
 ip address 10.255.0.1 255.255.255.255
!
end
"""


def _tid(name: str) -> str:
    return f'[data-testid="{name}"]'


def _open_modal_on(page: Page, base: str, source: str, target: str, raw: str) -> None:
    mp = MigratePage(page)
    page.goto(base + "/migrate")
    mp.source_select.wait_for(state="visible", timeout=5_000)
    mp.pick_source(source)
    mp.pick_target(target)
    mp.fill_raw(raw)
    mp.submit_and_wait()
    page.locator(_tid("migrate-rename-open-btn")).click()
    expect(page.locator(_tid("migrate-rename-modal"))).to_be_visible()


def _apply(page: Page) -> dict:
    """Click Apply; return the body of the plan request it sent, once
    the answer is back."""
    with (
        page.expect_request("**/api/v1/migration/plan") as request,
        page.expect_response("**/api/v1/migration/plan"),
    ):
        page.locator(_tid("migrate-rename-apply-btn")).click()
    expect(page.locator(_tid("migrate-rename-status"))).to_contain_text("Applied", timeout=5_000)
    return json.loads(request.value.post_data or "{}")


def _sections(page: Page) -> list[str]:
    """The sections of the ports table, in the order they are drawn."""
    return page.locator(_tid("migrate-rename-sections") + " > details").evaluate_all(
        "els => els.map(e => e.getAttribute('data-testid'))"
    )


def _unfold(page: Page, kind: str) -> None:
    """Open the section of *kind* the way an operator does, if it is
    folded: a section with nothing to attend to starts that way
    unless it is the first, and every new job folds it again."""
    section = page.locator(_tid(f"migrate-rename-section-{kind}"))
    if not section.evaluate("el => el.open"):
        page.locator(_tid(f"migrate-rename-section-summary-{kind}")).click()
    expect(section).to_have_attribute("open", "")


class TestRenameModalNamesThatAreNoPort:
    """The table drew a row for a name the job renamed, for one a
    warning quoted, and for each hardware port.  A job from a vendor
    to itself renames no name and warns about none, so a LAG, a
    loopback or a VLAN interface had no row there, and could be
    renamed or dropped only by a request written by hand.  The job
    lists those names now, and each that nothing else gave a row
    has one, in a section of its own after the ports."""

    @pytest.mark.parametrize(
        ("codec", "raw", "name", "new_name", "line"),
        [
            ("aruba_aoss", _AOSS_ONE_LAG, "trk1", "trk7", "trunk 51-52 trk7 lacp"),
            ("juniper_junos", _JUNOS_WITH_A_LOOPBACK, "lo0", "lo1",
             "set interfaces lo1 unit 0 family inet address 192.0.2.1/32"),
            ("arista_eos", _EOS_PORT_CHANNEL, "Port-Channel1", "Port-Channel7",
             "channel-group 7 mode active"),
        ],
        ids=["aruba_aoss", "juniper_junos", "arista_eos"],
    )
    def test_it_has_one_row_and_apply_renames_it(
        self, page: Page, live_server_url: str,
        codec: str, raw: str, name: str, new_name: str, line: str,
    ):
        _open_modal_on(page, live_server_url, codec, codec, raw)
        expect(page.locator(_tid(f"migrate-rename-row-{name}"))).to_have_count(1)
        # In the section for such names, which is drawn after the ports.
        section = page.locator(_tid("migrate-rename-section-other"))
        row = section.locator(_tid(f"migrate-rename-row-{name}"))
        expect(row).to_have_count(1)
        drawn = _sections(page)
        assert drawn[0] == "migrate-rename-section-physical"
        assert drawn[-1] == "migrate-rename-section-other", drawn
        # It is folded while a section above it has rows; an operator opens it.
        expect(section).not_to_have_attribute("open", "")
        _unfold(page, "other")
        expect(row).to_be_visible()
        expect(page.locator(_tid(f"migrate-rename-auto-{name}"))).to_have_text("(unchanged)")
        # The controls every row has, typed into as a person types.
        override = page.locator(_tid(f"migrate-rename-override-{name}"))
        override.click()
        override.press_sequentially(new_name)
        expect(override).to_have_value(new_name)
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()
        body = _apply(page)
        assert body["port_rename_map"] == {name: new_name}
        expect(page.locator(_tid("migrate-output"))).to_contain_text(line)
        # Still one row: the job now lists the name as renamed, and it
        # is not drawn a second time for being in the other list too.
        expect(page.locator(_tid(f"migrate-rename-row-{name}"))).to_have_count(1)
        expect(page.locator(_tid("migrate-rename-section-other"))).to_have_count(0)

    def test_it_can_be_dropped_and_kept_again(self, page: Page, live_server_url: str):
        """The link beside the field goes through its three states on
        such a row as on any other."""
        _open_modal_on(page, live_server_url, "aruba_aoss", "aruba_aoss", _AOSS_ONE_LAG)
        _unfold(page, "other")
        link = page.locator(_tid("migrate-rename-drop-trk1"))
        expect(link).to_have_text("drop")
        link.click()
        expect(link).to_have_text("un-drop")
        assert _apply(page)["port_rename_map"] == {"trk1": None}
        output = page.locator(_tid("migrate-output"))
        expect(output).not_to_contain_text("trunk 51-52")
        # The job no longer has the LAG, and the row is still there to
        # take it back by.  Un-dropped, it shows what the job on
        # screen did with the name, and offers to keep it.
        _unfold(page, "other")
        expect(link).to_have_text("un-drop")
        link.click()
        expect(link).to_have_text("keep verbatim")
        link.click()
        assert _apply(page)["port_rename_map"] == {"trk1": "trk1"}
        expect(output).to_contain_text("trunk 51-52 trk1 lacp")

    def test_one_loopback_is_enough_to_open_it(
        self, page: Page, live_server_url: str,
    ):
        """The button needed a rename, a warning, a VLAN, a user, a
        community or a hardware port.  A name that is none of them
        is enough: it has a row to rename it by."""
        mp = MigratePage(page)
        page.goto(live_server_url + "/migrate")
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("juniper_junos")
        mp.pick_target("juniper_junos")
        mp.fill_raw(_JUNOS_ONLY_A_LOOPBACK)
        mp.submit_and_wait()
        button = page.locator(_tid("migrate-rename-open-btn"))
        expect(button).to_be_visible()
        button.click()
        # The only section there is, so it is open.
        assert _sections(page) == ["migrate-rename-section-other"]
        expect(page.locator(_tid("migrate-rename-row-lo0"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-table-empty"))).to_be_hidden()
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text("1")

    @pytest.mark.parametrize("target", ["juniper_junos", "cisco_iosxe_cli", "arista_eos"])
    def test_a_name_with_a_row_gets_no_second(
        self, page: Page, live_server_url: str, target: str,
    ):
        """There the job renames the LAG, which gives it its row among
        the link aggregations.  It is in the list of names that are
        no port as well, and is not drawn again for that."""
        _open_modal_on(page, live_server_url, "aruba_aoss", target, _AOSS_ONE_LAG)
        expect(page.locator(_tid("migrate-rename-row-trk1"))).to_have_count(1)
        expect(
            page.locator(_tid("migrate-rename-section-lag")).locator(_tid("migrate-rename-row-trk1"))
        ).to_have_count(1)
        expect(page.locator(_tid("migrate-rename-section-other"))).to_have_count(0)
        # The rail counts the rows drawn: fifty-two ports and the LAG.
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text("53")

    def test_an_entry_on_its_name_holds_apply(self, page: Page, live_server_url: str):
        """The LAG keeps its name, which another row may not also
        take -- as for a port that keeps its name.  The summary
        counts the two rows, Apply is held and says why, and the
        section the LAG's row is in opens by itself."""
        _open_modal_on(page, live_server_url, "aruba_aoss", "aruba_aoss", _AOSS_ONE_LAG)
        apply = page.locator(_tid("migrate-rename-apply-btn"))
        expect(apply).to_be_enabled()
        override = page.locator(_tid("migrate-rename-override-5"))
        override.click()
        override.press_sequentially("trk1")
        expect(page.locator(_tid("migrate-rename-summary"))).to_contain_text("2 collisions")
        expect(apply).to_be_disabled()
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_contain_text(
            "two rows end on one target name (trk1)"
        )
        # Leaving the field redraws the table: both rows are marked.
        override.press("Tab")
        for name in ("5", "trk1"):
            expect(page.locator(_tid(f"migrate-rename-row-{name}"))).to_have_class(
                re.compile(r"\bhas-collision\b")
            )
        expect(page.locator(_tid("migrate-rename-section-other"))).to_have_attribute("open", "")
        expect(page.locator(_tid("migrate-rename-row-trk1"))).to_be_visible()

    def test_a_warning_quoting_one_is_on_its_row(
        self, page: Page, live_server_url: str,
    ):
        """RouterOS to VyOS: the bridge ``loopback0`` is put on
        ``lo``, which is the loopback's name there too, and the job
        warns that two names share it.  The name the warning quotes is
        where a rename ENDS, and such a name is taken for a target's
        and given no row -- unless the job says it is a source name,
        which for a loopback only the list of names that are no
        port does.  (A Junos unit of ``lo0`` was this example, and is
        a loopback of its own now; and then VyOS ``lo`` and ``dum0``
        onto RouterOS, where a loopback of another vendor is
        ``loopback<N>`` now.)"""
        _open_modal_on(
            page, live_server_url, "mikrotik_routeros", "vyos", _ROS_LO_AND_A_BRIDGE_LOOPBACK,
        )
        row = page.locator(_tid("migrate-rename-row-lo"))
        expect(row).to_have_count(1)
        expect(row).to_have_class(re.compile(r"\bhas-warning\b"))
        expect(page.locator(_tid("migrate-rename-row-loopback0"))).to_have_count(1)

    def test_the_rail_counts_its_row(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "aruba_aoss", "aruba_aoss", _AOSS_ONE_LAG)
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text("53")
        expect(
            page.locator(_tid("migrate-rename-section-summary-other"))
        ).to_contain_text("Other names in the config")

    def test_kept_across_vendors_it_has_a_row(
        self, page: Page, live_server_url: str,
    ):
        """IOS-XE onto EOS renames the two ports and leaves
        ``Vlan10`` and ``Loopback0`` as they are: the same names on
        both platforms.  A name the job did not rename is in no
        list of renames and no warning quotes it -- on this job as
        on one from a vendor to itself.  So here too it has its row
        from the job's list of the names that are no port, in the
        section after the ports, whatever else the job renamed."""
        _open_modal_on(
            page, live_server_url, "cisco_iosxe_cli", "arista_eos", _IOS_WITH_AN_SVI,
        )
        # The job did rename something: a port's row shows where it went.
        expect(
            page.locator(_tid("migrate-rename-auto-GigabitEthernet1/0/1"))
        ).to_have_text("Ethernet1")
        section = page.locator(_tid("migrate-rename-section-other"))
        for name in ("Vlan10", "Loopback0"):
            expect(page.locator(_tid(f"migrate-rename-row-{name}"))).to_have_count(1)
            expect(section.locator(_tid(f"migrate-rename-row-{name}"))).to_have_count(1)
        assert _sections(page) == [
            "migrate-rename-section-physical", "migrate-rename-section-other",
        ]
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text("4")
        _unfold(page, "other")
        expect(page.locator(_tid("migrate-rename-row-Vlan10"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-auto-Vlan10"))).to_have_text("(unchanged)")
        # And the row does what a row does.
        override = page.locator(_tid("migrate-rename-override-Loopback0"))
        override.click()
        override.press_sequentially("Loopback7")
        assert _apply(page)["port_rename_map"] == {"Loopback0": "Loopback7"}
        output = page.locator(_tid("migrate-output"))
        expect(output).to_contain_text("interface Loopback7")
        expect(output).not_to_contain_text("interface Loopback0")

    @pytest.mark.parametrize("how", ["dropped", "renamed away"])
    def test_a_name_that_went_frees_its_name(
        self, page: Page, live_server_url: str, how: str,
    ):
        """A name holds its own name while it keeps it.  One the
        operator has dropped, or sent elsewhere, holds it no longer:
        another row may take the name, no collision is counted, and
        Apply sends both entries."""
        _open_modal_on(page, live_server_url, "aruba_aoss", "aruba_aoss", _AOSS_ONE_LAG)
        _unfold(page, "other")
        if how == "dropped":
            page.locator(_tid("migrate-rename-drop-trk1")).click()
            expect(page.locator(_tid("migrate-rename-drop-trk1"))).to_have_text("un-drop")
            sent = {"trk1": None, "5": "trk1"}
        else:
            lag = page.locator(_tid("migrate-rename-override-trk1"))
            lag.click()
            lag.press_sequentially("trk7")
            lag.press("Tab")
            sent = {"trk1": "trk7", "5": "trk1"}
        override = page.locator(_tid("migrate-rename-override-5"))
        override.click()
        override.press_sequentially("trk1")
        expect(override).to_have_value("trk1")
        summary = page.locator(_tid("migrate-rename-summary"))
        expect(summary).to_contain_text("override")
        expect(summary).not_to_contain_text("collision")
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_be_hidden()
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()
        # Leaving the field redraws the table: no row is marked.
        override.press("Tab")
        expect(page.locator(_tid("migrate-rename-row-5"))).to_have_class(
            re.compile(r"\bhas-override\b")
        )
        expect(page.locator(".has-collision")).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-collision-5"))).to_have_count(0)
        assert _apply(page)["port_rename_map"] == sent

    def test_a_fusion_nobody_typed_holds_nothing(
        self, page: Page, live_server_url: str,
    ):
        """RouterOS to VyOS once more: the translator itself puts
        ``loopback0`` on ``lo``, which keeps its name.  That is the job
        as it came back, and its row carries the warning.  It is not
        counted as a collision, though a name that keeps its name is
        tallied: only against an entry of the operator's own, or
        Apply would be held before anything was typed, and every
        other edit with it."""
        _open_modal_on(
            page, live_server_url, "mikrotik_routeros", "vyos", _ROS_LO_AND_A_BRIDGE_LOOPBACK,
        )
        expect(page.locator(_tid("migrate-rename-auto-loopback0"))).to_have_text("lo")
        summary = page.locator(_tid("migrate-rename-summary"))
        expect(summary).to_contain_text("auto")
        expect(summary).not_to_contain_text("collision")
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_be_hidden()
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()


# ---------------------------------------------------------------------------
# A job that is partial for its port names, with no devices declared
# ---------------------------------------------------------------------------

#: A Junos router: a port, the loopback, an ``irb`` and a ``vlan``
#: unit of one VLAN, and the management port.  Onto IOS-XE both units
#: are written ``Vlan100``, and the management port has no name there.
_JUNOS_NOT_SETTLED = """set system host-name r1
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24
set interfaces lo0 unit 0 family inet address 192.0.2.1/32
set interfaces irb unit 100 family inet address 192.0.2.65/26
set interfaces vlan unit 100 family inet address 192.0.2.2/32
set interfaces fxp0 unit 0 family inet address 198.51.100.9/24
"""

#: An NX-OS switch with its management port, which IOS-XE has no name for.
_NXOS_WITH_MGMT = """!Command: show running-config
version 9.3(11) Bios:version
hostname r1

interface Ethernet1/1
  no switchport
  ip address 10.1.0.1/24

interface mgmt0
  vrf member management
  ip address 192.0.2.9/24
"""

#: A VyOS router of two ports, each with a description and nothing
#: else: onto AOS-S both ``eth0`` and ``eth1`` are written ``1``.
_VYOS_TWO_PORTS = (
    "set system host-name r1\n"
    "set interfaces ethernet eth0 description one\n"
    "set interfaces ethernet eth1 description two\n"
)

#: Two IOS ports, to be sent to two spellings of one AOS-S name.
_IOS_TWO_PORTS = """!
version 17.9
hostname r1
!
interface GigabitEthernet1/0/1
 description one
!
interface GigabitEthernet1/0/2
 description two
!
end
"""

#: A Junos switch with a VRRP group that tracks the loopback as Junos
#: names it, by its unit: ``lo0.0`` where the interface is ``lo0``.
#: Both names end on ``Loopback0`` on EOS, and they are one interface.
#: (The VTEP's source was this example; the tree keeps it in the
#: loopback's own record now, and it stays for the output's
#: ``vxlan source-interface`` line.)
_JUNOS_UNIT_0_BESIDE_LO0 = """set system host-name r1
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24 vrrp-group 1 virtual-address 10.1.0.254
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24 vrrp-group 1 track interface lo0.0 priority-cost 10
set interfaces lo0 unit 0 family inet address 192.0.2.1/32
set switch-options vtep-source-interface lo0.0
set vlans VLAN100 vlan-id 100
set vlans VLAN100 vxlan vni 10100
"""

#: A Junos router with its management port, which IOS-XE has no name for.
_JUNOS_WITH_MGMT = """set system host-name r1
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24
set interfaces fxp0 unit 0 family inet address 198.51.100.9/24
"""

#: A Catalyst port, and the port of a virtual router: ``GigabitEthernet1``
#: has no slot, and the IOS-XE classifier does not read it.
_IOS_ONE_UNREAD = """!
version 17.9
hostname r1
!
interface GigabitEthernet1/0/1
 ip address 10.1.0.1 255.255.255.0
!
interface GigabitEthernet1
 ip address 10.2.0.1 255.255.255.0
!
end
"""

#: An access port, and a tunnel: a name AOS-S has no form for.
_IOS_WITH_A_TUNNEL = """!
version 17.9
hostname r1
!
interface GigabitEthernet1/0/1
 description one
!
interface Tunnel7
 ip address 10.77.0.1 255.255.255.0
!
end
"""

#: An IOS-XE switch with an address on ``BDI20``, the interface of a
#: bridge domain: a name its classifier does not read, and no name of
#: Junos.  (An AOS-S VLAN's ``Vlan20`` was this example, and is a
#: VLAN's interface of its own now, ``irb.20`` on Junos.)
_IOS_BDI = """!
version 17.9
hostname sw
!
interface GigabitEthernet1/0/1
 switchport access vlan 20
!
interface BDI20
 ip address 10.0.20.1 255.255.255.0
!
end
"""

#: A stacked AOS-S switch: ``1/1`` is an access port and ``1/A1`` a
#: port of the uplink module.  No other vendor's names have a letter
#: slot, so both are written as one port elsewhere.
_AOSS_TWO_ON_ONE = """; J9999A Configuration Editor; Created on release #WC.16.11.0001
hostname "sw"
vlan 1
   name "DEFAULT_VLAN"
   untagged 1/1-1/2,1/A1
   exit
"""

#: An AOS-S switch of two ports, each with a name and nothing else:
#: onto VyOS its ports are ``eth1`` and ``eth2``, and nothing is
#: listed.  (A VLAN on a port would make the job ``partial`` there, a
#: router having no VLAN membership.)
_AOSS_TWO_PORTS = """; J9999A Configuration Editor; Created on release #WC.16.11.0001
hostname "sw"
interface 1
   name "a"
   exit
interface 2
   name "b"
   exit
"""

#: A Junos router with an ``irb`` and a ``vlan`` unit of one VLAN: two
#: VLAN interfaces, one ``Vlan100`` on EOS.  (A unit of ``lo0`` was this
#: example, and is a loopback of its own now.)
_JUNOS_TWO_ON_VLAN100 = """set system host-name r1
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24
set interfaces irb unit 100 family inet address 192.0.2.65/26
set interfaces vlan unit 100 family inet address 192.0.2.2/32
"""

#: ... and the loopback, with a line that refers to it as Junos does,
#: by its unit (a VRRP track): ``lo0`` and ``lo0.0`` both end on
#: ``Loopback0``, and they are one interface.
_JUNOS_ONE_TWICE_AND_TWO_ON_ONE = _JUNOS_TWO_ON_VLAN100 + """\
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24 vrrp-group 1 virtual-address 10.1.0.254
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24 vrrp-group 1 track interface lo0.0 priority-cost 10
set interfaces lo0 unit 0 family inet address 192.0.2.1/32
"""

#: A port the IOS-XE classifier does not read, and a tunnel AOS-S has
#: no form for.  (The port has a description, not an address: AOS-S
#: holds no address on a port, and the line that says so would hold
#: the job whatever the names.)
_IOS_UNREAD_AND_A_TUNNEL = """!
version 17.9
hostname r1
!
interface GigabitEthernet1
 description uplink
!
interface Tunnel7
 ip address 10.77.0.1 255.255.255.0
!
end
"""

#: One lane of a broken-out port, and a tunnel: AOS-S has neither.
_IOS_A_LANE_AND_A_TUNNEL = """!
version 17.9
hostname r1
!
interface GigabitEthernet1/0/1
 description one
!
interface TenGigabitEthernet1/1/1/1
 description lane
!
interface Tunnel7
 ip address 10.77.0.1 255.255.255.0
!
end
"""

_TOP = "#mig-rename-modal-top"
_TABLE = "#mig-rename-sections"

_SENTENCE = (
    "Port names are not settled: 1 name(s) in the output received more "
    "than one source name, so the config of two interfaces is written as one."
)


def _status_line(page: Page) -> str:
    return page.locator(_tid("migrate-status-summary")).inner_text()


def _banner(page: Page) -> str:
    return page.locator(_tid("migrate-compatibility-banner")).inner_text()


def _strip(page: Page):
    return page.locator(_tid("migrate-rename-plan"))


def _edge(cell) -> tuple[int, int, int]:
    """The colour painted on the leading edge of a table cell: the bar
    a row that needs a decision carries there."""
    width, height, pixels = png_pixels(shot(cell))
    return pixels[(height // 2) * width + 1]


class TestRenameModalNamesNotSettled:
    """A job in which two source names ended on one name, or a port
    was dropped because the target has no name for it, is ``partial``
    with no devices declared.  The page says why, marks the rows it
    is about, and the job is ``completed`` once the operator has
    decided each of them -- read here from what is painted."""

    def test_the_page_says_why_and_it_is_settled(
        self, page: Page, live_server_url: str,
    ):
        _open_modal_on(
            page, live_server_url, "juniper_junos", "cisco_iosxe_cli", _JUNOS_NOT_SETTLED,
        )
        # Behind the modal, the page: the job's status and its sentence.
        assert "status: partial" in _status_line(page)
        assert _SENTENCE in _banner(page)
        assert "1 port(s) the target has no name for were dropped" in _banner(page)

        # In the modal, the strip: what was left unsettled, drawn as
        # what holds a job (two interfaces written as one).
        strip = _strip(page)
        expect(strip).to_be_visible()
        assert page.locator(_tid("migrate-rename-names-title")).inner_text() == (
            "Port names are not settled"
        )
        assert page.locator(_tid("migrate-rename-names-fused")).inner_text() == (
            "1 name of the output given more than one source name"
        )
        assert page.locator(_tid("migrate-rename-names-dropped")).inner_text() == (
            "1 port dropped: the target has no name for it"
        )
        assert page.locator(_tid("migrate-rename-names-pending")).inner_text() == (
            "1 needs your decision"
        )
        # A pair of devices would decide the port; the two VLAN
        # interfaces it would leave as they are, and the strip does
        # not send the operator there for them.
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip() == (
            "Give all but one of the rows that share a name a target of their "
            "own, or drop them. Give each dropped name a target, or drop it. "
            "Then Apply. Choosing both devices pairs the hardware ports among "
            "these by position; the other names need a decision either way."
        )
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-failed-bg"))
        # Each chip in the colour of what it says: two interfaces
        # written as one holds a job, a dropped port waits for a
        # decision.
        assert ink(page.locator(_tid("migrate-rename-names-fused"))) == token_ink(
            page, "--feedback-danger-text",
        )
        assert ink(page.locator(_tid("migrate-rename-names-dropped"))) == token_ink(
            page, "--feedback-warn-text",
        )

        # The rows it is about.  The two the job wrote as one
        # interface are drawn as a collision, each naming the other,
        # and counted on their section ...
        failed = painted_token(page, _TABLE, "--badge-failed-bg")
        for name, other in (("irb.100", "vlan.100"), ("vlan.100", "irb.100")):
            mark = page.locator(_tid(f"migrate-rename-collision-{name}"))
            expect(mark).to_be_visible()
            assert mark.inner_text() == "⛔"
            assert mark.get_attribute("title") == (
                f"Written as one interface (Vlan100) with: {other}"
            )
            assert alike(
                painted_background(page.locator(_tid(f"migrate-rename-source-{name}"))), failed,
            ), name
        shared = page.locator(_tid("migrate-rename-row-irb.100")).locator(
            "xpath=ancestor::details"
        )
        assert "2 collisions" in shared.locator("summary").inner_text()
        # The loopback, which nothing shares, is not one of them.
        expect(page.locator(_tid("migrate-rename-collision-lo0"))).to_have_count(0)
        # ... and they hold Apply, with the reason beside it.
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_disabled()
        assert page.locator(_tid("migrate-rename-apply-why")).inner_text() == (
            "Apply is held: two rows end on one target name (Vlan100) — give "
            "one another target, or drop it."
        )
        # ... and the dropped port asks for a decision: a mark, a bar
        # on the row's edge, and the count on its section.
        question = page.locator(_tid("migrate-rename-decision-fxp0"))
        expect(question).to_be_visible()
        assert question.inner_text() == "?"
        cell = page.locator(_tid("migrate-rename-source-fxp0"))
        assert alike(_edge(cell), token_ink(page, "--badge-partial-fg"), within=6)
        assert _edge(page.locator(_tid("migrate-rename-source-ge-0/0/1"))) != _edge(cell)
        assert page.locator(_tid("migrate-rename-auto-fxp0")).inner_text() == (
            "(auto-dropped — won't render)"
        )
        section = page.locator(_tid("migrate-rename-row-fxp0")).locator("xpath=ancestor::details")
        assert "1 needs a decision" in section.locator("summary").inner_text()

        # Deciding each.  One of the two units gets a name of its own.
        override = page.locator(_tid("migrate-rename-override-vlan.100"))
        override.click()
        override.press_sequentially("Loopback2")
        override.press("Tab")
        expect(page.locator(_tid("migrate-rename-collision-irb.100"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-collision-vlan.100"))).to_have_count(0)
        # The dropped port: "drop" makes the drop the operator's own.
        acknowledge = page.locator(_tid("migrate-rename-ack-drop-fxp0"))
        assert acknowledge.inner_text() == "drop"
        acknowledge.click()
        expect(question).to_have_count(0)
        assert page.locator(_tid("migrate-rename-drop-fxp0")).inner_text() == "un-drop"
        assert page.locator(_tid("migrate-rename-names-pending")).inner_text() == (
            "1 decision recorded — Apply to confirm"
        )
        # Not sent yet: the job on screen is as it was, and so is the strip.
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-failed-bg"))

        assert _apply(page)["port_rename_map"] == {"vlan.100": "Loopback2", "fxp0": None}
        expect(strip).to_be_hidden()
        assert page.locator(_tid("migrate-rename-status")).inner_text() == (
            "Applied. Rendered output refreshed."
        )
        assert "status: completed" in _status_line(page)
        assert "Port names are not settled" not in _banner(page)
        output = page.locator(_tid("migrate-output")).inner_text()
        assert "interface Loopback2" in output and "198.51.100.9" not in output

    def test_dropped_ports_accepted_in_one_click(
        self, page: Page, live_server_url: str,
    ):
        """A dropped port alone is drawn as what needs a decision,
        not as what holds a job, and the strip offers to record the
        drop of every one."""
        _open_modal_on(
            page, live_server_url, "cisco_nxos", "cisco_iosxe_cli", _NXOS_WITH_MGMT,
        )
        assert "status: partial" in _status_line(page)
        assert (
            "Port names are not settled: 1 port(s) the target has no name "
            "for were dropped from the output."
        ) in _banner(page)
        strip = _strip(page)
        expect(strip).to_have_attribute("data-state", "unsettled")
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-partial-bg"))
        expect(page.locator(_tid("migrate-rename-names-fused"))).to_have_count(0)
        accept = page.locator(_tid("migrate-rename-names-accept"))
        assert accept.inner_text() == "Accept the drops"
        accept.click()
        assert page.locator(_tid("migrate-rename-status")).inner_text() == (
            "1 decision recorded — Apply to confirm."
        )
        expect(accept).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-decision-mgmt0"))).to_have_count(0)
        assert _apply(page)["port_rename_map"] == {"mgmt0": None}
        expect(strip).to_be_hidden()
        assert "status: completed" in _status_line(page)

    def test_the_second_drop_is_a_button(self, page: Page, live_server_url: str):
        """It was a ``<span>``: no keyboard reached it.  Tab goes
        from "keep verbatim" to it and Space presses it.  The link
        is gone once pressed; the focus is then on the link beside
        where it was, which undoes it, and not on the page."""
        _open_modal_on(
            page, live_server_url, "cisco_nxos", "cisco_iosxe_cli", _NXOS_WITH_MGMT,
        )
        acknowledge = page.locator(_tid("migrate-rename-ack-drop-mgmt0"))
        expect(acknowledge).to_be_visible()
        assert acknowledge.evaluate("(el) => [el.tagName, el.type]") == ["BUTTON", "button"]
        beside = page.locator(_tid("migrate-rename-drop-mgmt0"))
        assert beside.inner_text() == "keep verbatim"
        beside.focus()
        page.keyboard.press("Tab")
        expect(acknowledge).to_be_focused()
        page.keyboard.press("Space")
        expect(acknowledge).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-decision-mgmt0"))).to_have_count(0)
        expect(beside).to_have_text("un-drop")
        expect(beside).to_be_focused()
        assert _apply(page)["port_rename_map"] == {"mgmt0": None}
        assert "status: completed" in _status_line(page)

    def test_a_dropped_port_given_a_name_instead(
        self, page: Page, live_server_url: str,
    ):
        _open_modal_on(
            page, live_server_url, "cisco_nxos", "cisco_iosxe_cli", _NXOS_WITH_MGMT,
        )
        # The field of a dropped row is not open for typing until the
        # row is kept; it then holds the port's own name.
        override = page.locator(_tid("migrate-rename-override-mgmt0"))
        expect(override).to_be_disabled()
        keep = page.locator(_tid("migrate-rename-drop-mgmt0"))
        assert keep.inner_text() == "keep verbatim"
        keep.click()
        expect(override).to_have_value("mgmt0")
        expect(page.locator(_tid("migrate-rename-decision-mgmt0"))).to_have_count(0)
        override.click()
        override.press("Control+a")
        override.press_sequentially("GigabitEthernet0/0")
        override.press("Tab")
        assert _apply(page)["port_rename_map"] == {"mgmt0": "GigabitEthernet0/0"}
        assert "status: completed" in _status_line(page)
        assert "192.0.2.9" in page.locator(_tid("migrate-output")).inner_text()

    def test_a_list_of_ports_has_drop_for_it(
        self, page: Page, live_server_url: str,
    ):
        """With a target device chosen a row has a list of that
        device's ports, and the list's "Drop" entry is the operator's
        decision that the port is to go.  A target alone pairs
        nothing, so the strip still says what the job left unsettled,
        ahead of what the next Apply will do."""
        _open_modal_on(
            page, live_server_url, "cisco_nxos", "cisco_iosxe_cli", _NXOS_WITH_MGMT,
        )
        page.locator(_tid("migrate-rename-target-vendor-select")).select_option(
            value="cisco_iosxe"
        )
        page.locator(_tid("migrate-rename-target-model-select")).select_option(
            value="C9300-24P"
        )
        strip = _strip(page)
        expect(strip).to_have_attribute("data-state", "incomplete")
        said = strip.inner_text()
        assert said.index("Port names are not settled") < said.index("Ports are NOT paired")
        assert page.locator(_tid("migrate-rename-names-dropped")).inner_text() == (
            "1 port dropped: the target has no name for it"
        )
        expect(page.locator(_tid("migrate-rename-decision-mgmt0"))).to_be_visible()
        assert ("__DROP__", "— Drop (don't render) —") in override_options(page, "mgmt0")
        choose_override(page, "mgmt0", "__DROP__")
        expect(page.locator(_tid("migrate-rename-decision-mgmt0"))).to_have_count(0)
        assert _apply(page)["port_rename_map"] == {"mgmt0": None}
        assert "status: completed" in _status_line(page)
        # The hint about the devices is still there; the names are settled.
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-names-title"))).to_have_count(0)

    def test_an_apply_that_settles_nothing(
        self, page: Page, live_server_url: str,
    ):
        """RouterOS to VyOS: ``loopback0`` is put on ``lo``, which
        keeps its name.  Nothing holds Apply; pressed with nothing
        decided, it comes back as it went, and the footer does not say
        "Rendered output refreshed" over a job that is still not
        settled."""
        _open_modal_on(
            page, live_server_url, "mikrotik_routeros", "vyos", _ROS_LO_AND_A_BRIDGE_LOOPBACK,
        )
        strip = _strip(page)
        assert page.locator(_tid("migrate-rename-names-fused")).inner_text() == (
            "1 name of the output given more than one source name"
        )
        _apply(page)
        assert page.locator(_tid("migrate-rename-status")).inner_text() == (
            "Applied. Port names are still not settled — see above."
        )
        expect(strip).to_be_visible()
        assert "status: partial" in _status_line(page)
        # A name of its own settles it.
        override = page.locator(_tid("migrate-rename-override-loopback0"))
        override.click()
        override.press_sequentially("dum1")
        override.press("Tab")
        assert _apply(page)["port_rename_map"] == {"loopback0": "dum1"}
        expect(strip).to_be_hidden()
        assert "status: completed" in _status_line(page)

    def test_the_job_marks_two_spellings_of_one(
        self, page: Page, live_server_url: str,
    ):
        """``Trk1`` and ``trk1`` are one port on AOS-S.  The page
        compares two targets as text and sees two names; the job
        compares them as the platform does, and its account marks
        the rows -- until one of them is changed."""
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _IOS_TWO_PORTS)
        expect(_strip(page)).to_be_hidden()
        for name, target in (("GigabitEthernet1/0/1", "Trk1"), ("GigabitEthernet1/0/2", "trk1")):
            override = page.locator(_tid(f"migrate-rename-override-{name}"))
            override.click()
            override.press_sequentially(target)
            override.press("Tab")
        expect(page.locator(_tid("migrate-rename-summary"))).not_to_contain_text("collision")
        _apply(page)
        assert "status: partial" in _status_line(page)
        assert _SENTENCE in _banner(page)
        expect(_strip(page)).to_be_visible()
        first = page.locator(_tid("migrate-rename-collision-GigabitEthernet1/0/1"))
        second = page.locator(_tid("migrate-rename-collision-GigabitEthernet1/0/2"))
        assert first.inner_text() == "⛔" and second.inner_text() == "⛔"
        assert first.get_attribute("title") == (
            "Written as one interface (Trk1) with: GigabitEthernet1/0/2"
        )
        # Counted on their section too, though no two rows here end
        # on one string.
        section = page.locator(_tid("migrate-rename-row-GigabitEthernet1/0/1")).locator(
            "xpath=ancestor::details"
        )
        assert "2 collisions" in section.locator("summary").inner_text()
        # Changing one of the two takes the job's account off both rows.
        override = page.locator(_tid("migrate-rename-override-GigabitEthernet1/0/2"))
        override.click()
        override.press("End")
        override.press_sequentially("0")
        override.press("Tab")
        expect(first).to_have_count(0)
        expect(second).to_have_count(0)
        assert _apply(page)["port_rename_map"] == {
            "GigabitEthernet1/0/1": "Trk1", "GigabitEthernet1/0/2": "trk10",
        }
        expect(_strip(page)).to_be_hidden()
        assert "status: completed" in _status_line(page)

    def test_a_logical_name_that_was_dropped(self, page: Page, live_server_url: str):
        """A tunnel AOS-S has no form for.  It is no hardware port,
        and it is dropped all the same: the strip says so in words
        that do not call it a port, and does not offer a pair of
        devices, which would decide nothing about it."""
        _open_modal_on(
            page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _IOS_WITH_A_TUNNEL,
        )
        assert "status: partial" in _status_line(page)
        assert (
            "Port names are not settled: 1 other name(s) the target has no form "
            "for (such as a loopback, a tunnel or a hardware switch) were dropped "
            "from the output."
        ) in _banner(page)
        assert "devices" not in _banner(page).partition("Port names are not settled")[2]
        strip = _strip(page)
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-partial-bg"))
        assert page.locator(_tid("migrate-rename-names-dropped")).inner_text() == (
            "1 name dropped: the target has no name for it"
        )
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip() == (
            "Give each dropped name a target, or drop it. Then Apply."
        )
        question = page.locator(_tid("migrate-rename-decision-Tunnel7"))
        expect(question).to_be_visible()
        assert alike(
            _edge(page.locator(_tid("migrate-rename-source-Tunnel7"))),
            token_ink(page, "--badge-partial-fg"), within=6,
        )
        page.locator(_tid("migrate-rename-names-accept")).click()
        expect(question).to_have_count(0)
        assert _apply(page)["port_rename_map"] == {"Tunnel7": None}
        expect(strip).to_be_hidden()
        assert "status: completed" in _status_line(page)

    def test_beside_one_device_it_is_still_said(
        self, page: Page, live_server_url: str,
    ):
        """A source device and no target pairs nothing.  The strip
        says what the job left unsettled ahead of the hint about the
        devices, and an Apply that decides nothing is answered with
        that, not with "Rendered output refreshed"."""
        _open_modal_on(
            page, live_server_url, "juniper_junos", "cisco_iosxe_cli", _JUNOS_WITH_MGMT,
        )
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="profile:EX4300-48T"
        )
        strip = _strip(page)
        expect(strip).to_have_attribute("data-state", "incomplete")
        said = strip.inner_text()
        assert said.index("Port names are not settled") < said.index(
            "Choose the target device to pair ports by position."
        )
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-partial-bg"))
        _apply(page)
        assert page.locator(_tid("migrate-rename-status")).inner_text() == (
            "Applied. Port names are still not settled — see above."
        )
        assert "status: partial" in _status_line(page)

    def test_nothing_unsettled_has_no_strip(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        assert "status: completed" in _status_line(page)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-modal"))).to_be_visible()
        expect(_strip(page)).to_be_hidden()
        expect(page.locator(_tid("migrate-rename-names-title"))).to_have_count(0)
        expect(page.locator('[data-testid^="migrate-rename-decision-"]')).to_have_count(0)


class TestRenameModalTheJobsAccountAndApply:
    """With no devices declared the job says itself which names it
    wrote as one interface.  For the rows it was made with it is the
    authority: a pair it does not list holds nothing.  What is typed
    in the modal is in no job yet, and two rows given one name there
    hold Apply as they always did."""

    def test_a_pair_the_job_does_not_list(
        self, page: Page, live_server_url: str,
    ):
        """``lo0.0`` is how Junos refers to ``lo0``.  Both rows show
        ``Loopback0``, the job is ``completed``, and nothing is
        marked, counted or held: renaming or dropping either row to
        free Apply would have broken the VRRP track."""
        _open_modal_on(page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_UNIT_0_BESIDE_LO0)
        assert "status: completed" in _status_line(page)
        expect(_strip(page)).to_be_hidden()
        _unfold(page, "loopback")
        _unfold(page, "svi")
        for name in ("lo0", "lo0.0"):
            assert page.locator(_tid(f"migrate-rename-auto-{name}")).inner_text() == "Loopback0"
            expect(page.locator(_tid(f"migrate-rename-collision-{name}"))).to_have_count(0)
        # Painted as any other row, not as a collision.
        failed = painted_token(page, _TABLE, "--badge-failed-bg")
        plain = painted_background(page.locator(_tid("migrate-rename-source-ge-0/0/1")))
        for name in ("lo0", "lo0.0"):
            ground = painted_background(page.locator(_tid(f"migrate-rename-source-{name}")))
            assert alike(ground, plain) and not alike(ground, failed), name
        expect(page.locator(_tid("migrate-rename-summary"))).not_to_contain_text("collision")
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_be_hidden()
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()
        # And Apply goes through, with the source of the VTEP in place.
        assert _apply(page).get("port_rename_map") == {}
        assert "status: completed" in _status_line(page)
        assert "vxlan source-interface Loopback0" in page.locator(
            _tid("migrate-output")
        ).inner_text()

    def test_a_pair_the_job_does_not_list_under_a_port_plan(
        self, page: Page, live_server_url: str,
    ):
        """With both devices declared the job's account is the same:
        the plan's of the hardware ports and the job's own of the rest.
        The two loopback rows still show ``Loopback0``, and are still
        not two interfaces: nothing marks them, and Apply is not held
        on a job the server called completed."""
        _open_modal_on(page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_UNIT_0_BESIDE_LO0)
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="profile:EX4300-48T"
        )
        page.locator(_tid("migrate-rename-target-model-select")).select_option(
            value="DCS-7050SX-64"
        )
        _apply(page)
        assert "status: completed" in _status_line(page)
        expect(_strip(page)).to_have_attribute("data-state", "ok")
        _unfold(page, "loopback")
        _unfold(page, "svi")
        for name in ("lo0", "lo0.0"):
            assert page.locator(_tid(f"migrate-rename-auto-{name}")).inner_text() == "Loopback0"
            expect(page.locator(_tid(f"migrate-rename-collision-{name}"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-summary"))).not_to_contain_text("collision")
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_be_hidden()
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()

    def test_two_rows_typed_onto_one_hold_apply(
        self, page: Page, live_server_url: str,
    ):
        """Typed before Apply, in no job yet: the page is all there
        is to say that two rows now end on one name."""
        _open_modal_on(page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_UNIT_0_BESIDE_LO0)
        _unfold(page, "loopback")
        for name in ("ge-0/0/1", "lo0"):
            override = page.locator(_tid(f"migrate-rename-override-{name}"))
            override.click()
            override.press_sequentially("Ethernet9")
            override.press("Tab")
        apply_btn = page.locator(_tid("migrate-rename-apply-btn"))
        expect(apply_btn).to_be_disabled()
        assert page.locator(_tid("migrate-rename-apply-why")).inner_text() == (
            "Apply is held: two rows end on one target name (Ethernet9) — give "
            "one another target, or drop it."
        )
        # The table is redrawn a moment after the last key, and the
        # marks are drawn with it: wait for them before putting a
        # probe in the table, or the redraw takes the probe away.
        for name in ("ge-0/0/1", "lo0"):
            expect(page.locator(_tid(f"migrate-rename-collision-{name}"))).to_be_visible()
        failed = painted_token(page, _TABLE, "--badge-failed-bg")
        for name, other in (("ge-0/0/1", "lo0"), ("lo0", "ge-0/0/1")):
            mark = page.locator(_tid(f"migrate-rename-collision-{name}"))
            assert mark.get_attribute("title") == f"Collides with: {other}"
            assert alike(
                painted_background(page.locator(_tid(f"migrate-rename-source-{name}"))), failed,
            ), name
        # One of the two given another name: free again.
        override = page.locator(_tid("migrate-rename-override-lo0"))
        override.click()
        override.press("Control+a")
        override.press_sequentially("Loopback5")
        override.press("Tab")
        expect(apply_btn).to_be_enabled()
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_be_hidden()
        expect(page.locator(".has-collision")).to_have_count(0)

    def test_a_name_typed_onto_the_jobs_holds(
        self, page: Page, live_server_url: str,
    ):
        """The job put ``lo0`` and ``lo0.0`` on ``Loopback0`` and
        called that one interface.  A third row typed onto the same
        name is the operator's, and is in no job: it collides."""
        _open_modal_on(page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_UNIT_0_BESIDE_LO0)
        override = page.locator(_tid("migrate-rename-override-ge-0/0/1"))
        override.click()
        override.press_sequentially("Loopback0")
        override.press("Tab")
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_disabled()
        assert page.locator(_tid("migrate-rename-apply-why")).inner_text().startswith(
            "Apply is held: two rows end on one target name (Loopback0)"
        )
        mark = page.locator(_tid("migrate-rename-collision-ge-0/0/1"))
        assert sorted(mark.get_attribute("title").removeprefix("Collides with: ").split(", ")) == [
            "lo0", "lo0.0",
        ]


    def test_one_listed_row_beside_its_unit_0(self, page: Page, live_server_url: str):
        """A port sent to ``loopback0`` is on the loopback as EOS
        reads names, and the job lists it with ``lo0``.  The row for
        ``lo0`` shares the string ``Loopback0`` with ``lo0.0`` only,
        which the job counts as the same interface: one row of that
        pair being listed, with a row of another spelling, does not
        make the pair a collision of two."""
        _open_modal_on(page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_UNIT_0_BESIDE_LO0)
        override = page.locator(_tid("migrate-rename-override-ge-0/0/1"))
        override.click()
        override.press_sequentially("loopback0")
        override.press("Tab")
        assert _apply(page)["port_rename_map"] == {"ge-0/0/1": "loopback0"}
        assert "status: partial" in _status_line(page)
        _unfold(page, "svi")
        # The job's own account marks the two it wrote as one ...
        for name, other in (("ge-0/0/1", "lo0"), ("lo0", "ge-0/0/1")):
            mark = page.locator(_tid(f"migrate-rename-collision-{name}"))
            assert mark.get_attribute("title") == (
                f"Written as one interface (loopback0) with: {other}"
            )
        # ... and not the name that is ``lo0`` written with its unit.
        expect(page.locator(_tid("migrate-rename-collision-lo0.0"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-summary"))).not_to_contain_text("collision")
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_be_hidden()
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()


class TestRenameModalNamesLeftAsTheyWere:
    """A name the translator could not read is written into the
    output as the source config has it.  Such a job is ``partial``
    with no devices declared; the row says what happened and offers
    the three ways to decide it: a name, the name as it is, or
    drop."""

    def _open(self, page: Page, base: str) -> None:
        _open_modal_on(page, base, "cisco_iosxe_cli", "arista_eos", _IOS_ONE_UNREAD)

    def test_the_row_says_so_and_keeping_settles(
        self, page: Page, live_server_url: str,
    ):
        self._open(page, live_server_url)
        assert "status: partial" in _status_line(page)
        assert (
            "Port names are not settled: 1 name(s) could not be read as any kind "
            "of port: whatever the output has of them is under the name the "
            "source config has for them"
        ) in _banner(page)
        assert "interface GigabitEthernet1\n" in page.locator(_tid("migrate-output")).inner_text()

        strip = _strip(page)
        expect(strip).to_have_attribute("data-state", "unsettled")
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-partial-bg"))
        chip = page.locator(_tid("migrate-rename-names-left"))
        assert chip.inner_text() == (
            "1 name left under its source name: not read as any kind of port"
        )
        assert ink(chip) == token_ink(page, "--feedback-warn-text")
        assert page.locator(_tid("migrate-rename-names-pending")).inner_text() == (
            "1 needs your decision"
        )
        # No one button says of names nobody read that they are right.
        expect(page.locator(_tid("migrate-rename-names-accept"))).to_have_count(0)
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip() == (
            "Give each name left as it is a target, keep it if it is right on "
            "the target, or drop it. Then Apply — or choose both devices to pair "
            "ports by position."
        )

        # The row: what happened, a mark, the bar on its edge, its section.
        assert page.locator(_tid("migrate-rename-auto-GigabitEthernet1")).inner_text() == (
            "(left under its source name)"
        )
        question = page.locator(_tid("migrate-rename-decision-GigabitEthernet1"))
        assert question.inner_text() == "?"
        assert question.get_attribute("title") == (
            "Left under its source name: give it a target, keep it if it is "
            "right on the target, or drop it"
        )
        cell = page.locator(_tid("migrate-rename-source-GigabitEthernet1"))
        assert alike(_edge(cell), token_ink(page, "--badge-partial-fg"), within=6)
        assert _edge(page.locator(_tid("migrate-rename-source-GigabitEthernet1/0/1"))) != _edge(cell)
        section = page.locator(_tid("migrate-rename-row-GigabitEthernet1")).locator(
            "xpath=ancestor::details"
        )
        assert "1 needs a decision" in section.locator("summary").inner_text()
        # The other row is a port that was read and renamed: no link.
        expect(page.locator(_tid("migrate-rename-keep-GigabitEthernet1/0/1"))).to_have_count(0)

        keep = page.locator(_tid("migrate-rename-keep-GigabitEthernet1"))
        assert keep.inner_text() == "keep this name"
        keep.click()
        expect(question).to_have_count(0)
        expect(keep).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-override-GigabitEthernet1"))).to_have_value(
            "GigabitEthernet1"
        )
        assert page.locator(_tid("migrate-rename-names-pending")).inner_text() == (
            "1 decision recorded — Apply to confirm"
        )
        assert _apply(page)["port_rename_map"] == {"GigabitEthernet1": "GigabitEthernet1"}
        expect(strip).to_be_hidden()
        assert "status: completed" in _status_line(page)
        assert "Port names are not settled" not in _banner(page)
        assert "interface GigabitEthernet1\n" in page.locator(_tid("migrate-output")).inner_text()

    def test_given_a_name(self, page: Page, live_server_url: str):
        self._open(page, live_server_url)
        override = page.locator(_tid("migrate-rename-override-GigabitEthernet1"))
        assert override.get_attribute("placeholder") == "Type a target name"
        override.click()
        override.press_sequentially("Ethernet7")
        override.press("Tab")
        expect(page.locator(_tid("migrate-rename-decision-GigabitEthernet1"))).to_have_count(0)
        assert _apply(page)["port_rename_map"] == {"GigabitEthernet1": "Ethernet7"}
        assert "status: completed" in _status_line(page)
        output = page.locator(_tid("migrate-output")).inner_text()
        assert "interface Ethernet7\n" in output and "GigabitEthernet1" not in output

    def test_dropped(self, page: Page, live_server_url: str):
        self._open(page, live_server_url)
        drop = page.locator(_tid("migrate-rename-drop-GigabitEthernet1"))
        assert drop.inner_text() == "drop"
        drop.click()
        expect(page.locator(_tid("migrate-rename-decision-GigabitEthernet1"))).to_have_count(0)
        assert _apply(page)["port_rename_map"] == {"GigabitEthernet1": None}
        assert "status: completed" in _status_line(page)
        assert "10.2.0.1" not in page.locator(_tid("migrate-output")).inner_text()

    def test_keep_is_a_button_the_keyboard_reaches(self, page: Page, live_server_url: str):
        """It was a ``<span>``: no keyboard reached it.  Tab goes
        from the name's field to "drop" and on to it, and Enter
        presses it.  The link is gone once pressed, and the focus
        is on the link beside where it was, not on the page."""
        self._open(page, live_server_url)
        keep = page.locator(_tid("migrate-rename-keep-GigabitEthernet1"))
        assert keep.evaluate("(el) => [el.tagName, el.type]") == ["BUTTON", "button"]
        box = page.locator(_tid("migrate-rename-override-GigabitEthernet1"))
        drop = page.locator(_tid("migrate-rename-drop-GigabitEthernet1"))
        box.focus()
        page.keyboard.press("Tab")
        expect(drop).to_be_focused()
        page.keyboard.press("Tab")
        expect(keep).to_be_focused()
        page.keyboard.press("Enter")
        expect(keep).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-decision-GigabitEthernet1"))).to_have_count(0)
        expect(box).to_have_value("GigabitEthernet1")
        expect(drop).to_have_text("drop")
        expect(drop).to_be_focused()
        assert _apply(page)["port_rename_map"] == {"GigabitEthernet1": "GigabitEthernet1"}
        assert "status: completed" in _status_line(page)

    def test_a_list_of_ports_offers_to_keep_it(self, page: Page, live_server_url: str):
        """With a target device chosen the row has a list of that
        device's ports.  The list says what happened to the name,
        and has an entry that keeps it."""
        self._open(page, live_server_url)
        page.locator(_tid("migrate-rename-target-vendor-select")).select_option(
            value="arista_eos"
        )
        page.locator(_tid("migrate-rename-target-model-select")).select_option(
            value="DCS-7050SX-64"
        )
        options = override_options(page, "GigabitEthernet1")
        assert options[0] == ("", "(left under its source name)")
        assert ("__KEEP__", "Keep this name (GigabitEthernet1)") in options
        # A port that was read has no such entry.
        assert "__KEEP__" not in [value for value, _ in override_options(
            page, "GigabitEthernet1/0/1",
        )]
        choose_override(page, "GigabitEthernet1", "__KEEP__")
        expect(page.locator(_tid("migrate-rename-decision-GigabitEthernet1"))).to_have_count(0)
        assert page.locator(
            _tid("migrate-rename-override-GigabitEthernet1")
        ).input_value() == "__KEEP__"
        assert _apply(page)["port_rename_map"] == {"GigabitEthernet1": "GigabitEthernet1"}
        assert "status: completed" in _status_line(page)


#: A Junos port whose RouterOS name, as the translator makes it, is one
#: no MikroTik device gives a port: its QSFP+ ports are lanes.
_JUNOS_40G = """set system host-name r1
set interfaces et-0/0/48 unit 0 family inet address 192.0.2.1/24
"""

_ET = "et-0/0/48"


class TestRenameModalAnEntryTheOutputDoesNotShow:
    """``Vlan20`` is the interface of VLAN 20, which the config does not
    have: named so, ``Vlan10``'s address is on an interface of no VLAN.
    The strip and the row say the output does not show what the entry
    asked for, and an entry the output shows settles it."""

    def test_the_row_says_so_and_dropping_it_settles_it(
        self, page: Page, live_server_url: str,
    ):
        _open_modal_on(
            page, live_server_url, "cisco_iosxe_cli", "arista_eos", _IOS_WITH_AN_SVI,
        )
        _unfold(page, "other")
        page.locator(_tid("migrate-rename-override-Vlan10")).fill("Vlan20")
        assert _apply(page)["port_rename_map"] == {"Vlan10": "Vlan20"}
        assert "status: partial" in _status_line(page)
        assert "entry(ies) of port_rename_map are not what the output shows" in _banner(page)
        expect(page.locator(_tid("migrate-output"))).to_contain_text("10.10.0.1")

        expect(_strip(page)).to_have_attribute("data-state", "unsettled")
        chip = page.locator(_tid("migrate-rename-names-unshown"))
        assert chip.inner_text() == "1 entry the output does not show"
        assert ink(chip) == token_ink(page, "--feedback-danger-text")
        assert "Remove each entry the output does not show" in (
            page.locator(_tid("migrate-rename-names-how")).inner_text()
        )
        # A name the job renamed is among the VLAN interfaces.
        _unfold(page, "svi")
        expect(page.locator(_tid("migrate-rename-row-Vlan10"))).to_have_class(
            re.compile(r"\bhas-block\b"),
        )
        marker = page.locator(_tid("migrate-rename-unshown-Vlan10"))
        assert marker.inner_text() == "⛔"
        assert marker.get_attribute("title") == (
            "The output does not show this entry: renamed Vlan20, the "
            "interface of VLAN 20, which this config does not have; to give "
            "the VLAN another id, renumber it (vlan_rename_map) — remove it, "
            "or make the change where the target takes the interface from"
        )

        # Dropped, its address goes with it, and the output shows that.
        link = page.locator(_tid("migrate-rename-drop-Vlan10"))
        link.click()
        expect(link).to_have_text("un-drop")
        assert _apply(page)["port_rename_map"] == {"Vlan10": None}
        assert "status: completed" in _status_line(page)
        expect(page.locator(_tid("migrate-output"))).not_to_contain_text("10.10.0.1")
        expect(page.locator(_tid("migrate-rename-names-unshown"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-unshown-Vlan10"))).to_have_count(0)


class TestRenameModalPortNotFoundByItsHardware:
    """RouterOS finds a port by the name its device gives it.  With no
    devices declared, a port the output looks up by any other name
    holds the job: the strip and the row say so, as the port plan
    does with both devices declared, and an entry that gives the port
    a name its device has settles it."""

    def test_the_row_says_so_and_a_factory_name_settles_it(
        self, page: Page, live_server_url: str,
    ):
        _open_modal_on(page, live_server_url, "juniper_junos", "mikrotik_routeros", _JUNOS_40G)
        assert "status: partial" in _status_line(page)
        assert (
            "Port names are not settled: 1 port(s) are written under a name "
            "no line of the output finds the port by"
        ) in _banner(page)

        strip = _strip(page)
        expect(strip).to_have_attribute("data-state", "unsettled")
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-failed-bg"))
        chip = page.locator(_tid("migrate-rename-names-unbound"))
        assert chip.inner_text() == "1 port not found by its hardware in the output"
        assert ink(chip) == token_ink(page, "--feedback-danger-text")
        expect(page.locator(_tid("migrate-rename-names-pending"))).to_have_count(0)
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip() == (
            "Give each port not found by its hardware the name the target "
            "device gives it, or drop it. Then Apply."
        )

        expect(page.locator(_tid(f"migrate-rename-row-{_ET}"))).to_have_class(
            re.compile(r"\bhas-block\b"),
        )
        block = page.locator(_tid(f"migrate-rename-block-{_ET}"))
        assert block.inner_text() == "⛔"
        assert block.get_attribute("title") == (
            "no line of the output finds this port (qsfpplus48) — give it "
            "the name the target device gives it"
        )

        field = page.locator(_tid(f"migrate-rename-override-{_ET}"))
        field.click()
        field.press_sequentially("qsfpplus1-1")
        assert _apply(page)["port_rename_map"] == {_ET: "qsfpplus1-1"}
        assert "status: completed" in _status_line(page)
        expect(page.locator(_tid("migrate-rename-names-unbound"))).to_have_count(0)
        expect(page.locator(_tid(f"migrate-rename-block-{_ET}"))).to_have_count(0)


#: An OS10 sub-interface that states no 802.1Q tag: the tree holds
#: none for it, and it goes with its port to another vendor without one.
_OS10_UNIT_NO_TAG = """! Version 10.5.4.0
!
hostname r1
!
interface ethernet1/1/1
 description PARENT
 no shutdown
 no switchport
!
interface ethernet1/1/1.54
 no shutdown
 ip address 10.54.0.1/24
!
interface ethernet1/1/2
 no shutdown
 no switchport
 ip address 10.2.0.1/24
!
"""

_UNIT = "ethernet1/1/1.54"


class TestRenameModalUnitSentWithNoTag:
    """A sub-interface that went with its port to another vendor with
    no 802.1Q tag holds the job with no devices declared, as it does
    with both.  The row says where it went and that no tag went with
    it, and is decided there: kept where it went once its VLAN is set
    by hand, given a target, or dropped.  No one button decides it."""

    def _open(self, page: Page, base: str) -> None:
        _open_modal_on(page, base, "dell_os10", "arista_eos", _OS10_UNIT_NO_TAG)

    def test_the_row_says_so_and_keeping_it_settles(
        self, page: Page, live_server_url: str,
    ):
        self._open(page, live_server_url)
        assert "status: partial" in _status_line(page)
        assert (
            "Port names are not settled: 1 sub-interface(s) went with their "
            "port with no 802.1Q tag"
        ) in _banner(page)

        strip = _strip(page)
        expect(strip).to_have_attribute("data-state", "unsettled")
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-partial-bg"))
        chip = page.locator(_tid("migrate-rename-names-untagged"))
        assert chip.inner_text() == (
            "1 sub-interface sent with its port with no 802.1Q tag: none was "
            "read from the source config"
        )
        assert ink(chip) == token_ink(page, "--feedback-warn-text")
        assert page.locator(_tid("migrate-rename-names-pending")).inner_text() == (
            "1 needs your decision"
        )
        expect(page.locator(_tid("migrate-rename-names-accept"))).to_have_count(0)
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip() == (
            "Set the VLAN of each sub-interface sent with no tag on the target "
            "by hand, then keep where it went, give it a target, or drop it. "
            "Then Apply."
        )

        assert page.locator(_tid(f"migrate-rename-auto-{_UNIT}")).inner_text() == (
            "Ethernet1.54 (with its port, no 802.1Q tag: set its VLAN on the target)"
        )
        question = page.locator(_tid(f"migrate-rename-decision-{_UNIT}"))
        assert question.inner_text() == "?"
        assert question.get_attribute("title") == (
            "Sent with its port with no 802.1Q tag: set its VLAN on the "
            "target, then keep where it went, give it a target, or drop it"
        )
        cell = page.locator(_tid(f"migrate-rename-source-{_UNIT}"))
        assert alike(_edge(cell), token_ink(page, "--badge-partial-fg"), within=6)
        # Its port was read and renamed: nothing to decide there.
        expect(page.locator(_tid("migrate-rename-decision-ethernet1/1/1"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-keep-ethernet1/1/1"))).to_have_count(0)

        keep = page.locator(_tid(f"migrate-rename-keep-{_UNIT}"))
        assert keep.inner_text() == "keep where it went"
        keep.click()
        expect(question).to_have_count(0)
        expect(keep).to_have_count(0)
        expect(page.locator(_tid(f"migrate-rename-override-{_UNIT}"))).to_have_value(
            "Ethernet1.54"
        )
        assert page.locator(_tid("migrate-rename-names-pending")).inner_text() == (
            "1 decision recorded — Apply to confirm"
        )
        assert _apply(page)["port_rename_map"] == {_UNIT: "Ethernet1.54"}
        expect(strip).to_be_hidden()
        assert "status: completed" in _status_line(page)
        assert "Port names are not settled" not in _banner(page)
        assert "interface Ethernet1.54\n" in page.locator(_tid("migrate-output")).inner_text()

    def test_dropped(self, page: Page, live_server_url: str):
        self._open(page, live_server_url)
        page.locator(_tid(f"migrate-rename-drop-{_UNIT}")).click()
        expect(page.locator(_tid(f"migrate-rename-decision-{_UNIT}"))).to_have_count(0)
        assert _apply(page)["port_rename_map"] == {_UNIT: None}
        assert "status: completed" in _status_line(page)
        assert "10.54.0.1" not in page.locator(_tid("migrate-output")).inner_text()

    def test_with_a_target_device_it_is_decided_on_its_field(
        self, page: Page, live_server_url: str,
    ):
        """A unit is no port of a device.  With a target device chosen
        its port's row has a list of that device's ports, and the
        unit's row keeps its field and its link."""
        self._open(page, live_server_url)
        page.locator(_tid("migrate-rename-target-vendor-select")).select_option(
            value="arista_eos"
        )
        page.locator(_tid("migrate-rename-target-model-select")).select_option(
            value="DCS-7050SX-64"
        )
        assert override_options(page, "ethernet1/1/2")
        field = page.locator(_tid(f"migrate-rename-override-{_UNIT}"))
        assert field.evaluate("(el) => el.tagName") == "INPUT"
        page.locator(_tid(f"migrate-rename-keep-{_UNIT}")).click()
        expect(page.locator(_tid(f"migrate-rename-decision-{_UNIT}"))).to_have_count(0)
        expect(field).to_have_value("Ethernet1.54")
        assert _apply(page)["port_rename_map"] == {_UNIT: "Ethernet1.54"}
        assert "status: completed" in _status_line(page)

    def test_its_port_given_a_name_does_not_settle_it(
        self, page: Page, live_server_url: str,
    ):
        """An entry for the port moves the unit with it, still with no
        tag: the job is held again, under the unit's new name."""
        self._open(page, live_server_url)
        override = page.locator(_tid("migrate-rename-override-ethernet1/1/1"))
        override.click()
        override.press_sequentially("Ethernet7")
        override.press("Tab")
        assert _apply(page)["port_rename_map"] == {"ethernet1/1/1": "Ethernet7"}
        assert "status: partial" in _status_line(page)
        assert page.locator(_tid(f"migrate-rename-auto-{_UNIT}")).inner_text() == (
            "Ethernet7.54 (with its port, no 802.1Q tag: set its VLAN on the target)"
        )


class TestRenameModalWhereDevicesSettleNothing:
    """The pairing by position is of hardware ports.  With both
    devices declared a job does not hold for two VLAN interfaces on
    one or for a VLAN interface under a foreign name -- the same
    output is ``completed`` there -- so the strip sends nobody to the
    device pickers for names like those, and tells nobody to choose a
    device of a vendor that has none."""

    _SETTLES_NONE = (
        " pairs hardware ports by position: that settles none of the names "
        "above, none of which is a hardware port."
    )

    def test_a_source_device_and_no_port_listed(self, page: Page, live_server_url: str):
        """The source device is declared and the job lists one name,
        a bridge domain's interface.  The strip used to end "Choose the
        target device to pair ports by position."."""
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "juniper_junos", _IOS_BDI)
        assert "status: partial" in _status_line(page)
        source = page.locator(_tid("migrate-device-source-model-select"))
        source.select_option(value="fam:C9300:C9300-24P")
        strip = _strip(page)
        expect(strip).to_have_attribute("data-state", "incomplete")
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        expect(hint).to_have_text("Choosing the target device" + self._SETTLES_NONE)
        assert page.locator(_tid("migrate-rename-names-left")).inner_text() == (
            "1 name left under its source name: not read as any kind of port"
        )
        said = strip.inner_text()
        assert "Choose the target device" not in said and "choose both devices" not in said
        assert said.index("Port names are not settled") < said.index("Choosing the target device")
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-partial-bg"))
        # Settled on its row, the name is no longer listed, and the
        # hint is the standing one again.  A row that needs a decision
        # is in a section that is open.
        page.locator(_tid("migrate-rename-keep-BDI20")).click()
        assert _apply(page)["port_rename_map"] == {"BDI20": "BDI20"}
        assert "status: completed" in _status_line(page)
        expect(page.locator(_tid("migrate-rename-names-title"))).to_have_count(0)
        expect(hint).to_have_text("Choose the target device to pair ports by position.")

    def test_a_target_device_and_no_port_listed(self, page: Page, live_server_url: str):
        """A target device is chosen and the job lists two VLAN
        interfaces on one.  The strip used to add "Choose the source
        device as well to pair ports by position."."""
        _open_modal_on(page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_TWO_ON_VLAN100)
        assert "status: partial" in _status_line(page)
        page.locator(_tid("migrate-rename-target-vendor-select")).select_option(
            value="arista_eos"
        )
        page.locator(_tid("migrate-rename-target-model-select")).select_option(
            value="DCS-7050SX-64"
        )
        strip = _strip(page)
        expect(strip).to_have_attribute("data-state", "incomplete")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            "Choosing the source device as well" + self._SETTLES_NONE
            + " Until then the target\u2019s port list only fills the choices below."
        )
        assert page.locator(_tid("migrate-rename-names-fused")).inner_text() == (
            "1 name of the output given more than one source name"
        )
        said = strip.inner_text()
        assert "Choose the source device" not in said and "choose both devices" not in said
        assert alike(painted_background(strip), painted_token(page, _TOP, "--badge-failed-bg"))

    def test_a_port_listed_is_still_offered(
        self, page: Page, live_server_url: str,
    ):
        """The other way about: a hardware port among the names is
        what the pairing is for, and the offer stands -- here beside
        two VLAN interfaces on one, which it says it leaves."""
        _open_modal_on(
            page, live_server_url, "juniper_junos", "cisco_iosxe_cli", _JUNOS_NOT_SETTLED,
        )
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="profile:EX4300-48T"
        )
        expect(page.locator(_tid("migrate-rename-names-fused"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-names-dropped"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            "Choose the target device to pair ports by position."
        )
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip().endswith(
            "Then Apply. Choosing both devices pairs the hardware ports among "
            "these by position; the other names need a decision either way."
        )

    def test_no_pair_for_a_source_with_no_device(
        self, page: Page, live_server_url: str,
    ):
        """Two ports of a VyOS router written as one on AOS-S:
        hardware ports, and what a pair of devices would decide --
        but no device of a VyOS router is described, so there is no
        pair to choose and the strip does not say to choose one."""
        _open_modal_on(page, live_server_url, "vyos", "aruba_aoss", _VYOS_TWO_PORTS)
        assert "status: partial" in _status_line(page)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_be_disabled()
        assert page.locator(_tid("migrate-rename-names-fused")).inner_text() == (
            "1 name of the output given more than one source name"
        )
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip() == (
            "Give all but one of the rows that share a name a target of their "
            "own, or drop them. Then Apply."
        )
        assert "devices" not in _strip(page).inner_text()

    def test_no_pair_for_a_target_with_no_device(
        self, page: Page, live_server_url: str,
    ):
        """Two ports of an AOS-S switch written as one on VyOS.
        The source has devices to choose from and the target has
        none: there is still no pair."""
        _open_modal_on(page, live_server_url, "aruba_aoss", "vyos", _AOSS_TWO_ON_ONE)
        assert "status: partial" in _status_line(page)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_be_enabled()
        assert page.locator(_tid("migrate-rename-names-fused")).inner_text() == (
            "1 name of the output given more than one source name"
        )
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip() == (
            "Give all but one of the rows that share a name a target of their "
            "own, or drop them. Then Apply."
        )

    def test_no_target_device_to_choose(self, page: Page, live_server_url: str):
        """The source device is declared and the target is VyOS,
        which has no device to choose: the hint does not say to
        choose one."""
        _open_modal_on(page, live_server_url, "aruba_aoss", "vyos", _AOSS_TWO_PORTS)
        assert "status: completed" in _status_line(page)
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="fam:2930F:2930F-48G-PoEP-4SFPP"
        )
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            "No device model is known for the target vendor yet, so ports "
            "cannot be paired by position."
        )
        expect(page.locator(_tid("migrate-rename-names-title"))).to_have_count(0)
        assert "Choose the target device" not in _strip(page).inner_text()


class TestRenameModalWhatTheStripCounts:
    """Small things the strip and the summary say of a job, each read
    from what is painted."""

    def test_devices_are_for_two_ports_on_one(
        self, page: Page, live_server_url: str,
    ):
        """Two hardware ports written as one.  The name they share
        (``Trk1``) is no port of the source; the two names that share
        it are, and a pair of devices would give each a port of its
        own: the strip offers it."""
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _IOS_TWO_PORTS)
        for name, target in (("GigabitEthernet1/0/1", "Trk1"), ("GigabitEthernet1/0/2", "trk1")):
            override = page.locator(_tid(f"migrate-rename-override-{name}"))
            override.click()
            override.press_sequentially(target)
            override.press("Tab")
        _apply(page)
        assert "status: partial" in _status_line(page)
        assert page.locator(_tid("migrate-rename-names-how")).inner_text().strip() == (
            "Give all but one of the rows that share a name a target of their "
            "own, or drop them. Then Apply \u2014 or choose both devices to pair "
            "ports by position."
        )

    def test_accept_beside_a_name_left(
        self, page: Page, live_server_url: str,
    ):
        """A tunnel that was dropped and a port left under its source
        name, in one job.  "Accept the drops" is there for the tunnel
        and takes the tunnel only: the name that was left still needs
        its own decision."""
        _open_modal_on(
            page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _IOS_UNREAD_AND_A_TUNNEL,
        )
        assert page.locator(_tid("migrate-rename-names-pending")).inner_text() == (
            "2 need your decision"
        )
        accept = page.locator(_tid("migrate-rename-names-accept"))
        expect(accept).to_be_visible()
        assert accept.inner_text() == "Accept the drops"
        accept.click()
        expect(accept).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-decision-Tunnel7"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-decision-GigabitEthernet1"))).to_be_visible()
        assert page.locator(_tid("migrate-rename-names-pending")).inner_text() == (
            "1 needs your decision"
        )
        page.locator(_tid("migrate-rename-keep-GigabitEthernet1")).click()
        assert _apply(page)["port_rename_map"] == {
            "Tunnel7": None, "GigabitEthernet1": "GigabitEthernet1",
        }
        assert "status: completed" in _status_line(page)

    def test_a_port_and_a_tunnel_are_names(self, page: Page, live_server_url: str):
        """A breakout lane and a tunnel, both dropped.  One is a
        hardware port and the other is not: together they are two
        names, not two ports."""
        _open_modal_on(
            page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _IOS_A_LANE_AND_A_TUNNEL,
        )
        assert page.locator(_tid("migrate-rename-names-dropped")).inner_text() == (
            "2 names dropped: the target has no name for them"
        )
        banner = _banner(page)
        assert "1 port(s) the target has no name for were dropped" in banner
        assert "1 other name(s) the target has no form for" in banner

    def test_the_summary_counts_the_jobs_rows(self, page: Page, live_server_url: str):
        """Two rows end on ``Vlan100``: an ``irb`` and a ``vlan`` unit.
        Two more end on ``Loopback0``: ``lo0``, and ``lo0.0``, which is
        ``lo0`` written with its unit.  The job lists the first two as
        two interfaces written as one, and the summary counts those."""
        _open_modal_on(
            page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_ONE_TWICE_AND_TWO_ON_ONE,
        )
        for name, auto in (
            ("irb.100", "Vlan100"), ("vlan.100", "Vlan100"),
            ("lo0", "Loopback0"), ("lo0.0", "Loopback0"),
        ):
            row = page.locator(_tid(f"migrate-rename-row-{name}"))
            section = row.locator("xpath=ancestor::details")
            if not section.evaluate("el => el.open"):
                section.locator("summary").click()
            assert page.locator(_tid(f"migrate-rename-auto-{name}")).inner_text() == auto
        expect(page.locator(_tid("migrate-rename-collision-lo0"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-collision-lo0.0"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-collision-irb.100"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-collision-vlan.100"))).to_be_visible()
        summary = page.locator(_tid("migrate-rename-summary")).inner_text()
        assert "2 collisions" in summary and "4 collisions" not in summary


class TestRenameModalModuleDropdown:
    """Third-stage module dropdown — chassis with swappable uplink
    modules (Cisco Cat 9300 NM-8X/NM-2Q, Aruba 3810M JL083A/JL078A).
    UI rule: dropdown hidden for legacy profiles, visible
    and populated when profile declares modules.  Changing the
    selected module re-scopes target-port dropdowns to that module's
    uplink inventory."""

    def test_module_dropdown_hidden_for_legacy_profile(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Legacy profiles (no modules declared) must not surface
        the third dropdown — existing users see the pre-M2 UI
        unchanged when picking a legacy target."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoss")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="2930F-48G-PoEP")
        module_sel = page.locator(
            '[data-testid="migrate-rename-target-module-select"]'
        )
        expect(module_sel).to_be_hidden()

    def test_module_dropdown_visible_for_module_variant_profile(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Cat 9300-24UX declares NM-8X + NM-2Q modules — the third
        dropdown must appear and list both SKUs."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="cisco_iosxe")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="C9300-24UX")
        module_sel = page.locator(
            '[data-testid="migrate-rename-target-module-select"]'
        )
        expect(module_sel).to_be_visible()
        options = module_sel.locator("option").all_text_contents()
        # Both module SKUs surface in the dropdown, labelled with
        # their description so the operator can tell them apart
        # without memorising part numbers.
        assert any("NM-8X" in o for o in options), options
        assert any("NM-2Q" in o for o in options), options
        # First-declared SKU is pre-selected (mirrors backend
        # default_module_sku() — NM-8X here).
        assert module_sel.input_value() == "NM-8X"

    def test_module_dropdown_resets_when_model_changes(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Switching model re-populates the module dropdown (or
        hides it for legacy profiles).  Stale SKUs from the
        previous model must not leak into the new dropdown."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # Start with a module-variant profile.
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="cisco_iosxe")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="C9300-24UX")
        module_sel = page.locator(
            '[data-testid="migrate-rename-target-module-select"]'
        )
        expect(module_sel).to_be_visible()
        # Switch to Aruba legacy profile → module dropdown hides.
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoss")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="2930F-48G-PoEP")
        expect(module_sel).to_be_hidden()

    def test_module_switch_retargets_uplink_dropdown(
        self, page: Page, live_server_url: str,
    ):
        """The core value of module variants: swapping NM-8X →
        NM-2Q must replace the uplink dropdown options from 10G
        SFP+ ids to 40G QSFP+ ids.  This test is the regression
        guard for the user-reported 40G case — source ports that
        look like uplinks must be offered 40G targets once NM-2Q
        is selected."""
        # The shared fixture's ports are all access ports; this needs
        # one that looks like an uplink.
        uplink = "TenGigabitEthernet1/1/1"
        mp = MigratePage(page)
        page.goto(live_server_url + "/migrate")
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("cisco_iosxe_cli")
        mp.pick_target("aruba_aoss")
        mp.fill_raw(_CISCO_SRC.replace(
            "interface Loopback0", f"interface {uplink}\n description uplink\n!\ninterface Loopback0",
        ))
        mp.submit_and_wait()
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="cisco_iosxe")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="C9300-24UX")

        def offered(source: str) -> list[str]:
            return [
                value for value, _text in override_options(page, source)
                if value and not value.startswith("__")
            ]

        # NM-8X is selected by default: eight 10G ports for the
        # uplink, and the chassis ports for an access port.
        assert offered(uplink) == [f"TenGigabitEthernet1/1/{n}" for n in range(1, 9)]
        access = offered("GigabitEthernet1/0/1")
        assert access[0] == "TenGigabitEthernet1/0/1" and len(access) == 24
        page.locator(
            '[data-testid="migrate-rename-target-module-select"]'
        ).select_option(value="NM-2Q")
        expect(
            page.locator('[data-testid="migrate-fitcheck-module-note"]')
        ).to_contain_text("NM-2Q")
        # The uplink is offered the module's two 40G ports; the
        # chassis ports do not depend on the module.
        assert offered(uplink) == [
            "FortyGigabitEthernet1/1/1", "FortyGigabitEthernet1/1/2",
        ]
        assert offered("GigabitEthernet1/0/1") == access

    def test_aruba_3810m_exposes_jl_module_variants(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Aruba 3810M JL083A (4x SFP+) and JL078A (1x QSFP+) must
        both surface as module options so operators doing a Cisco →
        Aruba 3810M migration can pick the module actually fitted.
        JL084A (the stacking module) and JL085A (a power supply)
        must NOT be offered -- both were, as 40G uplink modules."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoss")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="3810M-48G-PoEP")
        module_sel = page.locator(
            '[data-testid="migrate-rename-target-module-select"]'
        )
        expect(module_sel).to_be_visible()
        options = module_sel.locator("option").all_text_contents()
        assert any("JL083A" in o for o in options), options
        assert any("JL078A" in o for o in options), options
        assert not any("JL084A" in o for o in options), options
        assert not any("JL085A" in o for o in options), options


class TestRenameModalFitCheck:
    """Hardware fit-check banner — source-vs-target port counts
    grouped by kind, surfaced in the rename modal whenever a target
    profile is selected.  Module-aware: switching module swaps the
    uplink capacity numbers in place."""

    def test_fitcheck_hidden_when_no_profile_selected(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Without a profile there's no capacity to compute — the
        banner must stay hidden so the modal doesn't show
        meaningless zeroes or NaN."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # Vendor defaults to "(none — free-form)" on first open unless
        # a match is auto-suggested.  Explicitly reset to no-vendor
        # to guarantee profile-less state.
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="")
        banner = page.locator('[data-testid="migrate-rename-fitcheck"]')
        expect(banner).to_be_hidden()

    def test_fitcheck_visible_when_profile_selected(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Selecting a profile activates the banner; it shows
        source-vs-target counts for whichever kinds have non-zero
        values on either side.  The Cisco fixture has 2 physical
        access ports + 1 LAG + 1 loopback — target 2930F-48G-PoEP
        has 48 access + 4 uplinks, so no overage expected."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoss")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="2930F-48G-PoEP")
        banner = page.locator('[data-testid="migrate-rename-fitcheck"]')
        expect(banner).to_be_visible()
        # Access kind row appears: "access: <src_count> / <tgt_count>".
        access = page.locator(
            '[data-testid="migrate-fitcheck-kind-physical"]'
        )
        expect(access).to_be_visible()
        expect(access).to_contain_text("48")  # target count

    def test_fitcheck_is_green_when_it_fits(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Two access ports onto a 24-port 2930F: the banner says it
        fits, and is drawn so -- green, its counts in the ink that
        goes with it.  An overage is held in
        ``test_migrate_device_models_drawn.py``, by
        ``test_the_capacity_banner_counts_the_ports_the_config_uses``."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoss")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="2930F-24G")
        banner = page.locator('[data-testid="migrate-rename-fitcheck"]')
        expect(banner).to_be_visible()
        counts = page.locator('[data-testid="migrate-fitcheck-kind-physical"]')
        expect(counts).to_have_text("access: 2 / 24")
        # The class that says it fits -- and the paint, which the
        # class is not: green, in the ink that goes with it.  The ink
        # is read on the counts, which are the banner's words.
        assert (banner.get_attribute("class") or "").split() == ["fit-ok"]
        assert alike(
            painted_background(banner),
            painted_token(page, TOP, "--badge-completed-bg"),
        )
        assert ink(counts) == token_ink(page, "--feedback-ok-text")

    def test_fitcheck_module_note_surfaces_selected_sku(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """For module-variant profiles the banner shows which
        module SKU the numbers are counted against — operator
        understands the capacity context at a glance."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="cisco_iosxe")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="C9300-24UX")
        note = page.locator(
            '[data-testid="migrate-fitcheck-module-note"]'
        )
        expect(note).to_be_visible()
        # NM-8X is the pre-selected default for C9300-24UX.
        expect(note).to_contain_text("NM-8X")
        # Swap to NM-2Q — note updates in place.
        page.locator(
            '[data-testid="migrate-rename-target-module-select"]'
        ).select_option(value="NM-2Q")
        expect(note).to_contain_text("NM-2Q")

    def test_fitcheck_no_module_note_for_legacy_profile(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Legacy profiles have no module dimension — the banner
        omits the SKU note to keep it uncluttered."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoss")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="2930F-48G-PoEP")
        note = page.locator(
            '[data-testid="migrate-fitcheck-module-note"]'
        )
        # Note element never gets rendered for legacy profiles.
        expect(note).to_have_count(0)


class TestRenameModalProfileNotice:
    """Target-profile provenance notice — which deployment state the
    profile's port names describe, how well they are established, and
    any caveat.  A port id picked from a profile is written verbatim
    into the generated config, so the operator has to be told when the
    names on offer are unverified."""

    NOTICE = '[data-testid="migrate-rename-profile-notice"]'

    def _pick(self, page: Page, vendor: str, model: str) -> None:
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value=vendor)
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value=model)

    def test_notice_hides_and_resets_when_the_profile_is_cleared(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Shown first, so this cannot pass on an element that simply
        ships ``display:none``.  Clearing the model, then the vendor,
        must hide the notice AND drop the stale grade attribute."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        notice = page.locator(self.NOTICE)
        self._pick(page, "cisco_iosxe", "C9300-24UX")
        expect(notice).to_be_visible()
        assert notice.get_attribute("data-evidence") == "capture"
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="")
        expect(notice).to_be_hidden()
        assert notice.get_attribute("data-evidence") is None
        self._pick(page, "cisco_iosxe", "C9300-24UX")
        expect(notice).to_be_visible()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="")
        expect(notice).to_be_hidden()
        assert notice.get_attribute("data-evidence") is None

    def test_ungraded_profile_says_it_is_ungraded(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
        live_server_url: str,
    ):
        """Unset ``evidence`` means nobody has checked the names, not
        that they are fine -- so the notice says so instead of staying
        blank.  Resolved from the live registry so grading a profile
        later does not break this test."""
        profiles = page.request.get(
            live_server_url + "/api/v1/migration/target-profiles"
        ).json()
        ungraded = [
            p for p in profiles if not p.get("evidence") and p.get("ports")
        ]
        assert ungraded, "every profile is graded now -- retire this test"
        target = ungraded[0]
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        self._pick(page, target["vendor"], target["model"])
        notice = page.locator(self.NOTICE)
        expect(notice).to_be_visible()
        assert notice.get_attribute("data-evidence") == "ungraded"
        assert "notice-warn" not in (notice.get_attribute("class") or "")
        expect(page.locator(
            '[data-testid="migrate-rename-profile-notice-evidence"]'
        )).to_contain_text("not yet graded")

    def test_notice_states_the_deployment_the_port_names_describe(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """An Aruba 2930F port is ``24`` standalone and ``1/24`` as a
        VSF member; the profile describes one of those and says which."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        self._pick(page, "aruba_aoss", "2930F-48G-PoEP")
        notice = page.locator(self.NOTICE)
        expect(notice).to_be_visible()
        state = page.locator(
            '[data-testid="migrate-rename-profile-notice-state"]'
        )
        expect(state).to_contain_text("standalone")

    def test_capture_backed_profile_says_so_without_alarm(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        self._pick(page, "cisco_iosxe", "C9300-24UX")
        notice = page.locator(self.NOTICE)
        expect(notice).to_be_visible()
        assert notice.get_attribute("data-evidence") == "capture"
        # The C9300 profiles carry a caveat about network modules, but
        # the notice goes amber only for an `inferred` grade.
        expect(page.locator(
            '[data-testid="migrate-rename-profile-notice-caveat"]'
        )).to_contain_text("network module")
        assert "notice-warn" not in (notice.get_attribute("class") or "")
        expect(page.locator(
            '[data-testid="migrate-rename-profile-notice-evidence"]'
        )).to_contain_text("real capture")

    def test_unverified_profile_is_flagged_amber_with_its_caveat(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
        live_server_url: str,
    ):
        """Resolves an ``inferred`` profile from the live registry
        rather than naming one: a shipped profile graded so (pinned
        by ``tests/unit/migration/test_target_profile_evidence.py``)
        or the synthetic profile ``conftest.py`` adds to the e2e
        server's definitions directory."""
        profiles = page.request.get(
            live_server_url + "/api/v1/migration/target-profiles"
        ).json()
        inferred = [p for p in profiles if p.get("evidence") == "inferred"]
        assert inferred, "no profile is graded `inferred` any more"
        target = inferred[0]
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        self._pick(page, target["vendor"], target["model"])
        notice = page.locator(self.NOTICE)
        expect(notice).to_be_visible()
        assert "notice-warn" in (notice.get_attribute("class") or "")
        # Amber is paint; the class only asks for it.
        assert alike(
            painted_background(notice),
            painted_token(page, TOP, "--badge-partial-bg"),
        )
        caveat = page.locator(
            '[data-testid="migrate-rename-profile-notice-caveat"]'
        )
        expect(caveat).to_have_text(target["caveat"])
        # The ink is read on the parts that hold the words.
        grade = page.locator(
            '[data-testid="migrate-rename-profile-notice-evidence"]'
        )
        for part in (grade, caveat):
            assert ink(part) == token_ink(page, "--feedback-warn-text")

    def test_notice_is_ports_pane_only(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """The notice is about PORT names; it must not follow the
        operator onto the VLAN pane, and must come back with them."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        self._pick(page, "aruba_aoss", "2930F-48G-PoEP")
        notice = page.locator(self.NOTICE)
        expect(notice).to_be_visible()
        fitcheck = page.locator('[data-testid="migrate-rename-fitcheck"]')
        expect(fitcheck).to_be_visible()
        page.locator('[data-testid="migrate-rename-rail-vlans"]').click()
        expect(notice).to_be_hidden()
        expect(fitcheck).to_be_hidden()
        # An override edit on the VLAN pane refreshes the summary, which
        # re-runs both renderers.  Neither may come back while the
        # ports pane is inactive (the ports banner used to).
        page.locator(
            '[data-testid="migrate-rename-vlan-override-10"]'
        ).fill("110")
        expect(notice).to_be_hidden()
        expect(fitcheck).to_be_hidden()
        page.locator('[data-testid="migrate-rename-rail-ports"]').click()
        expect(notice).to_be_visible()
        expect(fitcheck).to_be_visible()


class TestRenameModalOffProfileAutoTarget:
    """Selecting a profile does not change auto-translated names: the
    translator derives a target name from the shape of the source name
    (Cisco ``GigabitEthernet1/0/1`` becomes AOS-S ``1/1``) whatever
    model is chosen.  When the auto name is not a port the selected
    profile lists, the row says so -- otherwise the default the operator
    leaves in place is a port the chosen device does not have."""

    ROW = '[data-testid="migrate-rename-row-GigabitEthernet1/0/1"]'
    MARK = '[data-testid="migrate-rename-offprofile-GigabitEthernet1/0/1"]'

    def _pick(self, page: Page, vendor: str, model: str) -> None:
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value=vendor)
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value=model)

    def test_auto_name_absent_from_the_profile_is_marked(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """A standalone 2930F lists bare ``1``..``52``; the auto name
        is the stacked form ``1/1``."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        row = page.locator(self.ROW)
        # No profile -> nothing to compare against -> no mark.
        assert "has-offprofile" not in (row.get_attribute("class") or "")
        self._pick(page, "aruba_aoss", "2930F-48G-PoEP")
        row = page.locator(self.ROW)
        assert "has-offprofile" in (row.get_attribute("class") or "")
        mark = page.locator(self.MARK)
        expect(mark).to_be_visible()
        assert "1/1 is not a port on" in (mark.get_attribute("title") or "")
        expect(page.locator(
            '[data-testid="migrate-rename-section-offprofile-physical"]'
        )).to_contain_text("not on profile")
        # Choosing a real port clears it.
        choose_override(page, "GigabitEthernet1/0/1", "12")
        row = page.locator(self.ROW)
        assert "has-offprofile" not in (row.get_attribute("class") or "")
        expect(page.locator(self.MARK)).to_have_count(0)

    def test_auto_name_the_profile_lists_is_not_marked(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """The 3810M profile describes stack member 1, whose ports ARE
        ``1/1``.. -- so the same auto name is on-profile there."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        self._pick(page, "aruba_aoss", "3810M-48G-PoEP")
        row = page.locator(self.ROW)
        assert "has-offprofile" not in (row.get_attribute("class") or "")
        expect(page.locator(self.MARK)).to_have_count(0)
        # The LAG row's auto name (Trk1) is one of the profile's LAGs.
        lag_row = page.locator(
            '[data-testid="migrate-rename-row-Port-channel1"]'
        )
        assert "has-offprofile" not in (lag_row.get_attribute("class") or "")


class TestRenameModalLeftRail:
    """P2C3 added a left-rail category nav with Ports + VLANs panes.
    Clicking a rail button swaps the visible category pane; counts
    on the rail buttons reflect each category's row count."""

    def test_rail_renders_with_ports_active_by_default(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        rail = page.locator('[data-testid="migrate-rename-rail"]')
        expect(rail).to_be_visible()
        # Ports pane starts active; VLANs pane starts hidden.
        ports_pane = page.locator('[data-testid="migrate-rename-ports-pane"]')
        vlans_pane = page.locator('[data-testid="migrate-rename-vlans-pane"]')
        # "active" CSS class drives visibility via the
        # .mig-rename-category-pane.active { display:block; } rule.
        ports_cls = ports_pane.get_attribute("class") or ""
        vlans_cls = vlans_pane.get_attribute("class") or ""
        assert "active" in ports_cls
        assert "active" not in vlans_cls

    def test_clicking_vlans_rail_activates_vlans_pane(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator('[data-testid="migrate-rename-rail-vlans"]').click()
        # Active class flips.
        ports_pane = page.locator('[data-testid="migrate-rename-ports-pane"]')
        vlans_pane = page.locator('[data-testid="migrate-rename-vlans-pane"]')
        expect(vlans_pane).to_be_visible()
        ports_cls = ports_pane.get_attribute("class") or ""
        vlans_cls = vlans_pane.get_attribute("class") or ""
        assert "active" in vlans_cls
        assert "active" not in ports_cls

    def test_vlan_row_renders_for_source_vlan(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator('[data-testid="migrate-rename-rail-vlans"]').click()
        # VLAN 10 is declared in the Cisco fixture; row should render.
        row = page.locator('[data-testid="migrate-rename-vlan-row-10"]')
        expect(row).to_be_visible()
        override = page.locator('[data-testid="migrate-rename-vlan-override-10"]')
        expect(override).to_be_visible()

    def test_what_a_drop_takes_is_said_before_it_is_chosen(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """The interface of a dropped VLAN goes with it, and so does a
        sub-interface with its tag: the operator reads that above the
        drop buttons, not in the job's warnings afterwards."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator('[data-testid="migrate-rename-rail-vlans"]').click()
        note = page.locator('[data-testid="migrate-rename-vlans-drop-note"]')
        drop = page.locator('[data-testid="migrate-rename-vlan-drop-10"]')
        expect(drop).to_have_text("drop")
        expect(note).to_be_visible()
        for words in ("routed interface", "sub-interface", "addresses", "static routes"):
            expect(note).to_contain_text(words)
        above, below = note.bounding_box(), drop.bounding_box()
        assert above and below
        assert above["y"] + above["height"] <= below["y"]
        # Once, also after the table is drawn again.
        drop.click()
        expect(drop).to_have_text("un-drop")
        expect(note).to_have_count(1)

    def test_vlan_rail_count_matches_source_vlans(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        count = page.locator(
            '[data-testid="migrate-rename-rail-vlans-count"]'
        )
        # The Cisco fixture declares exactly one VLAN (id 10).
        expect(count).to_have_text("1")

    def test_vlan_override_updates_summary(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator('[data-testid="migrate-rename-rail-vlans"]').click()
        # Override VLAN 10 → 100.
        page.locator(
            '[data-testid="migrate-rename-vlan-override-10"]'
        ).fill("100")
        # VLAN sub-summary appears with the override count.
        sub = page.locator('[data-testid="migrate-rename-summary-vlans"]')
        expect(sub).to_be_visible()
        expect(sub).to_contain_text("override")


class TestRenameModalLocalStoragePersistence:
    """Overrides persist across page reloads under a hostname-scoped
    localStorage key.  Reset-all clears the saved state."""

    def test_override_persists_across_reload(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page, live_server_url: str,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator('[data-testid="migrate-rename-rail-vlans"]').click()
        page.locator(
            '[data-testid="migrate-rename-vlan-override-10"]'
        ).fill("555")
        # Wait a tick so the input handler writes to localStorage.
        page.wait_for_timeout(100)
        # Reload the page, re-run the same translation, re-open the modal.
        # localStorage survives the reload and should restore the 555 override.
        mp = migrate_with_cisco_to_aruba
        page.reload()
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("cisco_iosxe_cli")
        mp.pick_target("aruba_aoss")
        mp.fill_raw(_CISCO_SRC)
        mp.submit_and_wait()
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator('[data-testid="migrate-rename-rail-vlans"]').click()
        restored = page.locator(
            '[data-testid="migrate-rename-vlan-override-10"]'
        )
        expect(restored).to_have_value("555")
        # Status line tells the operator that prior state was restored.
        status = page.locator('[data-testid="migrate-rename-status"]')
        expect(status).to_contain_text("Restored")

    def test_reset_all_clears_persisted_state(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator('[data-testid="migrate-rename-rail-vlans"]').click()
        page.locator(
            '[data-testid="migrate-rename-vlan-override-10"]'
        ).fill("777")
        page.wait_for_timeout(100)
        # Reset clears the user maps + the saved ack.
        page.locator('[data-testid="migrate-rename-modal-reset"]').click()
        override = page.locator(
            '[data-testid="migrate-rename-vlan-override-10"]'
        )
        expect(override).to_have_value("")
        # localStorage should no longer have the ack entry.
        remaining = page.evaluate(
            "() => { var hits = []; for (var i = 0; i < localStorage.length; i++) "
            "{ var k = localStorage.key(i); if (k && k.indexOf('netcanon.rename-ack.') === 0) "
            "hits.push(k); } return hits; }"
        )
        assert remaining == []


# Cisco config carrying local users — exercises P2C4's local-users
# pane which needs non-empty source_local_users on the job.  The
# base _CISCO_SRC fixture at the top of this file declares no
# usernames, so tests below use their own config.
_CISCO_WITH_USERS_SRC = """hostname test-sw-users
!
username admin privilege 15 secret 5 $1$abc$fake
username operator privilege 5 secret 5 $1$def$fake
username svc-backup-2019 privilege 1 secret 5 $1$ghi$fake
!
vlan 10
 name users
!
interface GigabitEthernet1/0/1
 switchport mode access
 switchport access vlan 10
!
end
"""


@pytest.fixture()
def migrate_with_cisco_users_to_aruba(page: Page, live_server_url: str):
    """Translate a Cisco config WITH usernames → Aruba, return the
    MigratePage instance on results view.  Separate from the
    default migrate_with_cisco_to_aruba fixture because the base
    config has no username lines — the local-users pane needs at
    least one source user to enumerate."""
    mp = MigratePage(page)
    page.goto(live_server_url + "/migrate")
    mp.source_select.wait_for(state="visible", timeout=5_000)
    mp.pick_source("cisco_iosxe_cli")
    mp.pick_target("aruba_aoss")
    mp.fill_raw(_CISCO_WITH_USERS_SRC)
    mp.submit_and_wait()
    return mp


class TestRenameModalPaneScopedControls:
    """The target-profile dropdowns + fit-check banner in the modal
    header drive ports-pane-specific behaviour (dropdown-vs-freetext
    rows, per-kind capacity counts).  They have no effect on VLAN /
    local-users panes, so those panes hide the controls to prevent
    operators from thinking they need to pick a profile first."""

    def test_target_profile_group_visible_on_ports_pane(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        group = page.locator(
            '[data-testid="migrate-rename-target-profile-group"]'
        )
        expect(group).to_be_visible()

    def test_target_profile_group_hidden_on_vlans_pane(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-vlans"]'
        ).click()
        group = page.locator(
            '[data-testid="migrate-rename-target-profile-group"]'
        )
        expect(group).to_be_hidden()

    def test_target_profile_group_restores_on_returning_to_ports(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # Leave ports → hidden.
        page.locator(
            '[data-testid="migrate-rename-rail-vlans"]'
        ).click()
        # Return to ports → visible again.
        page.locator(
            '[data-testid="migrate-rename-rail-ports"]'
        ).click()
        group = page.locator(
            '[data-testid="migrate-rename-target-profile-group"]'
        )
        expect(group).to_be_visible()


class TestRenameModalPerPaneFitCheck:
    """Per-pane fit-check banners.  Each pane (VLANs, local_users)
    owns its own banner that surfaces when the active target
    profile declares a capacity limit for that category AND the
    source tree's count for that category is known.  Hidden when
    no profile is picked OR the profile doesn't declare the limit
    — same discipline as the ports fit-check."""

    def test_vlan_fitcheck_hidden_without_profile(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Modal opens with no vendor selected → VLAN fit-check
        stays hidden."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        # Clear the auto-suggested vendor so no profile is active.
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="")
        page.locator(
            '[data-testid="migrate-rename-rail-vlans"]'
        ).click()
        banner = page.locator(
            '[data-testid="migrate-rename-vlans-fitcheck"]'
        )
        expect(banner).to_be_hidden()

    def test_vlan_fitcheck_visible_when_profile_declares_limit(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Aruba 2930F-48G-PoEP declares max_vlans=2048 in its
        shipped YAML.  Picking it should show a green OK banner
        ('1 / 2048' for our 1-VLAN fixture)."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-target-vendor-select"]'
        ).select_option(value="aruba_aoss")
        page.locator(
            '[data-testid="migrate-rename-target-model-select"]'
        ).select_option(value="2930F-48G-PoEP")
        page.locator(
            '[data-testid="migrate-rename-rail-vlans"]'
        ).click()
        banner = page.locator(
            '[data-testid="migrate-rename-vlans-fitcheck"]'
        )
        expect(banner).to_be_visible()
        expect(banner).to_contain_text("VLAN fit")
        # OK state — CSS class includes fit / ok indicators.
        cls = banner.get_attribute("class") or ""
        assert "mig-banner-ok" in cls

    # The previously-shipped ``test_vlan_fitcheck_hidden_when_limit_undeclared``
    # test selected an OPNsense profile under the assumption that OPNsense
    # profiles left ``max_vlans`` unset.  The item-7 data-enrichment
    # commit (``3f311b5``) populated max_vlans=4094 on every OPNsense
    # profile, making the scenario unreachable through shipped profiles.
    # The renderer's "limit undeclared → hidden" branch is still
    # covered by the schema unit tests in
    # ``tests/unit/migration/test_target_profile_schema.py`` (which
    # test ``TargetProfile(max_vlans=None)`` directly) and by the
    # ``test_vlan_fitcheck_hidden_without_profile`` sibling test
    # above (which exercises the no-profile-picked branch that the
    # renderer treats identically).  Deleting this test rather than
    # re-writing it against a synthetic unset-limit profile — less
    # fiddly and equally well covered.


class TestRenameModalCompatBanner:
    """Target-codec compatibility banner on the local-users pane.

    **Post-Option-A state (current):** every shipped bidirectional
    codec round-trips CanonicalLocalUser, so no banner should fire
    on any target.  The banner element + renderer stay in the UI
    as an extension point for future codecs that genuinely DON'T
    round-trip a category (SNMP, RADIUS, etc. when their rename
    panes ship) — the ``renderCompatBanners`` JS reads
    ``CodecInfo.unsupported_rename_categories`` which is currently
    empty on every shipped codec.

    **Pre-Option-A state:** OPNsense + FortiGate listed
    ``{"local_users"}`` under their ``unsupported_rename_categories``
    class attr because an earlier incorrect assumption said those
    codecs kept user blocks in raw_sections.  In fact both already
    parse + render users end-to-end (see
    test_local_users_wire_through.py).  Option A removed those
    false declarations; the integration test
    ``test_unsupported_rename_categories_exposed`` now locks in
    the all-empty state."""

    def test_banner_hidden_cisco_to_aruba(
        self, migrate_with_cisco_to_aruba: MigratePage, page: Page,
    ):
        """Baseline: Cisco → Aruba, no shipped compat issues."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        banner = page.locator(
            '[data-testid="migrate-rename-local-users-compat"]'
        )
        expect(banner).to_be_hidden()

    def test_banner_hidden_cisco_to_opnsense(
        self, page: Page, live_server_url: str,
    ):
        """Post-Option-A: OPNsense round-trips local_users.  Pre-
        fix this test asserted the banner was VISIBLE; fixed to
        assert hidden now that the false declaration is cleared."""
        mp = MigratePage(page)
        page.goto(live_server_url + "/migrate")
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("cisco_iosxe_cli")
        mp.pick_target("opnsense")
        mp.fill_raw(
            "hostname test-sw\n!\n"
            "username admin privilege 15 secret 5 $1$abc$fake\n!\n"
        )
        mp.submit_and_wait()
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        banner = page.locator(
            '[data-testid="migrate-rename-local-users-compat"]'
        )
        expect(banner).to_be_hidden()

    def test_banner_hidden_cisco_to_fortigate(
        self, page: Page, live_server_url: str,
    ):
        """Post-Option-A: FortiGate round-trips local_users."""
        mp = MigratePage(page)
        page.goto(live_server_url + "/migrate")
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("cisco_iosxe_cli")
        mp.pick_target("fortigate_cli")
        mp.fill_raw(
            "hostname test-sw\n!\n"
            "username admin privilege 15 secret 5 $1$abc$fake\n!\n"
        )
        mp.submit_and_wait()
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        banner = page.locator(
            '[data-testid="migrate-rename-local-users-compat"]'
        )
        expect(banner).to_be_hidden()


class TestRenameModalLocalUsersPane:
    """P2C4 added a third rail category for local-user renaming.
    Structural parallel to the VLAN pane — enumerates every user
    declared in the source, offers free-text rename + drop actions."""

    def test_rail_button_renders_with_count(
        self, migrate_with_cisco_users_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        btn = page.locator('[data-testid="migrate-rename-rail-local-users"]')
        expect(btn).to_be_visible()
        count = page.locator(
            '[data-testid="migrate-rename-rail-local-users-count"]'
        )
        # Cisco fixture declares 3 users (admin / operator / svc-backup-2019).
        expect(count).to_have_text("3")

    def test_clicking_rail_activates_local_users_pane(
        self, migrate_with_cisco_users_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        ports_pane = page.locator('[data-testid="migrate-rename-ports-pane"]')
        users_pane = page.locator('[data-testid="migrate-rename-local-users-pane"]')
        expect(users_pane).to_be_visible()
        assert "active" in (users_pane.get_attribute("class") or "")
        assert "active" not in (ports_pane.get_attribute("class") or "")

    def test_user_row_renders_for_source_user(
        self, migrate_with_cisco_users_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        row = page.locator(
            '[data-testid="migrate-rename-local-user-row-admin"]'
        )
        expect(row).to_be_visible()
        override = page.locator(
            '[data-testid="migrate-rename-local-user-override-admin"]'
        )
        expect(override).to_be_visible()

    def test_override_updates_summary(
        self, migrate_with_cisco_users_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        page.locator(
            '[data-testid="migrate-rename-local-user-override-admin"]'
        ).fill("netadmin")
        sub = page.locator(
            '[data-testid="migrate-rename-summary-local-users"]'
        )
        expect(sub).to_be_visible()
        expect(sub).to_contain_text("override")

    def test_drop_link_cycles_states(
        self, migrate_with_cisco_users_to_aruba: MigratePage, page: Page,
    ):
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        drop_link = page.locator(
            '[data-testid="migrate-rename-local-user-drop-svc-backup-2019"]'
        )
        # Default state: "drop".
        expect(drop_link).to_have_text("drop")
        drop_link.click()
        # After click: "un-drop".
        expect(drop_link).to_have_text("un-drop")

    def test_override_persists_across_reload(
        self,
        migrate_with_cisco_users_to_aruba: MigratePage,
        page: Page,
        live_server_url: str,
    ):
        """localStorage ack schema v1 is additive — local_users map
        persists alongside ports + vlans under the same key."""
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        page.locator(
            '[data-testid="migrate-rename-local-user-override-admin"]'
        ).fill("superadmin")
        page.wait_for_timeout(100)
        # Reload + re-run translation + re-open modal.
        mp = migrate_with_cisco_users_to_aruba
        page.reload()
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("cisco_iosxe_cli")
        mp.pick_target("aruba_aoss")
        mp.fill_raw(_CISCO_WITH_USERS_SRC)
        mp.submit_and_wait()
        page.locator('[data-testid="migrate-rename-open-btn"]').click()
        page.locator(
            '[data-testid="migrate-rename-rail-local-users"]'
        ).click()
        restored = page.locator(
            '[data-testid="migrate-rename-local-user-override-admin"]'
        )
        expect(restored).to_have_value("superadmin")
        # Status line reflects user-count in restore notice.
        status = page.locator('[data-testid="migrate-rename-status"]')
        expect(status).to_contain_text("user")


_CISCO_TWO_COMMUNITIES = """\
hostname CoreSw01
!
snmp-server community zzro RO
snmp-server community zzrw RW
!
end
"""


class TestRenameModalSnmpCommunities:
    """The SNMP pane has a row for each community of the source, by
    position, and holds Apply while two of them end on one string."""

    def test_a_row_for_each_community(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "arista_eos", _CISCO_TWO_COMMUNITIES)
        page.locator(_tid("migrate-rename-rail-snmp")).click()
        expect(page.locator(_tid("migrate-rename-snmp-community-row-0"))).to_contain_text("zzro")
        expect(page.locator(_tid("migrate-rename-snmp-community-row-1"))).to_contain_text("zzrw")
        expect(page.locator(_tid("migrate-rename-snmp-community-row-2"))).to_have_count(0)

    def test_two_communities_typed_onto_one_hold_apply(
        self, page: Page, live_server_url: str,
    ):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "arista_eos", _CISCO_TWO_COMMUNITIES)
        page.locator(_tid("migrate-rename-rail-snmp")).click()
        override = page.locator(_tid("migrate-rename-snmp-community-override-1"))
        override.click()
        override.press_sequentially("zzro")
        override.press("Tab")
        apply_btn = page.locator(_tid("migrate-rename-apply-btn"))
        expect(apply_btn).to_be_disabled()
        assert page.locator(_tid("migrate-rename-apply-why")).inner_text() == (
            "Apply is held: two SNMP communities end on one name."
        )
        expect(page.locator(_tid("migrate-rename-snmp-community-row-1"))).to_have_class(
            re.compile(r"\bhas-collision\b")
        )
        # Another string: free again, and the map names the second only.
        override.click()
        override.press("Control+a")
        override.press_sequentially("zznew")
        override.press("Tab")
        expect(apply_btn).to_be_enabled()
        expect(page.locator(".has-collision")).to_have_count(0)
        assert _apply(page)["snmp_community_rename_map"] == {"zzrw": "zznew"}

_CISCO_TWO_OF_EACH_SERVER = """\
hostname CoreSw01
!
ip name-server 192.0.2.53 192.0.2.54
ntp server 192.0.2.1
ntp server 192.0.2.2
logging host 192.0.2.81
logging host 192.0.2.82
!
interface GigabitEthernet1/0/1
 ip address 192.0.2.10 255.255.255.0
!
end
"""


_CISCO_RADIUS = """hostname CoreSw01
!
radius-server host 192.0.2.77 auth-port 1645 acct-port 1646 key PlainRadiusSecretOne
radius-server host 192.0.2.78 key 7 0FAKE7RADIUSBLOB22
!
interface GigabitEthernet1/0/1
 ip address 192.0.2.10 255.255.255.0
!
end
"""


class TestRenameModalServers:
    """The NTP, DNS, syslog and RADIUS panes have a row for each host of the source's
    list, in its order; a rename and a drop are sent as entries of the
    pane's map, and text that is no host is not sent at all."""

    def test_a_row_for_each_server_in_its_order(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "juniper_junos", _CISCO_TWO_OF_EACH_SERVER)
        expect(page.locator(_tid("migrate-rename-rail-ntp-count"))).to_have_text("2")
        expect(page.locator(_tid("migrate-rename-rail-dns-count"))).to_have_text("2")
        expect(page.locator(_tid("migrate-rename-rail-syslog-count"))).to_have_text("2")
        page.locator(_tid("migrate-rename-rail-ntp")).click()
        expect(page.locator(_tid("migrate-rename-ntp-pane"))).to_be_visible()
        rows = page.locator(_tid("migrate-rename-ntp-table") + " tbody tr")
        expect(rows).to_have_count(2)
        expect(rows.nth(0)).to_have_attribute("data-testid", "migrate-rename-ntp-server-row-192.0.2.1")
        expect(rows.nth(1)).to_have_attribute("data-testid", "migrate-rename-ntp-server-row-192.0.2.2")
        page.locator(_tid("migrate-rename-rail-dns")).click()
        expect(page.locator(_tid("migrate-rename-dns-server-row-192.0.2.54"))).to_be_visible()

    def test_a_rename_and_a_drop_are_sent_and_applied(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "juniper_junos", _CISCO_TWO_OF_EACH_SERVER)
        page.locator(_tid("migrate-rename-rail-ntp")).click()
        override = page.locator(_tid("migrate-rename-ntp-server-override-192.0.2.1"))
        override.click()
        override.press_sequentially("ntp.example.net")
        override.press("Tab")
        page.locator(_tid("migrate-rename-ntp-server-drop-192.0.2.2")).click()
        expect(page.locator(_tid("migrate-rename-summary-ntp"))).to_contain_text("NTP: 1 override / 1 drop")
        sent = _apply(page)
        assert sent["ntp_server_rename_map"] == {"192.0.2.1": "ntp.example.net", "192.0.2.2": None}
        assert "dns_server_rename_map" not in sent
        expect(page.locator(_tid("migrate-rename-ntp-server-row-192.0.2.1"))).to_contain_text("ntp.example.net")
        preview = page.locator(_tid("migrate-rename-preview"))
        expect(preview).to_contain_text("set system ntp server ntp.example.net")
        expect(preview).not_to_contain_text("ntp server 192.0.2.2")

    def test_a_syslog_rename_and_a_drop_are_sent_and_applied(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "juniper_junos", _CISCO_TWO_OF_EACH_SERVER)
        page.locator(_tid("migrate-rename-rail-syslog")).click()
        expect(page.locator(_tid("migrate-rename-syslog-pane"))).to_be_visible()
        override = page.locator(_tid("migrate-rename-syslog-server-override-192.0.2.81"))
        override.click()
        override.press_sequentially("logs.example.net")
        override.press("Tab")
        page.locator(_tid("migrate-rename-syslog-server-drop-192.0.2.82")).click()
        expect(page.locator(_tid("migrate-rename-summary-syslog"))).to_contain_text(
            "Syslog: 1 override / 1 drop"
        )
        sent = _apply(page)
        assert sent["syslog_server_rename_map"] == {"192.0.2.81": "logs.example.net", "192.0.2.82": None}
        assert "ntp_server_rename_map" not in sent
        preview = page.locator(_tid("migrate-rename-preview"))
        expect(preview).to_contain_text("set system syslog host logs.example.net any any")
        expect(preview).not_to_contain_text("192.0.2.82")

    def test_a_radius_rename_keeps_its_secret_and_no_blob_reaches_the_page(
        self, page: Page, live_server_url: str,
    ):
        """The RADIUS pane lists hosts; a rename is sent as an entry of
        its map, and the server keeps its secret in the output.  The
        type 7 blob EOS does not take is on no part of the page."""
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "arista_eos", _CISCO_RADIUS)
        expect(page.locator(_tid("migrate-rename-rail-radius-count"))).to_have_text("2")
        page.locator(_tid("migrate-rename-rail-radius")).click()
        expect(page.locator(_tid("migrate-rename-radius-pane"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-radius-compat"))).to_be_hidden()
        override = page.locator(_tid("migrate-rename-radius-server-override-192.0.2.77"))
        override.click()
        override.press_sequentially("radius.example.net")
        override.press("Tab")
        page.locator(_tid("migrate-rename-radius-server-drop-192.0.2.78")).click()
        expect(page.locator(_tid("migrate-rename-summary-radius"))).to_contain_text(
            "RADIUS: 1 override / 1 drop"
        )
        sent = _apply(page)
        assert sent["radius_server_rename_map"] == {"192.0.2.77": "radius.example.net", "192.0.2.78": None}
        preview = page.locator(_tid("migrate-rename-preview"))
        expect(preview).to_contain_text("radius-server host radius.example.net")
        assert "0FAKE7RADIUSBLOB22" not in page.content()

    def test_a_target_that_writes_no_radius_server_shows_the_banner(
        self, page: Page, live_server_url: str,
    ):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "juniper_junos", _CISCO_RADIUS)
        page.locator(_tid("migrate-rename-rail-radius")).click()
        expect(page.locator(_tid("migrate-rename-radius-compat"))).to_be_visible()

    def test_two_made_one_are_marked_and_apply_is_not_held(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "juniper_junos", _CISCO_TWO_OF_EACH_SERVER)
        page.locator(_tid("migrate-rename-rail-dns")).click()
        override = page.locator(_tid("migrate-rename-dns-server-override-192.0.2.54"))
        override.click()
        override.press_sequentially("192.0.2.53")
        override.press("Tab")
        expect(page.locator(_tid("migrate-rename-dns-server-row-192.0.2.54"))).to_have_class(
            re.compile(r"\bhas-collision\b")
        )
        expect(page.locator(_tid("migrate-rename-dns-server-merge-192.0.2.54"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()

    def test_text_that_is_no_host_is_not_sent(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "juniper_junos", _CISCO_TWO_OF_EACH_SERVER)
        page.locator(_tid("migrate-rename-rail-ntp")).click()
        override = page.locator(_tid("migrate-rename-ntp-server-override-192.0.2.1"))
        override.click()
        override.press_sequentially("not a host")
        override.press("Tab")
        expect(override).to_have_attribute("aria-invalid", "true")
        expect(override).to_have_value("not a host")
        assert "ntp_server_rename_map" not in _apply(page)


_CISCO_TRAP_HOSTS = """hostname CoreSw01
!
snmp-server community fakeReadCommunity RO
snmp-server host 192.0.2.161 version 2c FakeTrapCommunityA
snmp-server host 192.0.2.162 version 2c FakeTrapCommunityB
!
interface GigabitEthernet1/0/1
 ip address 192.0.2.10 255.255.255.0
!
end
"""


class TestRenameModalTrapHosts:
    """The SNMP trap-host pane has a row for each address the source sends
    notifications to; a rename and a drop are sent as entries of its
    map, a target that is the row's own address spelled otherwise is
    "keep" and is not sent, a host name is not sent, and no community
    reaches the page outside the output."""

    def test_a_rename_and_a_drop_are_sent_and_applied(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "arista_eos", _CISCO_TRAP_HOSTS)
        expect(page.locator(_tid("migrate-rename-rail-snmp-trap-hosts-count"))).to_have_text("2")
        page.locator(_tid("migrate-rename-rail-snmp-trap-hosts")).click()
        expect(page.locator(_tid("migrate-rename-snmp-trap-hosts-pane"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-snmp-trap-hosts-compat"))).to_be_hidden()
        rows = page.locator(_tid("migrate-rename-snmp-trap-hosts-table") + " tbody tr")
        expect(rows).to_have_count(2)
        override = page.locator(_tid("migrate-rename-snmp-trap-hosts-host-override-192.0.2.161"))
        override.click()
        override.press_sequentially("2001:db8::161")
        override.press("Tab")
        page.locator(_tid("migrate-rename-snmp-trap-hosts-host-drop-192.0.2.162")).click()
        expect(page.locator(_tid("migrate-rename-summary-snmp-trap-hosts"))).to_contain_text(
            "Trap hosts: 1 override / 1 drop"
        )
        sent = _apply(page)
        assert sent["snmp_trap_host_rename_map"] == {"192.0.2.161": "2001:db8::161", "192.0.2.162": None}
        preview = page.locator(_tid("migrate-rename-preview"))
        expect(preview).to_contain_text("snmp-server host 2001:db8::161")
        expect(preview).not_to_contain_text("192.0.2.162")
        # A community is in the output and nowhere else on the page.
        outside = page.content().replace(preview.inner_text(), "")
        assert "FakeTrapCommunityB" not in outside

    def test_a_target_that_writes_no_trap_host_says_so(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "opnsense", _CISCO_TRAP_HOSTS)
        page.locator(_tid("migrate-rename-rail-snmp-trap-hosts")).click()
        expect(page.locator(_tid("migrate-rename-snmp-trap-hosts-compat"))).to_be_visible()

    def test_its_own_address_spelled_otherwise_is_kept_and_not_sent(
        self, page: Page, live_server_url: str,
    ):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "arista_eos", _CISCO_TRAP_HOSTS)
        page.locator(_tid("migrate-rename-rail-snmp-trap-hosts")).click()
        override = page.locator(_tid("migrate-rename-snmp-trap-hosts-host-override-192.0.2.161"))
        override.click()
        override.press_sequentially("192.000.002.161")
        override.press("Tab")
        expect(override).not_to_have_attribute("aria-invalid", "true")
        page.locator(_tid("migrate-rename-snmp-trap-hosts-host-drop-192.0.2.162")).click()
        assert _apply(page)["snmp_trap_host_rename_map"] == {"192.0.2.162": None}

    def test_a_host_name_is_not_sent(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "arista_eos", _CISCO_TRAP_HOSTS)
        page.locator(_tid("migrate-rename-rail-snmp-trap-hosts")).click()
        override = page.locator(_tid("migrate-rename-snmp-trap-hosts-host-override-192.0.2.161"))
        override.click()
        override.press_sequentially("traps.example.net")
        override.press("Tab")
        expect(override).to_have_attribute("aria-invalid", "true")
        assert "snmp_trap_host_rename_map" not in _apply(page)

    def test_two_made_one_are_marked_and_apply_is_not_held(self, page: Page, live_server_url: str):
        _open_modal_on(page, live_server_url, "cisco_iosxe_cli", "arista_eos", _CISCO_TRAP_HOSTS)
        page.locator(_tid("migrate-rename-rail-snmp-trap-hosts")).click()
        override = page.locator(_tid("migrate-rename-snmp-trap-hosts-host-override-192.0.2.162"))
        override.click()
        override.press_sequentially("192.0.2.161")
        override.press("Tab")
        expect(page.locator(_tid("migrate-rename-snmp-trap-hosts-host-merge-192.0.2.162"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()
