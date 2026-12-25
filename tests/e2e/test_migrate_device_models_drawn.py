"""
E2E tests for the device pickers: what is DRAWN and what is SENT.

``test_migrate_device_models.py`` walks the flows.  This module holds
the pickers to what an operator can see and reach, and the server to
what the screen said:

* at a laptop's size, with a stack of ten on each side, the table and
  the Apply button are still inside the modal and under the mouse;
* a colour is read as the pixel that was painted, not as the name of a
  class or the value of a custom property;
* a decision recorded by "Accept as shown" belongs to the pairing it
  was shown for;
* a count on the strip is of what happened, not of what was planned;
* the request Apply sends is read off the wire, for every field Apply
  owns;
* why an Apply did not happen is still in the modal when the toast
  that said it is gone, and that toast takes no click.

The stack, Catalyst, Junos and detection cases run small configs
written here or beside the flows; the corridor cases run the two
committed real captures.  Nothing is mocked.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.drawn import (
    alike,
    choose_override,
    contrast,
    ink,
    override_options,
    painted_background,
    painted_bar,
    painted_ring,
    painted_token,
    token_ink,
)
from tests.e2e.helpers import MigratePage
from tests.e2e.test_migrate_device_models import (
    _CISCO_SRC,
    _FORTIGATE_WITH_A_LOOPBACK_READ_AS_A_PORT,
    _FORTIGATE_WITH_AN_AGGREGATE,
    _ROUTEROS_NAMED,
    CAPTURE_2930F,
    CAPTURE_2930M,
    LEFT_OUT_THE_ACCOUNT,
    REPO_ROOT,
    SOURCE_2930F_48G,
    TARGET_2930M_24G,
    TARGET_2930M_48G,
    _apply,
    _declare,
    _dropped,
    _open,
    _open_fabric,
    _pick_a_two_member_stack,
    _pick_target,
    _plan,
    _source_note,
    _target_note,
    _tid,
    _translate,
)
from tests.fixtures.model_families import MARKUP_FAMILY_MODEL_OPTION, MARKUP_RAN

pytestmark = pytest.mark.e2e

_STACK_BANNER = "; hpStack_WC Configuration Editor; Created on release #WC.16.07.0003\n"


@pytest.fixture()
def aoss_2930f(page: Page, live_server_url: str) -> MigratePage:
    """A 2930F config translated AOS-S to AOS-S, modal open."""
    mp = _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
    page.locator(_tid("migrate-rename-open-btn")).click()
    expect(page.locator(_tid("migrate-rename-modal"))).to_be_visible()
    return mp


def _stack_of(count: int, part: str = "JL322A", hostname: str = "stack") -> str:
    """A 2930M backplane stack of *count* members that uses a few
    ports of each."""
    members = "".join(f'   member {n} type "{part}"\n' for n in range(1, count + 1))
    used = ",".join(f"{n}/1-{n}/4" for n in range(1, count + 1))
    return (
        _STACK_BANNER
        + f'hostname "{hostname}"\n'
        + "stacking\n" + members + "   exit\n"
        + f"vlan 1\n   untagged {used}\n   exit\n"
    )


def _add_target_members(page: Page, upto: int) -> None:
    add = page.locator(_tid("migrate-device-target-add-member"))
    for rank in range(1, upto):
        add.click()
        expect(page.locator(_tid(f"migrate-device-target-member-{rank}"))).to_be_attached()


def _box(page: Page, selector: str) -> dict:
    return page.evaluate(
        """(selector) => {
            const r = document.querySelector(selector).getBoundingClientRect();
            return {top: r.top, bottom: r.bottom, left: r.left, right: r.right,
                    height: r.height, width: r.width};
        }""",
        selector,
    )


# ---------------------------------------------------------------------------
# Layout: the pickers do not push the table or Apply out of the modal
# ---------------------------------------------------------------------------


class TestTheTableAndApplyStayInTheModal:
    """The device rows, both notes and the strip sit above the table.
    They used to be fixed-height items in a box that clipped: a stack
    of four pushed the table to nothing and the footer out of the
    modal, where a mouse cannot follow (Playwright's ``click`` scrolls
    a clipped element into view, so no test that only clicked could
    see it).  These read where things ARE."""

    @pytest.mark.parametrize(
        "width,height", [(1366, 768), (1280, 720), (1920, 1080), (1024, 600)],
    )
    def test_ten_members_a_side_leave_rows_and_a_reachable_apply(
        self, page: Page, live_server_url: str, width: int, height: int,
    ) -> None:
        page.set_viewport_size({"width": width, "height": height})
        _open(page, live_server_url, _stack_of(10))
        # The source: ten members, read from the config.
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("480 ports")
        _pick_target(page, TARGET_2930M_48G)
        _add_target_members(page, 10)
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("480 ports")
        _apply(page)
        expect(_plan(page)).to_contain_text("Ports paired by position")
        # The target's member list is open (the operator built it), so
        # the strip that says what happened is far down the region that
        # scrolls.  Apply brings it into view.
        seen = page.evaluate(
            """() => {
                const top = document.getElementById('mig-rename-modal-top').getBoundingClientRect();
                const strip = document.querySelector('[data-testid="migrate-rename-plan-paired"]')
                    .getBoundingClientRect();
                return strip.top >= top.top - 0.5 && strip.bottom <= top.bottom + 0.5;
            }"""
        )
        assert seen, "the strip is not in view after Apply"

        modal = _box(page, "#mig-rename-modal")
        apply_box = _box(page, "#mig-rename-apply-btn")
        assert page.evaluate("document.getElementById('mig-rename-modal').scrollTop") == 0
        # The button is inside the modal's box and it is what a click
        # at its centre lands on.
        assert apply_box["bottom"] <= modal["bottom"] + 0.5
        assert apply_box["bottom"] <= height
        hit = page.evaluate(
            """() => {
                const b = document.getElementById('mig-rename-apply-btn').getBoundingClientRect();
                const el = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
                return el && el.id;
            }"""
        )
        assert hit == "mig-rename-apply-btn"
        # The table keeps its floor -- thirteen rem, whatever is above
        # it -- and whole rows lie inside its pane.  How many rows that
        # is depends on the machine's fonts (three here, two on the CI
        # runner's, at eleven rem); the floor does not.
        table = page.evaluate(
            """() => {
                const pane = document.getElementById('mig-rename-table-pane').getBoundingClientRect();
                const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
                const rows = [...document.querySelectorAll('#mig-rename-sections tbody tr')].filter((tr) => {
                    const r = tr.getBoundingClientRect();
                    return r.height > 0 && r.top >= pane.top && r.bottom <= pane.bottom;
                }).length;
                return {rows: rows, height: pane.height, floor: 13 * rem};
            }"""
        )
        assert table["height"] >= table["floor"] - 1, table
        assert table["rows"] >= 2, table
        # And what is above the table can be scrolled, by itself.
        top = page.evaluate(
            """() => {
                const el = document.getElementById('mig-rename-modal-top');
                return {scroll: el.scrollHeight, client: el.clientHeight,
                        overflow: getComputedStyle(el).overflowY};
            }"""
        )
        assert top["overflow"] == "auto"
        assert top["scroll"] > top["client"]
        # Neither region is squeezed for the other.  The table gives
        # way first, down to its floor; the pickers are not crushed to
        # a sliver because the preview beside the table is long (they
        # were, where both shrank in proportion to what they hold).
        if height >= 720:
            assert top["client"] >= 0.35 * height, top

    def test_a_long_stack_read_from_the_config_folds_under_its_count(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Ten members read from a config are ten lines of controls
        nobody asked for.  They fold under a count that says which
        members they are, and open when asked."""
        _open(page, live_server_url, _stack_of(10))
        fold = page.locator(_tid("migrate-device-source-members-fold"))
        summary = page.locator(_tid("migrate-device-source-members-fold-summary"))
        expect(summary).to_have_text("10 stack members (1\u201310)")
        expect(page.locator(_tid("migrate-device-source-member-9-id"))).to_be_hidden()
        summary.click()
        expect(page.locator(_tid("migrate-device-source-member-9-id"))).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-member-9-id"))).to_have_value("10")
        # An edit redraws the controls; the list the operator opened stays open.
        page.locator(_tid("migrate-device-source-member-9-bay-A")).select_option(value="JL083A")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("484 ports")
        expect(fold).to_have_attribute("open", "")
        expect(page.locator(_tid("migrate-device-source-member-9-id"))).to_be_visible()

    def test_a_list_the_operator_is_adding_to_does_not_fold_under_them(
        self, page: Page, live_server_url: str,
    ) -> None:
        _open(page, live_server_url, CAPTURE_2930F)
        _pick_target(page, TARGET_2930M_48G)
        _add_target_members(page, 6)
        expect(page.locator(_tid("migrate-device-target-members-fold"))).to_have_attribute("open", "")
        expect(page.locator(_tid("migrate-device-target-member-5-id"))).to_be_visible()

    def test_a_stack_is_said_by_runs_of_like_members(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The note names a stack once per run of like members, not
        once per member."""
        _open(page, live_server_url, _stack_of(6))
        said = page.locator(_tid("migrate-device-source-note-device"))
        expect(said).to_have_text(
            re.compile(r"^Source: 6 \u00d7 Aruba 2930M-48G-PoE\+ \(JL322A\) as members 1\u20136 — ")
        )
        # A member of another model breaks the run.
        page.locator(_tid("migrate-device-source-members-fold-summary")).click()
        page.locator(_tid("migrate-device-source-member-5-model")).select_option(value="2930M-24G")
        expect(said).to_have_text(
            re.compile(
                r"^Source: 5 \u00d7 Aruba 2930M-48G-PoE\+ \(JL322A\) as members 1\u20135; "
                r"Aruba 2930M-24G \(JL319A\) as member 6 — "
            )
        )


TOP = "#mig-rename-modal-top"

#: The table's cells are painted on the pane that scrolls them.
PANE = "#mig-rename-table-pane"


def _saved_overrides(page: Page) -> dict:
    """Every rename-override record the page keeps across a reload."""
    return page.evaluate(
        """() => {
            const out = {};
            for (let i = 0; i < localStorage.length; i++) {
                const key = localStorage.key(i);
                if (key.startsWith('netcanon.rename-ack.')) out[key] = JSON.parse(localStorage.getItem(key));
            }
            return out;
        }"""
    )


# ---------------------------------------------------------------------------
# "Accept as shown" is a verdict on one pairing
# ---------------------------------------------------------------------------


class TestAcceptedDecisionsAreForOnePairing:
    """The button records what is on screen as the operator's decision
    for every name still undecided.  It used to write that into the
    operator's own override map, which is sent with every Apply and
    kept across page loads: accept four dropped uplinks, then give the
    target the module that has their ports, and Apply dropped them
    still -- job ``completed``, strip green, "52 paired"."""

    def _accept_four_dropped_uplinks(self, page: Page) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-unplaced"))).to_have_text(
            "4 with no place on the target"
        )
        page.locator(_tid("migrate-rename-plan-accept")).click()
        body = _apply(page)
        assert body["port_rename_map"] == {"49": None, "50": None, "51": None, "52": None}
        expect(_plan(page)).to_have_attribute("data-state", "ok")

    def test_they_are_not_sent_once_the_devices_are_others(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        self._accept_four_dropped_uplinks(page)
        expect(aoss_2930f.output).not_to_contain_text("1/A1")
        # The operator sees the target lacks uplinks and fits the module.
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        expect(_plan(page)).to_have_attribute("data-stale", "true")
        body = _apply(page)
        # The four drops were a verdict on a target with no uplink port.
        assert body["port_rename_map"] == {}
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("52 paired")
        expect(page.locator(_tid("migrate-rename-plan-your-drops"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-auto-49"))).to_have_text("1/A1")
        expect(page.locator(_tid("migrate-rename-row-49"))).not_to_have_class(
            re.compile(r"\bhas-drop\b")
        )
        assert not _dropped(page, "49")
        expect(aoss_2930f.output).to_contain_text("untagged 1/48,1/A1-1/A4")

    def test_they_are_sent_again_while_the_devices_are_the_same(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Forgetting is for other devices.  With the same two, a
        second Apply -- after a VLAN edit, say -- still carries them,
        and closing and reopening the modal does not lose them."""
        self._accept_four_dropped_uplinks(page)
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-row-49"))).to_have_class(
            re.compile(r"\bhas-drop\b")
        )
        assert _dropped(page, "49") and not _dropped(page, "48")
        body = _apply(page)
        assert body["port_rename_map"] == {"49": None, "50": None, "51": None, "52": None}
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        # With an override of the operator's own beside them, the page
        # has something to remember -- and what it remembers is put
        # back when the modal opens.  The four are not in it, and are
        # not lost to it.
        choose_override(page, "3", "__DROP__")
        assert [record["ports"] for record in _saved_overrides(page).values()] == [{"3": None}]
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text(
            "Restored prior overrides"
        )
        body = _apply(page)
        assert body["port_rename_map"] == {
            "3": None, "49": None, "50": None, "51": None, "52": None,
        }

    def test_they_are_not_remembered_across_a_page_load(
        self, aoss_2930f: MigratePage, page: Page, live_server_url: str,
    ) -> None:
        """A verdict on one plan is not kept across a reload, though the
        devices it was made with are: it came back as four drops for a
        job no plan had been made for, once for a job with no device
        declared at all."""
        self._accept_four_dropped_uplinks(page)
        assert [record["ports"] for record in _saved_overrides(page).values()] in ([], [{}])
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        expect(page.locator(_tid("migrate-rename-target-model-select"))).to_have_value(
            TARGET_2930M_48G
        )
        expect(page.locator(_tid("migrate-rename-status"))).not_to_contain_text("Restored")
        expect(page.locator(_tid("migrate-rename-row-49"))).not_to_have_class(
            re.compile(r"\bhas-drop\b")
        )
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        assert _apply(page)["port_rename_map"] == {}
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("52 paired")

    def test_a_row_changed_by_hand_since_is_the_operators_own(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Accepted, then one of the four set by hand: that one is the
        operator's standing decision.  It is sent with other devices,
        and it is what the page remembers."""
        self._accept_four_dropped_uplinks(page)
        choose_override(page, "50", "")
        choose_override(page, "50", "__DROP__")
        saved = [record["ports"] for record in _saved_overrides(page).values()]
        assert saved == [{"50": None}]
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        body = _apply(page)
        assert body["port_rename_map"] == {"50": None}
        # The strip says what happened: three uplinks on the module, and
        # one paired port that the operator's own entry dropped.
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("51 paired")
        drops = page.locator(_tid("migrate-rename-plan-your-drops"))
        expect(drops).to_be_visible()
        expect(drops).to_have_text("1 paired port dropped by your own entries")
        expect(page.locator(_tid("migrate-rename-why-50"))).to_contain_text(
            "dropped by your own entry"
        )

    def test_a_new_translation_starts_without_them(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Translated again on the same page, the record of what was
        accepted is gone with the job it was about.  Left behind, it
        would take the next drop of the same port for one of its own:
        not remembered, and forgotten with the devices."""
        self._accept_four_dropped_uplinks(page)
        page.locator(_tid("migrate-rename-modal-close")).click()
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-row-49"))).not_to_have_class(
            re.compile(r"\bhas-drop\b")
        )
        # One override of the operator's own, so that the page has
        # something to remember and to put back when the modal opens:
        # the record of the last job's four must not come back with it.
        choose_override(page, "3", "__DROP__")
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-row-3"))).to_have_class(
            re.compile(r"\bhas-drop\b")
        )
        expect(page.locator(_tid("migrate-rename-row-49"))).not_to_have_class(
            re.compile(r"\bhas-drop\b")
        )
        assert _dropped(page, "3") and not _dropped(page, "49")
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        assert _apply(page)["port_rename_map"] == {"3": None}

    def test_reset_all_forgets_them(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        self._accept_four_dropped_uplinks(page)
        page.locator(_tid("migrate-rename-modal-reset")).click()
        # The job on the page was made with entries that are gone: the
        # strip is the job's, and it says the entries changed.
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        unsent = page.locator(_tid("migrate-rename-plan-unsent"))
        expect(unsent).to_be_visible()
        expect(unsent).to_contain_text("your entries changed since this mapping was made")
        assert _apply(page)["port_rename_map"] == {}
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "4 need your decision"
        )
        # The record went with the entries.  Left behind, it would be
        # put back beside the next thing the page remembers: one
        # override of the operator's own, the modal closed and opened,
        # and the four drops that were reset are back.
        choose_override(page, "3", "__DROP__")
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-row-3"))).to_have_class(
            re.compile(r"\bhas-drop\b")
        )
        assert _dropped(page, "3") and not _dropped(page, "8")
        # Port 49 is dropped by the mapping, not by an entry.
        expect(page.locator(_tid("migrate-rename-row-49"))).to_have_class(
            re.compile(r"\bhas-auto-drop\b")
        )
        assert _apply(page)["port_rename_map"] == {"3": None}

    def test_a_name_that_was_kept_is_recorded_as_kept(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A dropped name stays dropped and a KEPT one stays where it
        landed: a FortiGate hardware switch called ``DMZ``, typed as a
        plain port and given a port-shaped name a QFX5120 lacks, is
        recorded under that name -- not as a drop.  This input changes
        when the parser reads ``set type hard-switch``."""
        _translate(
            page, live_server_url, "fortigate_cli", "juniper_junos",
            _FORTIGATE_WITH_A_LOOPBACK_READ_AS_A_PORT.replace("loopback", "hard-switch"),
        )
        _declare(page, "100E", "QFX5120-48Y")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "1 needs your decision"
        )
        # The row that needs the decision is on screen, not folded away.
        expect(page.locator(_tid("migrate-rename-row-DMZ"))).to_be_visible()
        page.locator(_tid("migrate-rename-plan-accept")).click()
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "1 decision recorded — Apply to confirm"
        )
        body = _apply(page)
        assert body["port_rename_map"] == {"DMZ": "ge-0/0/1"}
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        # Accepted is not the same as fine: it is on a name the target
        # does not list, and the strip and the row go on saying so.
        off = page.locator(_tid("migrate-rename-plan-off-target"))
        expect(off).to_be_visible()
        expect(off).to_have_text("1 on a name the target does not list, by your own entries")
        expect(page.locator(_tid("migrate-rename-row-DMZ"))).to_have_class(
            re.compile(r"\bhas-offtarget\b")
        )
        assert alike(
            painted_background(page.locator(_tid("migrate-rename-source-DMZ"))),
            painted_token(page, PANE, "--badge-partial-bg"),
        )
        expect(page.locator(_tid("migrate-rename-offtarget-DMZ"))).to_have_attribute(
            "title", "ge-0/0/1 is not a port the declared target device lists"
        )
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text(
            "Applied. Rendered output refreshed."
        )


# ---------------------------------------------------------------------------
# The strip counts what happened
# ---------------------------------------------------------------------------


class TestTheStripCountsWhatHappened:
    """``pairings`` is the pairing as it was MADE, before the
    operator's own entries.  The strip read it as the outcome: "10
    paired" over an output with seven."""

    def test_a_paired_port_the_operator_dropped_is_not_counted_as_paired(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, SOURCE_2930F_48G)
        choose_override(page, "3", "__DROP__")
        choose_override(page, "4", "__DROP__")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("50 paired")
        expect(page.locator(_tid("migrate-rename-plan-your-drops"))).to_have_text(
            "2 paired ports dropped by your own entries"
        )
        # No entry any more: 52 again, and the chip is gone.
        page.locator(_tid("migrate-rename-modal-reset")).click()
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("52 paired")
        expect(page.locator(_tid("migrate-rename-plan-your-drops"))).to_have_count(0)

    def test_an_unplaced_port_the_operator_placed_has_a_place(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Twenty-four access ports have no place on the member they
        were paired with.  One is given a free port of the second
        member: it is not "with no place" any more, and its row shows
        where it is."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_24G, bay_a="JL083A")
        page.locator(_tid("migrate-device-target-add-member")).click()
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("56 ports")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-unplaced"))).to_have_text(
            "24 with no place on the target"
        )
        choose_override(page, "25", "2/1")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-unplaced"))).to_have_text(
            "23 with no place on the target"
        )
        placed = page.locator(_tid("migrate-rename-plan-your-places"))
        expect(placed).to_be_visible()
        expect(placed).to_have_text("1 given a place by your own entries")
        expect(page.locator(_tid("migrate-rename-auto-25"))).to_have_text("2/1")
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "23 need your decision"
        )
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text(
            "Applied. 23 port names still need your decision."
        )
        expect(aoss_2930f.output).to_contain_text("2/1")

    def test_what_a_pairing_costs_is_said_on_the_strip_and_the_row(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A PoE+ switch with SFP+ uplinks onto one with neither.  The
        job is clean, so the strip is green -- and says in amber what
        the ports lose.  A port the operator dropped has lost nothing."""
        expect(_source_note(page)).to_be_visible()
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="fam:2930F:2930F-48G-PoEP-4SFPP"
        )
        _pick_target(page, SOURCE_2930F_48G)
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        poe = page.locator(_tid("migrate-rename-plan-poe-lost"))
        expect(poe).to_be_visible()
        expect(poe).to_have_text("48 PoE ports on a port without PoE")
        slower = page.locator(_tid("migrate-rename-plan-slower"))
        expect(slower).to_be_visible()
        expect(slower).to_have_text("4 on a slower port")
        flag = page.locator(_tid("migrate-rename-flag-1-0"))
        expect(flag).to_be_visible()
        expect(flag).to_have_text("no PoE on the target port")
        expect(flag).to_have_attribute("data-level", "warn")
        assert ink(flag) == token_ink(page, "--feedback-warn-text")
        expect(page.locator(_tid("migrate-rename-flag-49-0"))).to_have_text("slower: 10gig → gig")
        choose_override(page, "1", "__DROP__")
        _apply(page)
        expect(poe).to_have_text("47 PoE ports on a port without PoE")
        expect(page.locator(_tid("migrate-rename-why-1"))).not_to_contain_text("no PoE")
        expect(page.locator(_tid("migrate-rename-why-1"))).to_contain_text(
            "dropped by your own entry"
        )

    def test_a_crossing_the_operator_undid_port_by_port_is_not_said(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Members listed 2, 1 against 1, 2 cross.  With every used
        port put back on its own member by the operator's own entries,
        no port is on the other switch: the server drops its line, and
        the chip and the rows must drop theirs.  (The browser works
        the crossing out for itself from the plan; it was one
        condition short of the server's rule.)"""
        _open(page, live_server_url, _SMALL_FABRIC)
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("104 ports")
        _pick_a_two_member_stack(page)
        first = page.locator(_tid("migrate-device-target-member-0-id"))
        second = page.locator(_tid("migrate-device-target-member-1-id"))
        for control, number in ((first, "3"), (second, "1"), (first, "2")):
            control.fill(number)
            control.dispatch_event("change")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^104 ports: 2/1 . 1/A4$")
        )
        plan = _apply_and_read(page)["port_mapping_plan"]
        assert any("ANOTHER number" in line for line in plan["warnings"])
        crossed = page.locator(_tid("migrate-rename-plan-crossed"))
        expect(crossed).to_have_text("crossed: member 1 → member 2; member 2 → member 1")
        expect(page.locator(_tid("migrate-rename-why-1/1"))).to_have_text(
            "access 1 · member 1 → member 2"
        )
        expect(page.locator(_tid("migrate-rename-auto-1/1"))).to_have_text("2/1")
        # One member put back: the other still crosses.
        choose_override(page, "1/1", "1/1")
        choose_override(page, "2/1", "2/1")
        after = _apply_and_read(page)
        assert not any("ANOTHER number" in line for line in after["port_mapping_plan"]["warnings"])
        expect(crossed).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("0 paired")
        expect(page.locator(_tid("migrate-rename-plan-your-moves"))).to_have_text(
            "2 paired ports sent elsewhere by your own entries"
        )
        why = page.locator(_tid("migrate-rename-why-1/1"))
        expect(why).not_to_contain_text("→")
        expect(why).to_contain_text("access 1 · member 1")
        expect(why).to_contain_text("sent to 1/1 by your own entry")
        flag = page.locator(_tid("migrate-rename-flag-1/1-0"))
        expect(flag).to_have_attribute("data-level", "info")


#: A two-member VSF fabric that uses one port of each member: small
#: enough to decide every port by hand.
_SMALL_FABRIC = """; hpStack_WC Configuration Editor; Created on release #WC.16.07.0002
hostname "small"
vsf
   enable domain 1
   member 1
      type "JL260A"
      exit
   member 2
      type "JL260A"
      exit
   exit
interface 1/1
   name "desk-a"
   exit
interface 2/1
   name "desk-b"
   exit
vlan 10
   name "users"
   untagged 1/1,2/1
   exit
"""


#: An OPNsense box with two ports.  AOS-S numbers its ports from 1,
#: and both ``igb0`` and ``igb1`` are written ``1`` there.
_OPNSENSE_TWO_PORTS = """<?xml version="1.0"?>
<opnsense>
  <system><hostname>fw</hostname></system>
  <interfaces>
    <wan><if>igb0</if><ipaddr>198.51.100.2</ipaddr><subnet>30</subnet></wan>
    <lan><if>igb1</if><ipaddr>192.168.1.1</ipaddr><subnet>24</subnet></lan>
  </interfaces>
</opnsense>
"""


def _apply_and_read(page: Page) -> dict:
    """Click Apply; return the job the server answered with."""
    with page.expect_response("**/api/v1/migration/plan") as answer:
        page.locator(_tid("migrate-rename-apply-btn")).click()
    job = answer.value.json()
    expect(page.locator(_tid("migrate-rename-status"))).to_contain_text("Applied")
    return job


# ---------------------------------------------------------------------------
# What is painted
# ---------------------------------------------------------------------------


#: The least contrast text in the modal is held to, in either theme:
#: WCAG AA, 4.5, on the plain surface and on a tint alike.  Text in a
#: feedback colour is drawn in a ``--feedback-*-text`` token, the
#: colour mixed toward the ink, and on any tint over the modal's
#: surface it measures 5.1 or more (tests/unit/test_text_on_a_tint.py
#: works it out for every theme, and every ground).  Drawn in the raw colour, the amber strip
#: and notes of the light theme read 3.44, and a warning chip once
#: 2.7.  ``alike`` lets a painted ground be two off in each channel,
#: which moves a ratio by less than .1.
ON_THE_SURFACE = 4.5
ON_A_TINT = 4.5

THEMES = ["light", "dark"]


def _in_theme(page: Page, mode: str) -> None:
    page.evaluate("(mode) => NcTheme.set(null, mode)", mode)


def _contrast_of(written: Locator) -> float:
    """The contrast of *written*'s text with what is painted behind it."""
    return contrast(ink(written), painted_background(written))


def _without_the_toast(page: Page) -> None:
    """Put the toast away.  It is drawn over the modal's footer, and
    what is read next is the footer's own paint."""
    page.evaluate("document.getElementById('_toast').style.display = 'none'")


class TestWhatIsPainted:
    """A state is an attribute; what the operator sees is paint.  With
    the strip's class fixed at ``plan-ok`` and its ``data-state``
    right, every test passed and the strip was green while it blocked
    the job.  Each state is read here as the colour that was drawn --
    in both themes: a colour written out as the light theme's value
    is right in one of them, and can be unreadable in the other."""

    @pytest.mark.parametrize("mode", THEMES)
    def test_the_strip_is_the_colour_of_its_state(
        self, aoss_2930f: MigratePage, page: Page, mode: str,
    ) -> None:
        _in_theme(page, mode)
        expect(_source_note(page)).to_be_visible()
        # No pair yet: a hint, in the information colours.
        _pick_target(page, TARGET_2930M_48G)
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        info = painted_token(page, TOP, "--alert-info-bg")
        green = painted_token(page, TOP, "--badge-completed-bg")
        amber = painted_token(page, TOP, "--badge-partial-bg")
        red = painted_token(page, TOP, "--badge-failed-bg")
        assert len({info, green, amber, red}) == 4
        # The ink is read where the words are -- the hint, and then the
        # heading -- not on the strip that holds them: a rule on the
        # one is not seen on the other.
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        heading = page.locator(_tid("migrate-rename-plan-title"))
        assert alike(painted_background(_plan(page)), info)
        assert ink(hint) == token_ink(page, "--feedback-info-text")
        assert contrast(ink(hint), info) >= ON_A_TINT, mode
        # Four ports need a decision: amber.
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        assert alike(painted_background(_plan(page)), amber)
        assert ink(heading) == token_ink(page, "--feedback-warn-text")
        assert contrast(ink(heading), amber) >= ON_A_TINT, mode
        # Every port has a place: green.
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        assert alike(painted_background(_plan(page)), green)
        assert ink(heading) == token_ink(page, "--feedback-ok-text")
        assert contrast(ink(heading), green) >= ON_A_TINT, mode

    @pytest.mark.parametrize("mode", THEMES)
    def test_a_strip_that_blocks_is_red_and_so_is_its_chip_and_its_row(
        self, page: Page, live_server_url: str, mode: str,
    ) -> None:
        _translate(
            page, live_server_url, "mikrotik_routeros", "mikrotik_routeros",
            _ROUTEROS_NAMED.replace("core-a", "bond1"),
        )
        _in_theme(page, mode)
        _declare(page, "CRS310-8G+2S+", "CCR2004-1G-12S+2XS")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "block")
        strip = painted_background(_plan(page))
        assert alike(strip, painted_token(page, TOP, "--badge-failed-bg"))
        heading = page.locator(_tid("migrate-rename-plan-title"))
        assert ink(heading) == token_ink(page, "--feedback-danger-text")
        assert contrast(ink(heading), strip) >= ON_A_TINT, mode
        # Under a red strip the footer does not say "Applied." and stop,
        # and the toast is not the green one.
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text(
            "Applied. The mapping reports something that has to be put right \u2014 see above."
        )
        expect(page.locator(_tid("toast"))).to_have_class(re.compile(r"\btoast-info\b"))
        chip = page.locator(_tid("migrate-rename-plan-unbound"))
        expect(chip).to_be_visible()
        red = token_ink(page, "--badge-failed-fg")
        assert ink(chip) == token_ink(page, "--feedback-danger-text")
        ground = painted_background(chip)
        assert alike(ground, painted_token(page, TOP, "--surface"))
        assert contrast(ink(chip), ground) >= ON_THE_SURFACE, mode
        # The row: the flag that holds the job is red, the remark about
        # the port is not, and the row carries a mark of its own -- a
        # red bar on its leading edge, which a row that holds nothing
        # does not have.  The bar is read from the cell's own pixels.
        row = page.locator(_tid("migrate-rename-row-bond1"))
        expect(row).to_have_class(re.compile(r"\bhas-block\b"))
        assert painted_bar(page.locator(_tid("migrate-rename-source-bond1"))) == red
        assert painted_bar(page.locator(_tid("migrate-rename-source-ether1"))) is None
        flags = page.locator('[data-testid^="migrate-rename-flag-bond1-"]')
        blocking = flags.filter(has_text="no line of the output finds this port")
        expect(blocking).to_be_visible()
        expect(blocking).to_have_attribute("data-level", "block")
        assert ink(blocking) == token_ink(page, "--feedback-danger-text")
        assert _contrast_of(blocking) >= ON_THE_SURFACE, mode
        remark = flags.filter(has_text="in the device model")
        expect(remark).to_be_visible()
        expect(remark).to_have_attribute("data-level", "info")
        assert ink(remark) == token_ink(page, "--text-muted")
        assert _contrast_of(remark) >= ON_THE_SURFACE, mode
        mark = page.locator(_tid("migrate-rename-block-bond1"))
        expect(mark).to_be_visible()
        expect(mark).to_have_attribute("title", re.compile(r"^no line of the output finds this port"))
        # The report under a strip that needs the operator is open.
        expect(page.locator(_tid("migrate-rename-plan-report")).locator("li").first).to_be_visible()

    @pytest.mark.parametrize("mode", THEMES)
    def test_a_note_is_the_colour_of_what_it_says(
        self, aoss_2930f: MigratePage, page: Page, mode: str,
    ) -> None:
        _in_theme(page, mode)
        expect(_source_note(page)).to_be_visible()
        # A bay that was not stated: amber.
        _pick_target(page, TARGET_2930M_48G)
        note = _target_note(page)
        unstated = page.locator(_tid("migrate-device-target-note-unstated"))
        expect(unstated).to_be_visible()
        amber = painted_background(note)
        assert alike(amber, painted_token(page, TOP, "--badge-partial-bg"))
        # The ground is the note's; the ink is that of the part of it
        # that holds the words.
        assert ink(unstated) == token_ink(page, "--feedback-warn-text")
        assert contrast(ink(unstated), amber) >= ON_A_TINT, mode
        # Stated: no colour of its own.
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-unstated"))).to_have_count(0)
        graded = page.locator(_tid("migrate-device-target-note-evidence"))
        expect(graded).to_have_text(
            "Port names from published vendor sources (no capture of this deployment here)"
        )
        plain = painted_background(note)
        assert not alike(plain, painted_token(page, TOP, "--badge-partial-bg"))
        assert ink(graded) == token_ink(page, "--text-muted")
        assert contrast(ink(graded), plain) >= ON_THE_SURFACE, mode
        # Refused by the server: red.  The number is typed and the
        # field left with Tab, as at a keyboard: leaving it is the
        # field's one change, and takes the focus off it.
        member = page.locator(_tid("migrate-device-target-member-0-id"))
        assert painted_ring(member) is None
        member.fill("11")
        member.press("Tab")
        expect(member).not_to_be_focused()
        error = page.locator(_tid("migrate-device-target-note-error"))
        expect(error).to_be_visible()
        refused = painted_background(note)
        assert alike(refused, painted_token(page, TOP, "--badge-failed-bg"))
        assert ink(error) == token_ink(page, "--feedback-danger-text")
        assert contrast(ink(error), refused) >= ON_A_TINT, mode
        # The field itself is marked.  The browser knows 11 is out of
        # range; what the operator sees of that is a ring the page
        # draws round the field, in the error's ink.  It is read from
        # the pixels beside the field -- with the focus elsewhere,
        # since the focus has an outline of its own out there.
        assert member.evaluate("el => el.matches(':invalid')")
        assert painted_ring(member) == token_ink(page, "--badge-failed-fg")
        # And the source, which a real capture proves, says so.
        expect(page.locator(_tid("migrate-device-source-note-evidence"))).to_have_text(
            "Port names checked against a real capture of this deployment"
        )

    @pytest.mark.parametrize("mode", THEMES)
    def test_a_warning_chip_is_legible_in_any_strip(
        self, aoss_2930f: MigratePage, page: Page, mode: str,
    ) -> None:
        """A chip sits in a strip of any colour.  Laid on the strip as
        a tint of its own it was darker than either and read 2.7:1;
        on the opaque surface it reads the same wherever it is."""
        _in_theme(page, mode)
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        for name in ("migrate-rename-plan-unplaced", "migrate-rename-plan-pending"):
            chip = page.locator(_tid(name))
            expect(chip).to_be_visible()
            ground = painted_background(chip)
            assert alike(ground, painted_token(page, TOP, "--surface")), name
            assert not alike(ground, painted_background(_plan(page))), name
            assert ink(chip) == token_ink(page, "--feedback-warn-text"), name
            assert contrast(ink(chip), ground) >= ON_THE_SURFACE, (name, mode)
        paired = page.locator(_tid("migrate-rename-plan-paired"))
        expect(paired).to_be_visible()
        expect(paired).to_have_text("48 paired")

    @pytest.mark.parametrize("mode", THEMES)
    def test_an_information_chip_is_legible(
        self, aoss_2930f: MigratePage, page: Page, mode: str,
    ) -> None:
        """A remark that is no warning -- here, that the entries
        changed since the mapping was made -- is in the page's own
        ink, on the same opaque surface, under a strip of any colour."""
        _in_theme(page, mode)
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        choose_override(page, "3", "__DROP__")
        chip = page.locator(_tid("migrate-rename-plan-unsent"))
        expect(chip).to_be_visible()
        ground = painted_background(chip)
        assert alike(ground, painted_token(page, TOP, "--surface"))
        assert not alike(ground, painted_background(_plan(page)))
        assert ink(chip) == token_ink(page, "--text-primary")
        assert contrast(ink(chip), ground) >= ON_THE_SURFACE, mode

    def test_a_section_with_a_row_that_needs_a_decision_does_not_stay_closed(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A section stays as the operator left it -- except that one
        they closed comes back at the next redraw while a row in it
        still needs them.  A decision nobody can see is not made."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        section = page.locator(_tid("migrate-rename-section-physical"))
        expect(page.locator(_tid("migrate-rename-section-decisions-physical"))).to_have_text(
            "4 need a decision"
        )
        page.locator(_tid("migrate-rename-section-summary-physical")).click()
        expect(section).not_to_have_attribute("open", "")
        # Reset all redraws the table.
        page.locator(_tid("migrate-rename-modal-reset")).click()
        expect(section).to_have_attribute("open", "")
        expect(page.locator(_tid("migrate-rename-row-49"))).to_be_visible()
        # Decided, nothing in it needs the operator: it is closed
        # again, as they left it.
        page.locator(_tid("migrate-rename-plan-accept")).click()
        expect(section).not_to_have_attribute("open", "")
        # Going to another pane and back redraws the table.
        page.locator(_tid("migrate-rename-rail-vlans")).click()
        page.locator(_tid("migrate-rename-rail-ports")).click()
        expect(section).not_to_have_attribute("open", "")

    @pytest.mark.parametrize("mode", THEMES)
    def test_a_row_that_needs_a_decision_is_marked_on_its_edge(
        self, aoss_2930f: MigratePage, page: Page, mode: str,
    ) -> None:
        _in_theme(page, mode)
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        # The answer is drawn a frame or two after it arrives: read the
        # row once it is the one drawn from the plan.
        expect(page.locator(_tid("migrate-rename-row-49"))).to_have_attribute(
            "data-plan-state", re.compile(r".+")
        )
        # The bar is the leading pixels of the row's first cell: a
        # rule that asks for one no pixels wide draws none.
        needs = page.locator(_tid("migrate-rename-source-49"))
        plain = page.locator(_tid("migrate-rename-source-1"))
        assert painted_bar(needs) == token_ink(page, "--badge-partial-fg")
        assert painted_bar(plain) is None
        mark = page.locator(_tid("migrate-rename-decision-49"))
        expect(mark).to_be_visible()
        assert ink(mark) == token_ink(page, "--feedback-warn-text")
        assert _contrast_of(mark) >= ON_THE_SURFACE, mode
        # The table reads in the order of the device, under its headers.
        rows = page.locator('[data-testid^="migrate-rename-row-"][data-plan-state]')
        expect(rows.first).to_have_attribute("data-testid", "migrate-rename-row-1")
        counts = page.locator(_tid("migrate-rename-section-physical")).evaluate(
            """(section) => ({
                heads: section.querySelectorAll('thead th').length,
                cells: section.querySelector('tbody tr').children.length,
                third: section.querySelectorAll('thead th')[3].textContent,
            })"""
        )
        assert counts == {"heads": 5, "cells": 5, "third": "Position"}


# ---------------------------------------------------------------------------
# Apply is never held without a reason, and never by what a pairing would mend
# ---------------------------------------------------------------------------

#: Two ports the name-shape translation puts on one AOS-S name.
_CISCO_TWO_ON_ONE_NAME = """hostname cat
!
interface GigabitEthernet1/0/1
 description desk
 switchport mode access
!
interface AppGigabitEthernet1/0/1
 description app
!
interface TenGigabitEthernet1/1/1
 description uplink
!
end
"""

#: An access port and a LAG: two sections of the table, no collision.
_CISCO_WITH_A_LAG = """hostname cat
!
interface GigabitEthernet1/0/1
 description desk
 switchport mode access
!
interface GigabitEthernet1/0/2
 channel-group 1 mode active
!
interface Port-channel1
 switchport mode trunk
!
end
"""

#: A port with one tagged unit: the translator puts the unit on the port.
_JUNOS_WITH_A_UNIT = """set system host-name j1
set interfaces ge-0/0/1 vlan-tagging
set interfaces ge-0/0/1 unit 54 vlan-id 54
set interfaces ge-0/0/1 unit 54 family inet address 10.0.54.1/24
set interfaces ge-0/0/2 unit 0 family inet address 10.0.2.1/24
set vlans v54 vlan-id 54
"""


class TestApplyIsHeldOnlyForAReasonItStates:
    def test_two_of_the_servers_own_renames_on_one_name_do_not_hold_a_pairing(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Name-shape translation puts two Catalyst ports on ``1/1``,
        and Apply is held for it -- saying why.  Declaring the two
        devices is the remedy the documents give; the pairing is only
        made by Apply, which was held by the collision the pairing
        removes.  With both devices declared it is not held."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_TWO_ON_ONE_NAME)
        page.locator(_tid("migrate-rename-open-btn")).click()
        button = page.locator(_tid("migrate-rename-apply-btn"))
        why = page.locator(_tid("migrate-rename-apply-why"))
        expect(page.locator(_tid("migrate-rename-summary"))).to_contain_text("2 collisions")
        expect(button).to_be_disabled()
        expect(why).to_be_visible()
        # The warning quotes the name both ended on.  It is a name of
        # the target, not a third source port: it has no row, and the
        # section's count is the summary's.
        expect(page.locator(_tid("migrate-rename-row-1/1"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-section-summary-physical"))).to_contain_text(
            "2 collisions"
        )
        rows = page.locator('[data-testid^="migrate-rename-row-"]').count()
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text(str(rows))
        expect(why).to_have_text(
            "Apply is held: two rows end on one target name (1/1) — "
            "give one another target, or drop it."
        )
        assert ink(why) == token_ink(page, "--feedback-danger-text")
        # Declare both devices: the next Apply asks for a pairing.
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="profile:C9300-48P"
        )
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            "Both devices are declared — Apply to pair their ports by position."
        )
        expect(button).to_be_enabled()
        expect(why).to_be_hidden()
        job = _apply_and_read(page)
        plan = job["port_mapping_plan"]
        assert plan["applied"] and plan["fused"] == {}
        assert not any("multiple source ports" in line for line in job["warnings"])
        expect(_plan(page)).not_to_have_attribute("data-state", "block")
        expect(page.locator(_tid("migrate-rename-auto-GigabitEthernet1/0/1"))).to_have_text("1/1")

    def test_a_collision_the_operator_made_holds_it_even_then(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Only the server's own renames are the pairing's to mend.  An
        entry of the operator's that takes a name another row has holds
        Apply whatever is declared, and the strip says which."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_TWO_ON_ONE_NAME)
        page.locator(_tid("migrate-rename-open-btn")).click()
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="profile:C9300-48P"
        )
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        button = page.locator(_tid("migrate-rename-apply-btn"))
        expect(button).to_be_enabled()
        choose_override(page, "GigabitEthernet1/0/1", "1/7")
        expect(button).to_be_enabled()
        choose_override(page, "AppGigabitEthernet1/0/1", "1/7")
        expect(button).to_be_disabled()
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_have_text(
            "Apply is held: two of your own entries end on one target name (1/7)."
        )
        expect(_plan(page)).to_have_attribute("data-state", "held")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            "Both devices are declared, but two of your own entries end on one "
            "target name (1/7). Change one of them, then Apply."
        )
        assert alike(painted_background(_plan(page)), painted_token(page, TOP, "--badge-partial-bg"))
        choose_override(page, "AppGigabitEthernet1/0/1", "")
        expect(button).to_be_enabled()
        expect(_plan(page)).to_have_attribute("data-state", "ready")

    def test_apply_comes_back_held_if_something_holds_it_by_then(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Apply used to enable its button when it came back, whatever
        the summary had decided meanwhile: a collision made while it
        was out was then one click from being applied."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_WITH_A_LAG)
        page.locator(_tid("migrate-rename-open-btn")).click()
        held: list = []
        page.route("**/api/v1/migration/plan", lambda route: held.append(route))
        button = page.locator(_tid("migrate-rename-apply-btn"))
        page.locator(_tid("migrate-rename-override-GigabitEthernet1/0/1")).fill("1/9")
        with page.expect_request("**/api/v1/migration/plan"):
            button.click()
        # While it is out: an entry that takes the name the first has.
        page.locator(_tid("migrate-rename-override-GigabitEthernet1/0/2")).fill("1/9")
        expect(page.locator(_tid("migrate-rename-summary"))).to_contain_text("2 collisions")
        with page.expect_response("**/api/v1/migration/plan"):
            held[0].continue_()
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text("Applied")
        _settle(page)
        expect(button).to_have_text("Apply & regenerate")
        expect(button).to_be_disabled()
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_contain_text(
            "two rows end on one target name (1/9)"
        )
        page.unroute("**/api/v1/migration/plan")

    def test_a_job_nobody_touched_opens_with_apply_available(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Junos to Junos, nothing declared.  The translator puts a
        tagged unit on its port.  The port keeps its own name, and that
        was counted as a collision with the translator's rename: Apply
        was disabled on opening, for a VLAN rename or anything else."""
        _translate(page, live_server_url, "juniper_junos", "juniper_junos", _JUNOS_WITH_A_UNIT)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-row-ge-0/0/2"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-summary"))).not_to_contain_text("collision")
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_be_hidden()

    @pytest.mark.parametrize("mode", THEMES)
    def test_an_entry_that_takes_the_name_of_an_unchanged_port_holds_it(
        self, page: Page, live_server_url: str, mode: str,
    ) -> None:
        """What the count is for: a port the config uses under an
        unchanged name holds that name against an entry of the
        operator's."""
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        _in_theme(page, mode)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        field = page.locator(_tid("migrate-rename-override-1"))
        field.fill("2")
        expect(page.locator(_tid("migrate-rename-summary"))).to_contain_text("2 collisions")
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_disabled()
        why = page.locator(_tid("migrate-rename-apply-why"))
        expect(why).to_contain_text("two rows end on one target name (2)")
        # Why it is held is in the footer, in the error's ink, and can
        # be read there in either theme.
        assert ink(why) == token_ink(page, "--feedback-danger-text")
        assert _contrast_of(why) >= ON_THE_SURFACE, mode
        field.fill("")
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()

    def test_a_section_stays_as_the_operator_left_it(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Every redraw of the table put its sections back as it
        would open them itself: one the operator had opened closed
        under them, and one they had closed came back."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_WITH_A_LAG)
        page.locator(_tid("migrate-rename-open-btn")).click()
        ports = page.locator(_tid("migrate-rename-section-physical"))
        lags = page.locator(_tid("migrate-rename-section-lag"))
        expect(ports).to_have_attribute("open", "")
        expect(lags).not_to_have_attribute("open", "")
        page.locator(_tid("migrate-rename-section-summary-lag")).click()
        expect(lags).to_have_attribute("open", "")
        page.locator(_tid("migrate-rename-section-summary-physical")).click()
        expect(ports).not_to_have_attribute("open", "")
        # An edit in the section that is open redraws the table.
        field = page.locator(_tid("migrate-rename-override-Port-channel1"))
        field.fill("Trk9")
        field.press("Enter")
        expect(page.locator(_tid("migrate-rename-row-Port-channel1"))).to_have_class(
            re.compile(r"\bhas-override\b")
        )
        expect(lags).to_have_attribute("open", "")
        expect(ports).not_to_have_attribute("open", "")
        # Enter redrew the table; the field that was being typed in
        # has the focus still, and what was typed.
        expect(field).to_be_focused()
        expect(field).to_have_value("Trk9")

    def test_a_free_text_target_is_typed_key_by_key(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The table was rebuilt on every key, the field with it: typed
        ``17``, the field held ``1`` and the focus was gone.  Every test
        used ``fill``, which sets a value in one step."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_TWO_ON_ONE_NAME)
        page.locator(_tid("migrate-rename-open-btn")).click()
        field = page.locator(_tid("migrate-rename-override-GigabitEthernet1/0/1"))
        field.click()
        typed_into = field.element_handle()
        field.press_sequentially("1/17")
        expect(field).to_have_value("1/17")
        expect(field).to_be_focused()
        # It is the field that was clicked, not a copy made for each
        # key: the table is not rebuilt while a name is being typed.
        assert typed_into.evaluate("el => el.isConnected")
        # Leaving the field for another row's field keeps what was
        # typed and lets the next one be typed into.
        other = page.locator(_tid("migrate-rename-override-AppGigabitEthernet1/0/1"))
        other.click()
        other.press_sequentially("1/9")
        expect(other).to_have_value("1/9")
        expect(other).to_be_focused()
        expect(field).to_have_value("1/17")
        expect(page.locator(_tid("migrate-rename-row-GigabitEthernet1/0/1"))).to_have_class(
            re.compile(r"\bhas-override\b")
        )
        # A click on another row's link straight out of a field is not
        # lost to the redraw that leaving the field causes.  (The
        # uplink was dropped by the server; the link keeps it.)  A
        # click is a press and a release on ONE element, and a hand
        # takes a moment between the two: the press is held here while
        # the page runs everything it has queued.  The link is measured
        # once the page has run what it had queued before: a rebuild
        # that lands between finding the link and measuring it leaves
        # no box to read.  (One rebuild follows the field left: see
        # TestAFieldLeftIsOneRebuild.)
        link = page.locator(_tid("migrate-rename-drop-TenGigabitEthernet1/1/1"))
        _settle(page)
        expect(link).to_be_visible()
        box = link.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        _settle(page)
        page.mouse.up()
        expect(page.locator(_tid("migrate-rename-row-TenGigabitEthernet1/1/1"))).to_have_class(
            re.compile(r"\bhas-override\b")
        )
        expect(other).to_have_value("1/9")
        body = _apply(page)
        assert body["port_rename_map"] == {
            "GigabitEthernet1/0/1": "1/17",
            "AppGigabitEthernet1/0/1": "1/9",
            "TenGigabitEthernet1/1/1": "TenGigabitEthernet1/1/1",
        }


# ---------------------------------------------------------------------------
# A job replaced under the modal, a text that changed, a codec that changed
# ---------------------------------------------------------------------------


def _translate_behind_the_modal(page: Page, source: str, target: str, raw: str) -> None:
    """Submit the form while the modal is open.  The modal does not
    block the page; it does cover the form, so the form is filled and
    submitted without a click."""
    mp = MigratePage(page)
    mp.pick_source(source)
    mp.pick_target(target)
    mp.fill_raw(raw)
    with page.expect_response("**/api/v1/migration/plan"):
        page.locator(_tid("migrate-form")).evaluate("form => form.requestSubmit()")


def _two_member_stack(second: str, hostname: str = "s") -> str:
    """A two-member 2930M stack whose second member is *second*; long
    enough before the ``stacking`` stanza that two of them agree in
    their first 256 characters and their length."""
    return (
        "; hpStack_WC Configuration Editor; Created on release #WC.16.07.0003\n"
        f'hostname "{hostname}"\n'
        + "".join(f'snmp-server contact "line {n:02d} of filler before the stanza"\n' for n in range(8))
        + f'stacking\n   member 1 type "JL322A"\n   member 2 type "{second}"\n   exit\n'
        + "vlan 1\n   untagged 1/1-1/4,2/1-2/4\n   exit\n"
    )


class TestTheModalDescribesTheJobOnThePage:
    def test_a_translation_submitted_behind_the_open_modal_redraws_it(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The modal stays open over the page.  Translate another
        config behind it and it showed the first one's device, its
        "Read from the config" lines, its strip and its table -- for a
        job that was no longer on the page."""
        mp = _open(page, live_server_url, CAPTURE_2930M)
        source = page.locator(_tid("migrate-device-source-model-select"))
        expect(source).to_have_value("fam:2930M:2930M-40G-8SR-PoEP")
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(_plan(page)).to_contain_text("Ports paired by position")
        with page.expect_request("**/api/v1/migration/detect-deployment") as asked:
            _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        assert json.loads(asked.value.post_data)["raw_text"] == CAPTURE_2930F
        # The new config's own device, read from the new text.
        expect(source).to_have_value(SOURCE_2930F_48G)
        expect(page.locator(_tid("migrate-device-source-note-device"))).to_contain_text("JL260A")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("52 ports")
        lines = page.locator(_tid("migrate-device-source-note-read-from"))
        expect(lines).to_contain_text("JL260A")
        expect(lines).not_to_contain_text("JL323A")
        # No plan was made for this job, and the strip does not say one was.
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        expect(_plan(page)).not_to_have_attribute("data-stale", "true")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_count(0)
        expect(page.locator('[data-testid^="migrate-rename-row-"][data-plan-state]')).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-auto-49"))).to_have_text("(unchanged)")
        # The target is the same codec's: it is kept, and Apply pairs
        # the NEW source with it.
        body = _apply(page)
        assert body["raw_text"] == CAPTURE_2930F
        assert body["source_deployment"]["members"][0]["model"] == "2930F-48G-4SFP"
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("52 paired")
        expect(mp.output).to_contain_text("1/A1")

    def test_a_text_edited_in_place_is_another_text(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A part number corrected in the pasted config: the same
        length, the same first lines.  The page took it for the text it
        already knew and went on showing the old device, with a "Read
        from the config" line the config no longer held."""
        first, second = _two_member_stack("JL322A"), _two_member_stack("JL320A")
        assert len(first) == len(second) and first[:256] == second[:256] and first != second
        asked: list[str] = []
        page.on(
            "request",
            lambda request: asked.append(request.post_data or "")
            if request.url.endswith("/detect-deployment") else None,
        )
        _open(page, live_server_url, first)
        member = page.locator(_tid("migrate-device-source-member-1-model"))
        expect(member).to_have_value("2930M-48G-PoEP")
        page.locator(_tid("migrate-rename-modal-close")).click()
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", second)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(member).to_have_value("2930M-24G-PoEP")
        lines = page.locator(_tid("migrate-device-source-note-read-from"))
        expect(lines).to_contain_text("JL320A")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("72 ports")
        assert len(asked) == 2 and "JL320A" in asked[1]
        # Opening it again for the same text asks nothing.
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(member).to_have_value("2930M-24G-PoEP")
        assert len(asked) == 2

    def test_a_target_device_is_not_carried_to_another_target_codec(
        self, page: Page, live_server_url: str,
    ) -> None:
        """An Aruba profile chosen for a Cisco-to-Aruba job came back
        on the next job, to Junos: Aruba port numbers as the only
        choices, and the right Junos names flagged as not on it."""
        cisco = _CISCO_SRC
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", cisco)
        page.locator(_tid("migrate-rename-open-btn")).click()
        vendor = page.locator(_tid("migrate-rename-target-vendor-select"))
        model = page.locator(_tid("migrate-rename-target-model-select"))
        expect(vendor).to_have_value("aruba_aoss")
        model.select_option(value="2930F-48G")
        assert _apply(page)["target_profile"] == "aruba_aoss/2930F-48G"
        # The same job again: the pick is put back, as before.
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(model).to_have_value("2930F-48G")
        page.locator(_tid("migrate-rename-modal-close")).click()
        # Another target codec.
        _translate_behind_the_modal(page, "cisco_iosxe_cli", "juniper_junos", cisco)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(vendor).to_have_value("juniper_junos")
        expect(model).to_have_value("")
        expect(page.locator(_tid("migrate-rename-profile-notice"))).to_be_hidden()
        expect(page.locator('[data-testid^="migrate-rename-offprofile-"]')).to_have_count(0)
        body = _apply(page)
        assert body["target"] == "juniper_junos"
        assert not [key for key in body if "profile" in key or "deployment" in key]

    def test_a_target_of_another_vendor_is_said_first(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The operator can still choose another vendor's device by
        hand.  Then the strip says THAT -- not "choose the source
        device as well", which would not help."""
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        page.locator(_tid("migrate-device-source-model-select")).select_option(value="")
        page.locator(_tid("migrate-rename-target-vendor-select")).select_option(value="cisco_iosxe")
        page.locator(_tid("migrate-rename-target-model-select")).select_option(value="C9300-48P")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            "The target device is not of the target codec\u2019s vendor, so ports are not "
            "paired by position."
        )
        expect(_plan(page)).to_have_attribute("data-state", "incomplete")

    def test_the_capacity_banner_counts_the_ports_the_config_uses(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Same vendor, nothing renamed: the banner counted renames,
        drops and warnings, and said "access: 0 / 24" in green over a
        table of 52 ports."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, "fam:2930F:2930F-24G-4SFP")
        banner = page.locator(_tid("migrate-rename-fitcheck"))
        expect(banner).to_be_visible()
        expect(page.locator(_tid("migrate-fitcheck-kind-physical"))).to_have_text(
            "access: 48 / 24 (+24 over capacity)"
        )
        expect(page.locator(_tid("migrate-fitcheck-kind-uplink"))).to_have_text("uplink: 4 / 4")
        expect(banner).to_have_class(re.compile(r"\bfit-warn\b"))
        assert alike(painted_background(banner), painted_token(page, TOP, "--badge-partial-bg"))
        # And the rail counts the rows that are drawn.
        rows = page.locator('[data-testid^="migrate-rename-row-"]').count()
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text(str(rows))


# ---------------------------------------------------------------------------
# What Apply sends, for every field it owns
# ---------------------------------------------------------------------------

_CISCO_WITH_EVERYTHING = """hostname cat
!
username netops privilege 15 secret 0 fakeSecretForTests
!
vlan 10
 name users
!
interface GigabitEthernet1/0/1
 description desk
 switchport mode access
 switchport access vlan 10
!
snmp-server community fakeCommunity RO
snmp-server group opsgroup v3 priv
snmp-server user opsuser opsgroup v3 auth sha fakeAuthPass priv aes 128 fakePrivPass
!
end
"""


class TestWhatApplySendsForEveryFieldItOwns:
    """The request is a copy of the last one with the fields Apply owns
    taken out and put back.  Four of the ten had a test that failed
    when the taking-out was removed."""

    def test_a_source_profile_and_both_modules_are_sent_and_taken_out(
        self, page: Page, live_server_url: str,
    ) -> None:
        _translate(page, live_server_url, "cisco_iosxe_cli", "cisco_iosxe_cli", _CISCO_WITH_EVERYTHING)
        page.locator(_tid("migrate-rename-open-btn")).click()
        source = page.locator(_tid("migrate-device-source-model-select"))
        source.select_option(value="profile:C9300-24UX")
        source_module = page.locator(_tid("migrate-device-source-module-select"))
        expect(source_module).to_be_visible()
        ports = page.locator(_tid("migrate-device-source-note-ports"))
        expect(ports).to_contain_text("33 ports")
        source_module.select_option(value="NM-2Q")
        # The note is of the device WITH that module: eight 10G
        # uplinks are two 40G.
        expect(ports).to_have_text("27 ports: TenGigabitEthernet1/0/1 … FortyGigabitEthernet1/1/2")
        model = page.locator(_tid("migrate-rename-target-model-select"))
        model.select_option(value="C9300-24UX")
        target_module = page.locator(_tid("migrate-rename-target-module-select"))
        expect(target_module).to_be_visible()
        target_module.select_option(value="NM-2Q")
        body = _apply(page)
        assert body["source_profile"] == "cisco_iosxe/C9300-24UX"
        assert body["source_module"] == "NM-2Q"
        assert body["target_profile"] == "cisco_iosxe/C9300-24UX"
        assert body["target_module"] == "NM-2Q"
        # A module is part of what the devices ARE: changing one makes
        # the mapping on screen a mapping of other devices.
        expect(_plan(page)).not_to_have_attribute("data-stale", "true")
        target_module.select_option(value="NM-8X")
        expect(_plan(page)).to_have_attribute("data-stale", "true")
        assert _apply(page)["target_module"] == "NM-8X"
        # A target profile with no modules: the module is not sent on.
        model.select_option(value="C9500-24Y4C")
        expect(target_module).to_be_hidden()
        body = _apply(page)
        assert body["target_profile"] == "cisco_iosxe/C9500-24Y4C"
        assert "target_module" not in body
        # The source cleared: neither it nor its module rides along.
        source.select_option(value="")
        expect(source_module).to_be_hidden()
        body = _apply(page)
        assert "source_profile" not in body and "source_module" not in body
        assert body["target_profile"] == "cisco_iosxe/C9500-24Y4C"

    def test_a_family_target_left_for_no_model_is_not_sent(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        assert "target_deployment" in _apply(page)
        page.locator(_tid("migrate-rename-target-model-select")).select_option(value="")
        expect(_target_note(page)).to_be_hidden()
        expect(page.locator(_tid("migrate-device-target-mode-select"))).to_be_hidden()
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_contain_text(
            "Choose the target device to pair ports by position."
        )
        body = _apply(page)
        assert "target_deployment" not in body and "source_deployment" not in body
        # The vendor select reaches the device code too.
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        page.locator(_tid("migrate-rename-target-vendor-select")).select_option(value="")
        expect(_target_note(page)).to_be_hidden()
        assert "target_deployment" not in _apply(page)

    @pytest.mark.parametrize(
        "rail,field,row,value,key,sent",
        [
            ("local-users", "migrate-rename-local-user-override-netops",
             "migrate-rename-local-user-row-netops", "netadmin",
             "local_user_rename_map", {"netops": "netadmin"}),
            ("snmp", "migrate-rename-snmp-community-override-0",
             "migrate-rename-snmp-community-row-0", "fakeOtherCommunity",
             "snmp_community_rename_map", {"fakeCommunity": "fakeOtherCommunity"}),
            ("snmpv3", "migrate-rename-snmpv3-user-override-opsuser",
             "migrate-rename-snmpv3-user-row-opsuser", "opsuser2",
             "snmpv3_user_rename_map", {"opsuser": "opsuser2"}),
        ],
        ids=["local-users", "snmp", "snmpv3"],
    )
    def test_reset_all_takes_each_panes_map_out_of_the_next_request(
        self, page: Page, live_server_url: str,
        rail: str, field: str, row: str, value: str, key: str, sent: dict,
    ) -> None:
        _translate(page, live_server_url, "cisco_iosxe_cli", "cisco_iosxe_cli", _CISCO_WITH_EVERYTHING)
        page.locator(_tid("migrate-rename-open-btn")).click()
        page.locator(_tid(f"migrate-rename-rail-{rail}")).click()
        said = page.locator(_tid(row))
        expect(said).to_contain_text("(no rewrite)")
        page.locator(_tid(field)).fill(value)
        assert _apply(page)[key] == sent
        # The pane is redrawn from the job that came back: the row
        # says what the job renamed.  (The field holds what was typed
        # whether or not anything is redrawn.)
        expect(said).to_contain_text(value)
        expect(said).not_to_contain_text("(no rewrite)")
        expect(page.locator(_tid(field))).to_have_value(value)
        page.locator(_tid("migrate-rename-modal-reset")).click()
        assert key not in _apply(page)


# ---------------------------------------------------------------------------
# Member numbers and member lists
# ---------------------------------------------------------------------------


def _set_member(page: Page, side: str, rank: int, value: str) -> None:
    box = page.locator(_tid(f"migrate-device-{side}-member-{rank}-id"))
    box.fill(value)
    box.dispatch_event("change")


class TestMemberNumbersAndMemberLists:
    def test_what_the_number_field_holds_is_what_is_sent(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The browser has no rule for a member number.  ``1e1`` is ten
        and was sent as one; ``2.9`` was sent as two; a field left
        blank stayed blank over a device compiled "as member 1"."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        ports = page.locator(_tid("migrate-device-target-note-ports"))
        _set_member(page, "target", 0, "1e1")
        expect(ports).to_have_text(re.compile(r"^52 ports: 10/1 . 10/A4$"))
        assert _apply(page)["target_deployment"]["members"][0]["id"] == 10
        # Not a whole number: the server says so, in its own words.
        _set_member(page, "target", 0, "2.9")
        error = page.locator(_tid("migrate-device-target-note-error"))
        expect(error).to_contain_text("Input should be a valid integer")
        expect(_plan(page)).to_have_attribute("data-state", "invalid")
        # Left blank: the server picks, and the field shows what it picked.
        _set_member(page, "target", 0, "")
        expect(ports).to_have_text(re.compile(r"^52 ports: 1/1 . 1/A4$"))
        expect(page.locator(_tid("migrate-device-target-member-0-id"))).to_have_value("1")
        expect(error).to_have_count(0)
        assert _apply(page)["target_deployment"]["members"][0]["id"] == 1

    def test_an_unstated_bay_is_named_by_its_members_number(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        _set_member(page, "target", 0, "3")
        page.locator(_tid("migrate-device-target-add-member")).click()
        _set_member(page, "target", 1, "5")
        expect(page.locator(_tid("migrate-device-target-note-device"))).to_have_text(
            re.compile(r"^Target: 2 \u00d7 Aruba 2930M-48G-PoE\+ \(JL322A\) as members 3, 5 — ")
        )
        unstated = page.locator(_tid("migrate-device-target-note-unstated"))
        expect(unstated).to_have_text("Not stated, counted as empty: bay A of members 3, 5")
        # One of them stated: the other is still named by its number.
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        expect(unstated).to_have_text("Not stated, counted as empty: bay A of member 5")

    def test_a_stack_set_aside_by_standing_alone_comes_back(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Switching a stack to a mode in which a device stands alone
        kept member 1 and threw the others away without a word; so
        did choosing another model for the first member."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        page.locator(_tid("migrate-device-target-add-member")).click()
        _set_member(page, "target", 1, "4")
        ports = page.locator(_tid("migrate-device-target-note-ports"))
        expect(ports).to_have_text(re.compile(r"^104 ports: 1/1 . 4/A4$"))
        mode = page.locator(_tid("migrate-device-target-mode-select"))
        mode.focus()
        mode.select_option(value="standalone")
        expect(ports).to_have_text(re.compile(r"^52 ports: 1 . A4$"))
        expect(page.locator(_tid("migrate-device-target-member-1"))).to_have_count(0)
        expect(mode).to_be_focused()
        mode.select_option(value="stacked")
        expect(ports).to_have_text(re.compile(r"^104 ports: 1/1 . 4/A4$"))
        expect(page.locator(_tid("migrate-device-target-member-1-id"))).to_have_value("4")
        expect(page.locator(_tid("migrate-device-target-member-1-bay-A"))).to_have_value("JL083A")
        # Another model for the first member: the stack stays, and so
        # does the module the new model takes too.
        page.locator(_tid("migrate-rename-target-model-select")).select_option(
            value="fam:2930M:2930M-24G-PoEP"
        )
        expect(ports).to_have_text(re.compile(r"^80 ports: 1/1 . 4/A4$"))
        expect(page.locator(_tid("migrate-device-target-member-0-bay-A"))).to_have_value("JL083A")
        expect(page.locator(_tid("migrate-device-target-member-1-model"))).to_have_value(
            "2930M-48G-PoEP"
        )
        body = _apply(page)
        assert [
            (m["model"], m["id"]) for m in body["target_deployment"]["members"]
        ] == [("2930M-24G-PoEP", 1), ("2930M-48G-PoEP", 4)]

    def test_the_focus_stays_with_the_control_that_was_used(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A control that redraws the row took the focus with it: it
        fell to the page, and the next Tab started from the top."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        add = page.locator(_tid("migrate-device-target-add-member"))
        add.focus()
        page.keyboard.press("Enter")
        expect(page.locator(_tid("migrate-device-target-member-1"))).to_be_attached()
        expect(add).to_be_focused()
        model = page.locator(_tid("migrate-device-target-member-1-model"))
        model.focus()
        model.select_option(value="2930M-24G")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("76 ports")
        expect(model).to_be_focused()
        # Each control says which device and which member it is of.
        expect(model).to_have_attribute("aria-label", "Target device, member 2: model")
        expect(page.locator(_tid("migrate-device-target-member-1-bay-A"))).to_have_attribute(
            "aria-label", "Target device, member 2: module in bay A"
        )
        expect(page.locator(_tid("migrate-rename-target-model-select"))).to_have_attribute(
            "aria-label", "Target device model"
        )
        remove = page.locator(_tid("migrate-device-target-member-1-remove"))
        expect(remove).to_have_attribute("aria-label", "Remove Target device, member 2")
        remove.focus()
        page.keyboard.press("Enter")
        expect(page.locator(_tid("migrate-device-target-member-1"))).to_have_count(0)
        expect(add).to_be_focused()


# ---------------------------------------------------------------------------
# A server that does not answer, or answers late
# ---------------------------------------------------------------------------


def _settle(page: Page) -> None:
    """Let the page finish what an answer started: two frames and a turn
    of the event loop."""
    page.evaluate(
        """() => new Promise((done) => requestAnimationFrame(
            () => requestAnimationFrame(() => setTimeout(done, 0))))"""
    )


class TestAServerThatDoesNotAnswer:
    def test_a_detection_that_failed_is_said_and_asked_again(
        self, page: Page, live_server_url: str,
    ) -> None:
        """It failed in silence, and was never asked again for that
        text: the source stayed "(not declared)" with no word why."""
        page.route("**/api/v1/migration/detect-deployment", lambda route: route.abort())
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        said = page.locator(_tid("migrate-device-source-note-detect-failed"))
        expect(said).to_be_visible()
        expect(said).to_have_text(
            re.compile(r"^Could not read the device from the config \(.+\) — declare it yourself")
        )
        expect(_source_note(page)).to_have_class(re.compile(r"\bnotice-warn\b"))
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        page.unroute("**/api/v1/migration/detect-deployment")
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            SOURCE_2930F_48G
        )
        expect(said).to_have_count(0)

    def test_a_preview_that_did_not_arrive_is_not_called_invalid(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A preview that could not be fetched said "not valid yet",
        and Apply left both devices out and reported success.  It is
        no verdict: the note says it could not be checked, and Apply
        sends the devices for the server to compile itself."""
        expect(_source_note(page)).to_be_visible()
        page.route(
            "**/api/v1/migration/inventory",
            lambda route: route.fulfill(status=502, body="bad gateway"),
        )
        _pick_target(page, TARGET_2930M_48G)
        note = page.locator(_tid("migrate-device-target-note-unchecked"))
        expect(note).to_be_visible()
        expect(note).to_have_text(
            "Target device could not be checked here: The server answered 502 Bad Gateway. "
            "Apply sends it as declared, and the server decides."
        )
        expect(_target_note(page)).to_have_attribute("data-state", "unchecked")
        expect(_target_note(page)).not_to_have_class(re.compile(r"\bnotice-block\b"))
        assert alike(painted_background(_target_note(page)), painted_token(page, TOP, "--badge-partial-bg"))
        expect(_plan(page)).to_have_attribute("data-state", "unchecked")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            "A device could not be checked here — see the note above. "
            "Apply sends both devices, and the server decides."
        )
        body = _apply(page)
        assert "source_deployment" in body and "target_deployment" in body
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("48 paired")
        expect(page.locator(_tid("migrate-rename-auto-1"))).to_have_text("1/1")
        page.unroute("**/api/v1/migration/inventory")

    def test_a_preview_that_never_answers_is_given_up_on(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Apply waits for a preview in flight.  One that never
        answered held it for ever, and fired it minutes later."""
        expect(_source_note(page)).to_be_visible()
        page.clock.install()
        held: list = []
        page.route("**/api/v1/migration/inventory", lambda route: held.append(route))
        page.locator(_tid("migrate-rename-target-model-select")).select_option(
            value=TARGET_2930M_48G
        )
        # While it waits, the screen says it is waiting.
        expect(page.locator(_tid("migrate-device-target-note-checking"))).to_have_text(
            "Target device: checking …"
        )
        expect(_plan(page)).to_have_attribute("data-state", "checking")
        page.clock.fast_forward(21_000)
        expect(page.locator(_tid("migrate-device-target-note-unchecked"))).to_contain_text(
            "No answer from the server in 20 seconds."
        )
        expect(_plan(page)).to_have_attribute("data-state", "unchecked")
        assert len(held) == 1
        page.unroute("**/api/v1/migration/inventory")

    def test_model_families_that_did_not_load_are_said_and_asked_for_again(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Without them no family is offered.  The note said "The
        config states: JL260A [use it]" and the button did nothing."""
        page.route("**/api/v1/migration/model-families", lambda route: route.abort())
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-device-source-note-config-says"))).to_have_text(
            "The config states: JL260A"
        )
        missing = page.locator(_tid("migrate-device-source-note-families-missing"))
        expect(missing).to_be_visible()
        expect(missing).to_contain_text("The model families could not be loaded")
        expect(page.locator(_tid("migrate-device-source-use-detected"))).to_have_count(0)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        # Opening the modal again asks for them again, and they reach
        # both lists.
        page.unroute("**/api/v1/migration/model-families")
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            SOURCE_2930F_48G
        )
        expect(missing).to_have_count(0)
        _pick_target(page, TARGET_2930M_48G)

    def test_an_older_preview_does_not_replace_a_newer_one(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        held: list = []

        def hold_the_first(route) -> None:
            if held:
                route.continue_()
            else:
                held.append(route)

        page.route("**/api/v1/migration/inventory", hold_the_first)
        page.locator(_tid("migrate-rename-target-model-select")).select_option(
            value=TARGET_2930M_48G
        )
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        ports = page.locator(_tid("migrate-device-target-note-ports"))
        expect(ports).to_contain_text("52 ports")
        # The first request -- the device with its bay unstated, 48
        # ports -- answers now.
        with page.expect_response("**/api/v1/migration/inventory"):
            held[0].continue_()
        _settle(page)
        expect(ports).to_contain_text("52 ports")
        expect(page.locator(_tid("migrate-device-target-note-unstated"))).to_have_count(0)
        page.unroute("**/api/v1/migration/inventory")

    def test_a_preview_for_a_job_that_is_gone_is_not_drawn(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A source preview in flight, another config translated, the
        old answer arrives: the note described the old device under a
        select that said "(not declared)"."""
        expect(_source_note(page)).to_be_visible()
        held: list = []
        page.route("**/api/v1/migration/inventory", lambda route: held.append(route))
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="fam:2930F:2930F-24G-4SFP"
        )
        expect(page.locator(_tid("migrate-device-source-note-checking"))).to_be_visible()
        # A config that states no device, so nothing is declared for it.
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _NO_DEVICE_STATED)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        assert len(held) == 1
        with page.expect_response("**/api/v1/migration/inventory"):
            held[0].continue_()
        _settle(page)
        expect(page.locator(_tid("migrate-device-source-note-device"))).to_have_count(0)
        expect(page.locator(_tid("migrate-device-source-note-checking"))).to_have_count(0)
        page.unroute("**/api/v1/migration/inventory")

    def test_a_late_detection_is_not_drawn(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The same for what a config says of its own hardware.  An
        answer about the last config, arriving after another has been
        translated, is not about the config on the page: the list
        stays "(not declared)", with no "Read from the config" lines
        that this config does not hold."""
        held: list = []

        def hold_the_first(route) -> None:
            if held:
                route.continue_()
            else:
                held.append(route)

        page.route("**/api/v1/migration/detect-deployment", hold_the_first)
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        reading = page.locator(_tid("migrate-device-source-note-detecting"))
        expect(reading).to_be_visible()
        # A config that states no device, asked about and answered for.
        with page.expect_response("**/api/v1/migration/detect-deployment") as second:
            _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _NO_DEVICE_STATED)
        second.value.finished()
        source = page.locator(_tid("migrate-device-source-model-select"))
        expect(page.locator(_tid("migrate-rename-row-7"))).to_be_visible()
        expect(reading).to_have_count(0)
        expect(source).to_have_value("")
        assert len(held) == 1
        # Now the first config's answer: a 2930F, read from its banner.
        with page.expect_response("**/api/v1/migration/detect-deployment") as late:
            held[0].continue_()
        assert "JL260A" in json.dumps(late.value.json())
        _settle(page)
        expect(source).to_have_value("")
        expect(page.locator(_tid("migrate-device-source-note-device"))).to_have_count(0)
        expect(page.locator(_tid("migrate-device-source-note-read-from"))).to_have_count(0)
        page.unroute("**/api/v1/migration/detect-deployment")

    def test_nor_is_it_kept_for_the_next_opening(
        self, page: Page, live_server_url: str,
    ) -> None:
        """With the modal CLOSED while the next config is translated,
        nothing is asked about that config until the modal opens --
        so nothing else stands between the late answer and the page.
        Kept, it was the next config's device at the next opening:
        "52 ports" of a 2930F beside "The config does not say which
        device it came from"."""
        held: list = []

        def hold_the_first(route) -> None:
            if held:
                route.continue_()
            else:
                held.append(route)

        page.route("**/api/v1/migration/detect-deployment", hold_the_first)
        mp = _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        opener = page.locator(_tid("migrate-rename-open-btn"))
        opener.click()
        reading = page.locator(_tid("migrate-device-source-note-detecting"))
        expect(reading).to_be_visible()
        page.locator(_tid("migrate-rename-modal-close")).click()
        expect(page.locator(_tid("migrate-rename-modal"))).to_be_hidden()
        # A config that states no device, translated behind the closed
        # modal: it is not asked about yet.
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _NO_DEVICE_STATED)
        expect(mp.output).to_contain_text("printer")
        assert len(held) == 1
        # Now the first config's answer: a 2930F, read from its banner.
        with page.expect_response("**/api/v1/migration/detect-deployment") as late:
            held[0].continue_()
        assert "JL260A" in json.dumps(late.value.json())
        _settle(page)
        # Opened, the modal asks about the config on the page, and is
        # answered: it states no device.
        with page.expect_response("**/api/v1/migration/detect-deployment") as own:
            opener.click()
        assert "JL260A" not in json.dumps(own.value.json())
        expect(page.locator(_tid("migrate-rename-row-7"))).to_be_visible()
        expect(reading).to_have_count(0)
        _settle(page)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        expect(page.locator(_tid("migrate-device-source-note-device"))).to_have_count(0)
        expect(page.locator(_tid("migrate-device-source-note-read-from"))).to_have_count(0)
        page.unroute("**/api/v1/migration/detect-deployment")

    def test_apply_stays_held_while_it_is_out_and_a_late_answer_is_dropped(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The summary re-enabled the button on every redraw, so a row
        edit while Apply was out allowed a second one; and an answer
        that came back after a newer translation replaced its output.

        A request is given up when its job is replaced (the next
        test).  This one takes that away, as a browser without it
        would: the answer then does arrive, and must still not be
        drawn."""
        expect(_source_note(page)).to_be_visible()
        page.evaluate("window.AbortController = undefined")
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        held: list = []

        def hold_the_first(route) -> None:
            if held:
                route.continue_()
            else:
                held.append(route)

        page.route("**/api/v1/migration/plan", hold_the_first)
        button = page.locator(_tid("migrate-rename-apply-btn"))
        with page.expect_request("**/api/v1/migration/plan"):
            button.click()
        expect(button).to_have_text("Applying…")
        expect(button).to_be_disabled()
        # A row edit redraws the summary.  The button stays held.
        choose_override(page, "7", "__DROP__")
        expect(page.locator(_tid("migrate-rename-row-7"))).to_have_class(re.compile(r"\bhas-drop\b"))
        assert _dropped(page, "7") and not _dropped(page, "8")
        expect(button).to_be_disabled()
        # And Apply asked for by any other road does not go out twice.
        sent: list[str] = []
        page.on(
            "request",
            lambda request: sent.append(request.url)
            if request.url.endswith("/api/v1/migration/plan") else None,
        )
        page.evaluate("renameModalApply()")
        _settle(page)
        assert sent == []
        # A newer translation, behind the modal, while Apply is out.
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _NO_DEVICE_STATED)
        expect(aoss_2930f.output).to_contain_text("printer")
        with page.expect_response("**/api/v1/migration/plan"):
            held[0].continue_()
        _settle(page)
        # The old answer was for a job that is no longer on the page.
        expect(aoss_2930f.output).to_contain_text("printer")
        expect(aoss_2930f.output).not_to_contain_text("1/A1")
        expect(page.locator(_tid("migrate-rename-status"))).not_to_contain_text("Applied")
        expect(button).to_have_text("Apply & regenerate")
        expect(button).to_be_enabled()
        page.unroute("**/api/v1/migration/plan")

    def test_devices_changed_mid_apply_are_stale(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The mapping that comes back is of the devices that were
        SENT.  With a module taken out of its bay while Apply is out,
        it is the mapping of a device that is no longer the one
        declared: the strip says so, and is not the green of a
        pairing that stands."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        ports = page.locator(_tid("migrate-device-target-note-ports"))
        expect(ports).to_contain_text("52 ports")
        held: list = []
        page.route("**/api/v1/migration/plan", lambda route: held.append(route))
        with page.expect_request("**/api/v1/migration/plan") as sent:
            page.locator(_tid("migrate-rename-apply-btn")).click()
        body = json.loads(sent.value.post_data)
        assert body["target_deployment"]["members"][0]["modules"] == {"A": "JL083A"}
        # While it is out: nothing fitted, 48 ports.
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="__empty__")
        expect(ports).to_contain_text("48 ports")
        with page.expect_response("**/api/v1/migration/plan"):
            held[0].continue_()
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text("Applied")
        # The table is the mapping that was asked for, module and all.
        expect(page.locator(_tid("migrate-rename-auto-49"))).to_have_text("1/A1")
        expect(_plan(page)).to_have_attribute("data-stale", "true")
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            "The devices changed since this mapping was made — Apply to pair again."
        )
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_count(0)
        assert alike(painted_background(_plan(page)), painted_token(page, TOP, "--alert-info-bg"))
        page.unroute("**/api/v1/migration/plan")


#: A VLAN and a port, and nothing that says what the device is.
_NO_DEVICE_STATED = (
    'hostname "plain"\n'
    "interface 7\n"
    '   name "printer"\n'
    "   exit\n"
    'vlan 10\n   name "users"\n   untagged 7\n   exit\n'
)


# ---------------------------------------------------------------------------
# What the operator declared, and what the config said
# ---------------------------------------------------------------------------


class TestWhatWasReadAndWhatWasChosen:
    def test_an_edited_source_no_longer_says_it_was_read_from_the_config(
        self, page: Page, live_server_url: str,
    ) -> None:
        requests: list[str] = []
        page.on(
            "request",
            lambda request: requests.append(request.post_data or "")
            if request.url.endswith("/detect-deployment") else None,
        )
        _open(page, live_server_url, CAPTURE_2930M)
        read = page.locator(_tid("migrate-device-source-note-read-from"))
        expect(read).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-note-not-checked"))).to_have_count(0)
        page.locator(_tid("migrate-device-source-member-0-bay-A")).select_option(value="__empty__")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("48 ports")
        expect(read).to_have_count(0)
        # Edited by hand, it is checked against the port names the
        # config uses, as a device read from the config is: with its
        # bay empty, the module's ports are not on it.
        expect(page.locator(_tid("migrate-device-source-note-inconsistent"))).to_have_text(
            re.compile(r"^\d+ port names? the config uses (is|are) not on this device: 1/A1")
        )
        expect(page.locator(_tid("migrate-device-source-note-not-checked"))).to_have_count(0)
        expect(_source_note(page)).to_have_class(re.compile(r"\bnotice-warn\b"))
        assert len(requests) == 2 and '"deployment"' in requests[1]
        assert '"deployment"' not in requests[0]
        expect(page.locator(_tid("migrate-device-source-note-config-says"))).to_have_text(
            "The config states: JL323A"
        )
        # Taking the config's word again puts the focus on the device.
        page.locator(_tid("migrate-device-source-use-detected")).click()
        expect(read).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("52 ports")
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_be_focused()
        # "(not declared)" is a choice.  It sticks, and the config is
        # not asked again for a text it has answered for.
        page.locator(_tid("migrate-device-source-model-select")).select_option(value="")
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-device-source-note-config-says"))).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        assert len(requests) == 2

    def test_a_device_chosen_by_hand_is_checked_against_the_config(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A source device chosen by hand is checked against the port
        names the config uses, as one read from the config is (the
        server answers it beside its proposal: ``declared``).  A check
        that could not be had is said with its reason, and is asked
        again the next time the device is chosen."""
        declared: list[str] = []

        def refuse_a_declared_check(route) -> None:
            body = route.request.post_data or ""
            if '"deployment"' in body or '"profile"' in body:
                declared.append(body)
                route.abort()
            else:
                route.continue_()

        page.route("**/api/v1/migration/detect-deployment", refuse_a_declared_check)
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", _NO_DEVICE_STATED)
        with page.expect_response("**/api/v1/migration/detect-deployment"):
            page.locator(_tid("migrate-rename-open-btn")).click()
        source = page.locator(_tid("migrate-device-source-model-select"))
        expect(source).to_have_value("")
        source.select_option(value=SOURCE_2930F_48G)
        not_checked = page.locator(_tid("migrate-device-source-note-not-checked"))
        expect(not_checked).to_contain_text(
            "Not checked against the port names the config uses ("
        )
        expect(not_checked).to_contain_text("Apply lists any the device does not have")
        expect(_source_note(page)).to_have_class(re.compile(r"\bnotice-warn\b"))
        assert len(declared) == 1
        page.unroute("**/api/v1/migration/detect-deployment")
        # Chosen again: asked again, and answered.
        source.select_option(value="")
        source.select_option(value=SOURCE_2930F_48G)
        expect(page.locator(_tid("migrate-device-source-note-consistent"))).to_have_text(
            "Every port name the config uses (1) is a port of this device"
        )
        expect(not_checked).to_have_count(0)
        expect(page.locator(_tid("migrate-device-source-note-inconsistent"))).to_have_count(0)

    def test_a_vendor_with_no_device_to_choose_is_not_told_to_choose_one(
        self, page: Page, live_server_url: str,
    ) -> None:
        _translate(page, live_server_url, "vyos", "aruba_aoss", _VYOS)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_be_disabled()
        expect(page.locator(_tid("migrate-device-source-note-no-models"))).to_have_text(
            "No device model is known for this source vendor yet; its ports are "
            "translated by the shape of their names"
        )
        expect(_source_note(page)).not_to_contain_text("declare the device yourself")
        _pick_target(page, TARGET_2930M_48G)
        # Two names in the output are not ports of that target, and no
        # pairing can be had: said as a warning, with the names.
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(re.compile(
            r"^Ports are NOT paired by position: no device model is known for the source "
            r"vendor\. \d+ port names? in the output (is not a port|are not ports) of the "
            r"target device \(.+\)\. Give each a port of the target below\.$"
        ))
        expect(_plan(page)).to_have_attribute("data-state", "incomplete")
        expect(_plan(page)).to_have_attribute("data-outcome", "unpaired-names")
        # The hint is a warning.  The strip was amber for it; it is
        # red now, because the job on screen is also ``partial`` for
        # its names -- by name both ports end on ``1``, two interfaces
        # written as one -- and the strip says that ahead of the hint,
        # drawn as it is with nothing declared.
        expect(page.locator(_tid("migrate-rename-names-fused"))).to_have_text(
            "1 name of the output given more than one source name"
        )
        assert alike(painted_background(_plan(page)), painted_token(page, TOP, "--badge-failed-bg"))
        # No pairing is on offer to mend it: Apply is held, and says why.
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_disabled()
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_have_text(
            re.compile(r"^Apply is held: two rows end on one target name \(.+\) — ")
        )


_VYOS = """interfaces {
    ethernet eth0 {
        address 192.0.2.1/24
    }
    ethernet eth1 {
        address 198.51.100.1/24
    }
}
system {
    host-name v1
}
"""


# ---------------------------------------------------------------------------
# Every state a row can be in
# ---------------------------------------------------------------------------

_CISCO_WITH_A_MANAGEMENT_PORT = """hostname cat
!
interface GigabitEthernet0/0
 description oob
 ip address 192.0.2.10 255.255.255.0
!
interface GigabitEthernet1/0/1
 description desk
 switchport mode access
!
end
"""

#: A whole OPNsense config from the committed captures.
_OPNSENSE = (
    REPO_ROOT / "tests/fixtures/real/opnsense/opnsense_core_default.xml"
).read_text(encoding="utf-8")


#: An IOS-XE config whose VLAN interface and loopback have the same
#: names on EOS, beside two ports of a Catalyst 9300.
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

#: An AOS-CX sub-interface whose stanza states no tag.
_AOSCX_WITH_A_UNIT = """!Version ArubaOS-CX FL.10.10.1010
hostname r1
!
interface 1/1/1
    no shutdown
    routing
    description PARENT
interface 1/1/1.54
    no shutdown
    ip address 10.54.0.1/24
interface 1/1/2
    no shutdown
    routing
    ip address 10.2.0.1/24
"""

#: An IOS-XE unit typed in another letter case than its port.
_IOS_UNIT_IN_ANOTHER_CASE = """!
version 17.9
hostname r1
!
interface GigabitEthernet1/0/1
 description PARENT
!
interface gigabitethernet1/0/1.54
 encapsulation dot1Q 54
 ip address 10.54.0.1 255.255.255.0
!
interface GigabitEthernet1/0/2
 description OTHER
!
end
"""


class TestEveryRowStateIsDrawn:
    """States the change draws that no browser test reached.  With the
    code for any of them inverted or removed, the tier passed."""

    @pytest.mark.parametrize(
        ("target", "model"),
        [("arista_eos", "DCS-7050SX-64"), ("cisco_iosxe_cli", "C9300-48P")],
    )
    def test_a_name_that_is_no_port_has_its_row(
        self, page: Page, live_server_url: str, target: str, model: str,
    ) -> None:
        """With both devices declared the rows come from the plan,
        and the plan is of ports.  A VLAN interface and a loopback
        are ports of no device and nothing the plan lists.  Each
        still has its one row, from the job's list of the names
        that are no port, in the section after the plan's rows --
        onto another vendor and onto its own."""
        _translate(page, live_server_url, "cisco_iosxe_cli", target, _IOS_WITH_AN_SVI)
        _declare(page, "C9300-24P", model)
        job = _apply_and_read(page)
        assert job["port_mapping_plan"]["applied"]
        assert job["source_other_names"] == ["Vlan10", "Loopback0"]
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("2 paired")
        section = page.locator(_tid("migrate-rename-section-other"))
        for name in ("Vlan10", "Loopback0"):
            expect(page.locator(_tid(f"migrate-rename-row-{name}"))).to_have_count(1)
            expect(section.locator(_tid(f"migrate-rename-row-{name}"))).to_have_count(1)
            expect(page.locator(_tid(f"migrate-rename-auto-{name}"))).to_have_text("(unchanged)")
        # The two ports are rows of the plan; these two are not.
        expect(
            page.locator('[data-testid^="migrate-rename-row-"][data-plan-state]')
        ).to_have_count(2)
        expect(page.locator('[data-testid^="migrate-rename-row-"]')).to_have_count(4)
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text("4")
        page.locator(_tid("migrate-rename-section-summary-other")).click()
        expect(page.locator(_tid("migrate-rename-row-Vlan10"))).to_be_visible()

    def test_a_unit_with_no_tag_says_it_moved(
        self, page: Page, live_server_url: str,
    ) -> None:
        """AOS-CX onto EOS.  The unit went with its port to
        ``Ethernet1.54``, and its stanza states no tag.  A row that
        read "translated by name to Ethernet1.54", as the row of
        any other name the device does not have reads, would not
        say what happened to it.  It says it moved with its port,
        and why the plan does not vouch for it.  Accepted as shown -- the
        plan's line says to name the unit -- nothing is left to
        decide, the row says whose entry put it there, and the
        entry is not then marked as a name the target does not
        list."""
        mp = _translate(page, live_server_url, "aruba_aoscx", "arista_eos", _AOSCX_WITH_A_UNIT)
        _declare(page, "6300M-48G-PoE4-SFP56", "DCS-7050SX-64")
        job = _apply_and_read(page)
        assert job["port_mapping_plan"]["untagged_units"] == {"1/1/1.54": "Ethernet1.54"}
        row = page.locator(_tid("migrate-rename-row-1/1/1.54"))
        expect(row).to_have_attribute("data-plan-state", "off-inventory")
        expect(row).to_have_class(re.compile(r"\bneeds-decision\b"))
        state = page.locator(_tid("migrate-rename-plan-state-1/1/1.54"))
        expect(state).to_be_visible()
        expect(state).to_have_text(
            "moved with its port to Ethernet1.54, with no 802.1Q tag — the plan "
            "does not vouch for it: no tag was read for it from the source config"
        )
        expect(mp.status_summary).to_contain_text("partial")
        page.locator(_tid("migrate-rename-plan-accept")).click()
        job = _apply_and_read(page)
        assert job["port_mapping_plan"]["unresolved_ports"] == []
        assert job["port_mapping_plan"]["off_target"] == []
        expect(state).to_have_text(
            "not a port of the declared source device — sent to Ethernet1.54 "
            "by your own entry"
        )
        expect(row).not_to_have_class(re.compile(r"\bneeds-decision\b"))
        expect(row).not_to_have_class(re.compile(r"\bhas-offtarget\b"))
        expect(page.locator(_tid("migrate-rename-offtarget-1/1/1.54"))).to_have_count(0)
        expect(mp.status_summary).to_contain_text("completed")

    def test_one_in_another_case_says_it_moved(
        self, page: Page, live_server_url: str,
    ) -> None:
        """IOS names have no letter case, so the unit goes where
        its port goes, tag and all.  The plan does not count it as
        having followed.  Neither its row nor the plan's line may
        say it was translated by the shape of its name: each says
        what happened, and why the plan does not vouch for it."""
        _translate(
            page, live_server_url, "cisco_iosxe_cli", "arista_eos", _IOS_UNIT_IN_ANOTHER_CASE,
        )
        _declare(page, "C9300-24P", "DCS-7050SX-64")
        job = _apply_and_read(page)
        unit = "gigabitethernet1/0/1.54"
        assert job["port_mapping_plan"]["unvouched_units"] == {unit: "Ethernet1.54"}
        row = page.locator(_tid(f"migrate-rename-row-{unit}"))
        expect(row).to_have_class(re.compile(r"\bneeds-decision\b"))
        state = page.locator(_tid(f"migrate-rename-plan-state-{unit}"))
        expect(state).to_be_visible()
        expect(state).to_have_text(
            "moved with its port to Ethernet1.54 — the plan does not vouch for "
            "it: it is spelt in another letter case than its port, or is a "
            "unit of a unit"
        )
        report = page.locator(_tid("migrate-rename-plan-report"))
        expect(report).to_contain_text(
            f"1 sub-interface name(s) moved with their port ({unit} -> Ethernet1.54)"
        )
        expect(report).not_to_contain_text("name-shape translation")

    def test_names_that_are_not_ports_of_the_source_and_names_displaced(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A 28-port model declared for a config that uses 52 names.
        Twenty of the others are left as they are; four would have
        taken the names the four uplinks were paired onto, and were
        dropped instead."""
        expect(_source_note(page)).to_be_visible()
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="fam:2930F:2930F-24G-4SFP"
        )
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("28 ports")
        _pick_target(page, SOURCE_2930F_48G)
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("28 paired")
        off = page.locator(_tid("migrate-rename-plan-off-inventory"))
        expect(off).to_be_visible()
        expect(off).to_have_text("24 not on the source device")
        displaced = page.locator(_tid("migrate-rename-plan-displaced"))
        expect(displaced).to_be_visible()
        expect(displaced).to_have_text("4 displaced")
        row = page.locator(_tid("migrate-rename-row-29"))
        expect(row).to_have_attribute("data-plan-state", "off-inventory")
        expect(page.locator(_tid("migrate-rename-plan-state-29"))).to_have_text(
            "not a port of the declared source device — left as it is"
        )
        expect(page.locator(_tid("migrate-rename-row-49"))).to_have_attribute(
            "data-plan-state", "displaced"
        )
        expect(page.locator(_tid("migrate-rename-plan-state-49"))).to_have_text(
            "dropped — by name it would have taken a name another interface holds"
        )
        # The uplink of the declared device took the name.
        expect(page.locator(_tid("migrate-rename-auto-25"))).to_have_text("49")
        expect(page.locator(_tid("migrate-rename-why-25"))).to_have_text("uplink 1")
        # The rail counts the rows that are drawn, whatever their state.
        rows = page.locator('[data-testid^="migrate-rename-row-"]').count()
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text(str(rows))

    def test_a_unit_follows_its_port(self, page: Page, live_server_url: str) -> None:
        """Between two configs of one codec a unit goes where its port
        goes.  Before the pairing could be asked for with a collision
        on screen, this state could not be reached from the modal."""
        _translate(page, live_server_url, "juniper_junos", "juniper_junos", _JUNOS_WITH_A_UNIT)
        _declare(page, "EX4300-48T", "EX4300-48T")
        job = _apply_and_read(page)
        assert job["port_mapping_plan"]["sub_interfaces"] == {"ge-0/0/1.54": "ge-0/0/1.54"}
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("2 paired")
        row = page.locator(_tid("migrate-rename-row-ge-0/0/1.54"))
        expect(row).to_have_attribute("data-plan-state", "follows")
        expect(page.locator(_tid("migrate-rename-why-ge-0/0/1.54"))).to_have_text("follows its port")

    def test_a_management_port_kept_by_name_asks_for_a_decision(
        self, page: Page, live_server_url: str,
    ) -> None:
        _translate(
            page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_WITH_A_MANAGEMENT_PORT,
        )
        page.locator(_tid("migrate-rename-open-btn")).click()
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="profile:C9300-48P"
        )
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        row = page.locator(_tid("migrate-rename-row-GigabitEthernet0/0"))
        expect(row).to_be_visible()
        expect(row).to_have_attribute("data-plan-state", "unplaced")
        expect(row).to_have_class(re.compile(r"\bneeds-decision\b"))
        expect(page.locator(_tid("migrate-rename-plan-state-GigabitEthernet0/0"))).to_have_text(
            "kept as 1 — confirm the target has a management port"
        )
        expect(page.locator(_tid("migrate-rename-why-GigabitEthernet0/0"))).to_have_text("mgmt 1")
        # Kept is not "with no place — dropped": it is not counted as one.
        expect(page.locator(_tid("migrate-rename-plan-unplaced"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "1 needs your decision"
        )

    def test_ports_the_config_does_not_use_get_no_row(
        self, page: Page, live_server_url: str,
    ) -> None:
        _open(page, live_server_url, _SMALL_FABRIC)
        _pick_a_two_member_stack(page)
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("2 paired")
        expect(page.locator(_tid("migrate-rename-row-1/1"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-row-1/2"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-row-2/52"))).to_have_count(0)
        expect(page.locator('[data-testid^="migrate-rename-row-"][data-plan-state]')).to_have_count(2)

    def test_two_ports_on_one_target_port_block_and_draw_no_row_for_the_target(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """An entry typed before a target was chosen puts port 50
        where port 49 is paired.  The strip blocks and says which.  A
        warning that quotes the TARGET port used to become a table row
        for it, reading "(no mapping -- needs override)"."""
        expect(_source_note(page)).to_be_visible()
        page.locator(_tid("migrate-rename-override-50")).fill("1/a1")
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        # The entry is not a port of the target, and the list says so.
        texts = [text for _value, text in override_options(page, "50")]
        assert "(custom: 1/a1 — not a port of the target)" in texts
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "block")
        fused = page.locator(_tid("migrate-rename-plan-fused"))
        expect(fused).to_be_visible()
        expect(fused).to_have_text("1 target port given more than one source")
        assert ink(fused) == token_ink(page, "--feedback-danger-text")
        expect(page.locator(_tid("migrate-rename-plan-report"))).to_contain_text("1/A1 <- 49, 50")
        expect(page.locator(_tid("migrate-rename-row-1/A1"))).to_have_count(0)
        rows = page.locator('[data-testid^="migrate-rename-row-"]').count()
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text(str(rows))
        expect(aoss_2930f.status_summary).to_contain_text("partial")

    def test_a_plan_that_was_not_applied_is_not_drawn_as_one(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A generic profile lists no ports, so nothing can be paired
        by position.  The strip says so, in red, once -- and the
        status line beside it does not say the opposite."""
        _translate(page, live_server_url, "opnsense", "opnsense", _OPNSENSE)
        _declare(page, "Generic", "Generic")
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        job = _apply_and_read(page)
        assert job["port_mapping_plan"]["applied"] is False
        expect(_plan(page)).to_have_attribute("data-state", "unapplied")
        said = page.locator(_tid("migrate-rename-plan-unapplied"))
        expect(said).to_have_text(re.compile(r"^Ports were NOT paired by position: "))
        assert said.inner_text().count("translated by") == 1
        assert alike(painted_background(_plan(page)), painted_token(page, TOP, "--badge-failed-bg"))
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text(
            "Applied. Ports were NOT paired by position — see above."
        )

    def test_under_an_unapplied_plan_the_job_lists_the_pair(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Both devices declared, and nothing paired: the source
        profile lists no ports, so every name went by its shape and
        two ended on one.  The pairing decided none of them, so the
        job lists the pair as it would with no devices declared
        (``fused_ports``), and the plan, which was not applied, says
        nothing of it.  The page marks both rows and holds Apply for
        the pair."""
        _translate(page, live_server_url, "opnsense", "aruba_aoss", _OPNSENSE_TWO_PORTS)
        _declare(page, "Generic", TARGET_2930M_48G)
        job = _apply_and_read(page)
        assert job["port_mapping_plan"]["applied"] is False
        assert job["port_renames"] == {"igb0": "1", "igb1": "1"}
        assert job["fused_ports"] == {"1": ["igb0", "igb1"]}
        assert job["port_mapping_plan"]["fused"] == {}
        expect(_plan(page)).to_have_attribute("data-state", "unapplied")
        failed = painted_token(page, "#mig-rename-sections", "--badge-failed-bg")
        for name, other in (("igb0", "igb1"), ("igb1", "igb0")):
            mark = page.locator(_tid(f"migrate-rename-collision-{name}"))
            assert mark.get_attribute("title") == f"Written as one interface (1) with: {other}"
            assert alike(
                painted_background(page.locator(_tid(f"migrate-rename-source-{name}"))), failed,
            ), name
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_disabled()
        assert page.locator(_tid("migrate-rename-apply-why")).inner_text() == (
            "Apply is held: two rows end on one target name (1) — give one "
            "another target, or drop it."
        )

    def test_a_member_beside_its_namesake_crosses_and_an_unused_member_is_not_named(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The fabric's ports are of members 1 and 3.  Declared as
        members 2 and 3 onto a stack numbered 1 and 2: member 3 lands
        on member 2, a number the SOURCE also declares -- a crossing,
        though only one of the two numbers is on the other side.
        Member 2 has no port the config uses, and is not named."""
        _open_fabric(page, live_server_url, second=3)
        _set_member(page, "source", 0, "2")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_have_text(
            re.compile(r"^104 ports: 2/1 . 3/52$")
        )
        _pick_a_two_member_stack(page)
        job = _apply_and_read(page)
        lines = " ".join(job["port_mapping_plan"]["warnings"])
        assert "source member 3 with target member 2" in lines
        assert "source member 2 with target member 1" not in lines
        expect(page.locator(_tid("migrate-rename-plan-crossed"))).to_have_text(
            "crossed: member 3 → member 2"
        )
        expect(page.locator(_tid("migrate-rename-plan-members"))).to_have_count(0)


# ---------------------------------------------------------------------------
# Strings an operator can author, and names of any length
# ---------------------------------------------------------------------------


class TestStringsThatAreMarkupAreDrawnAsText:
    """The static guard is a search of two files for the ways markup
    gets written, by name.  This holds the same thing from the other
    side: a model family in which every string a person can author is
    markup is chosen, drawn, compiled and paired, and nothing in the
    page came of it but text."""

    def test_a_family_whose_every_string_is_markup(
        self, page: Page, live_server_url: str,
    ) -> None:
        page.add_init_script(f"window.{MARKUP_RAN} = [];")
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, MARKUP_FAMILY_MODEL_OPTION)
        note = _target_note(page)
        # Its panel is graded `inferred`: the note says so, in amber.
        expect(page.locator(_tid("migrate-device-target-note-evidence"))).to_have_text(
            "Port names NOT verified for this device"
        )
        expect(note).to_have_attribute("data-evidence", "inferred")
        assert alike(painted_background(note), painted_token(page, TOP, "--badge-partial-bg"))
        expect(page.locator(_tid("migrate-device-target-note-device"))).to_contain_text(
            "<img src=x onerror="
        )
        page.locator(_tid("migrate-device-target-note-caveats-summary")).click()
        expect(page.locator(_tid("migrate-device-target-note-caveats"))).to_contain_text(
            "</li></ul></details><script>"
        )
        # Its module, its fabric mode, a second member, and a pairing.
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="MARKUPMOD")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("10 ports")
        # With the bay stated, the grade alone keeps the note amber.
        expect(page.locator(_tid("migrate-device-target-note-unstated"))).to_have_count(0)
        expect(note).to_have_class(re.compile(r"\bnotice-warn\b"))
        assert alike(painted_background(note), painted_token(page, TOP, "--badge-partial-bg"))
        page.locator(_tid("migrate-device-target-mode-select")).select_option(value="vsf")
        page.locator(_tid("migrate-device-target-add-member")).click()
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("20 ports")
        _apply(page)
        expect(_plan(page)).to_contain_text("Ports paired by position")
        page.locator(_tid("migrate-rename-plan-report-summary")).click()
        override_options(page, "1")
        made = page.evaluate(
            """() => ({
                ran: window.__markup_ran,
                elements: document.querySelectorAll(
                    '#mig-rename-modal img, #mig-rename-modal svg, #mig-rename-modal script, '
                    + '#mig-rename-modal a, #mig-rename-modal iframe').length,
                handlers: [...document.querySelectorAll('#mig-rename-modal *')].filter(
                    (el) => [...el.attributes].some((a) => a.name.startsWith('on')
                        && a.name !== 'onclick')).length,
            })"""
        )
        assert made == {"ran": [], "elements": 0, "handlers": 0}

    def test_a_port_name_that_is_markup(self, page: Page, live_server_url: str) -> None:
        """RouterOS lets an operator name a port anything.  The name
        is the row's test id, its first cell, a key of the override
        map and part of the preview."""
        page.add_init_script(f"window.{MARKUP_RAN} = [];")
        name = "<img/src=x/onerror=window.__markup_ran.push(99)>"
        config = _ROUTEROS_NAMED.replace("name=core-a", f'name="{name}"').replace(
            "interface=core-a", f'interface="{name}"'
        )
        assert config.count(name) == 2
        _translate(page, live_server_url, "mikrotik_routeros", "mikrotik_routeros", config)
        _declare(page, "CRS310-8G+2S+", "CCR2004-1G-12S+2XS")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-source-" + name))).to_have_text(name)
        expect(page.locator(_tid("migrate-rename-flag-" + name + "-0"))).to_have_text(
            "ether2 in the device model"
        )
        made = page.evaluate(
            """() => ({
                ran: window.__markup_ran,
                images: document.querySelectorAll('#mig-rename-modal img').length,
            })"""
        )
        assert made == {"ran": [], "images": 0}

    def test_a_name_of_any_length_does_not_widen_the_table(
        self, page: Page, live_server_url: str,
    ) -> None:
        """One unbroken name of thousands of characters made the table
        that wide, and put every override control out of reach."""
        name = "x" * 3000
        _translate(
            page, live_server_url, "mikrotik_routeros", "mikrotik_routeros",
            _ROUTEROS_NAMED.replace("core-a", name),
        )
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-row-" + name))).to_be_visible()
        widths = page.evaluate(
            """() => {
                const pane = document.getElementById('mig-rename-table-pane');
                return [pane.scrollWidth, pane.clientWidth];
            }"""
        )
        assert widths[0] <= widths[1] + 1, widths
        field = page.locator(_tid("migrate-rename-override-" + name))
        box = field.bounding_box()
        pane = page.locator(_tid("migrate-rename-table-pane")).bounding_box()
        assert pane["x"] <= box["x"] and box["x"] + box["width"] <= pane["x"] + pane["width"] + 1


# ---------------------------------------------------------------------------
# An Apply that did not happen: why stays in the modal
# ---------------------------------------------------------------------------

_LONG_ANSWER = "a long answer from the server " * 40

#: Show a toast tall enough to lie over the modal's footer whatever the
#: fonts, and say for each button whether the toast is over its middle
#: and what a click there would land on.
_UNDER_A_TOAST = """([words, ids]) => {
    showToast(words, 'error');
    const toast = document.getElementById('_toast').getBoundingClientRect();
    return ids.map((id) => {
        const box = document.querySelector('[data-testid="' + id + '"]').getBoundingClientRect();
        const x = box.left + box.width / 2, y = box.top + box.height / 2;
        const hit = document.elementFromPoint(x, y);
        return {
            covered: toast.left <= x && x <= toast.right && toast.top <= y && y <= toast.bottom,
            hit: hit ? hit.getAttribute('data-testid') || hit.id || hit.tagName : null,
        };
    });
}"""

_REFUSED = "Not applied — the server refused the request: "


def _refuse(page: Page) -> None:
    """Send a pairing the server refuses: a member number the stack
    does not have."""
    _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
    member = page.locator(_tid("migrate-device-target-member-0-id"))
    member.fill("11")
    member.dispatch_event("change")
    expect(page.locator(_tid("migrate-device-target-note-error"))).to_be_visible()
    with page.expect_response("**/api/v1/migration/plan") as answer:
        page.locator(_tid("migrate-rename-apply-btn")).click()
    assert answer.value.status == 422


class TestWhyAnApplyDidNotHappenStays:
    """The server's reason for refusing an Apply was said in a toast
    and nowhere else: gone in four seconds, and for those four seconds
    lying over the modal's Cancel and Apply at a laptop's height, where
    it took their clicks -- its tint lets the buttons show through, so
    they looked pressable.  The reason is now the footer's status line,
    and a toast takes no click."""

    @pytest.mark.parametrize("width,height", [(1280, 720), (1024, 600)])
    def test_a_toast_takes_no_click_meant_for_what_is_under_it(
        self, page: Page, live_server_url: str, width: int, height: int,
    ) -> None:
        page.set_viewport_size({"width": width, "height": height})
        _open(page, live_server_url, CAPTURE_2930F)
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        buttons = ["migrate-rename-apply-btn", "migrate-rename-cancel-btn"]
        expect(page.locator(_tid(buttons[0]))).to_be_enabled()
        under = page.evaluate(_UNDER_A_TOAST, [_LONG_ANSWER, buttons])
        # The toast IS over both buttons, or what follows proves nothing.
        assert [each["covered"] for each in under] == [True, True], under
        assert [each["hit"] for each in under] == buttons, under
        # And a click lands where it was aimed while the toast shows: a
        # click that is intercepted is retried until the time allowed
        # runs out, which is shorter than the toast lasts.
        with (
            page.expect_request("**/api/v1/migration/plan"),
            page.expect_response("**/api/v1/migration/plan"),
        ):
            page.locator(_tid(buttons[0])).click(timeout=2_000)
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text("Applied")
        page.evaluate("(words) => showToast(words, 'error')", _LONG_ANSWER)
        expect(page.locator(_tid("toast"))).to_be_visible()
        page.locator(_tid(buttons[1])).click(timeout=2_000)
        expect(page.locator(_tid("migrate-rename-modal"))).to_be_hidden()

    @pytest.mark.parametrize("mode", THEMES)
    def test_the_reason_for_a_refusal_stays_in_the_footer(
        self, aoss_2930f: MigratePage, page: Page, mode: str,
    ) -> None:
        _in_theme(page, mode)
        status = page.locator(_tid("migrate-rename-status"))
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        width = _box(page, "#mig-rename-apply-btn")["width"]
        before = aoss_2930f.output.inner_text()
        _refuse(page)
        expect(status).to_have_text(
            re.compile("^" + re.escape(_REFUSED) + ".*member id 11 is outside 1-10")
        )
        expect(status).to_have_attribute("data-state", "failed")
        assert alike(ink(status), token_ink(page, "--feedback-danger-text"))
        # The toast goes.  The reason does not.
        expect(page.locator(_tid("toast"))).to_be_hidden(timeout=8_000)
        expect(status).to_contain_text("member id 11 is outside 1-10")
        expect(status).to_be_visible()
        assert _contrast_of(status) >= ON_THE_SURFACE, mode
        assert aoss_2930f.output.inner_text() == before
        # A long reason wraps beside the buttons: they keep their size
        # and stay in the footer, the footer in the modal, and the table
        # keeps its floor.
        button = _box(page, "#mig-rename-apply-btn")
        footer = _box(page, "#mig-rename-modal-footer")
        modal = _box(page, "#mig-rename-modal")
        assert button["width"] == pytest.approx(width, abs=0.5)
        assert footer["top"] <= button["top"] and button["bottom"] <= footer["bottom"]
        assert footer["bottom"] <= modal["bottom"] + 0.5
        rem = page.evaluate("parseFloat(getComputedStyle(document.documentElement).fontSize)")
        assert _box(page, "#mig-rename-modal-body")["height"] >= 13 * rem - 1
        # Put right and applied, the footer reports -- and not in the
        # ink of the error that was there.
        member = page.locator(_tid("migrate-device-target-member-0-id"))
        member.fill("2")
        member.dispatch_event("change")
        expect(page.locator(_tid("migrate-device-target-note-error"))).to_have_count(0)
        _apply(page)
        expect(status).to_have_text("Applied. Rendered output refreshed.")
        assert status.get_attribute("data-state") is None
        assert alike(ink(status), token_ink(page, "--text-faint"))
        _without_the_toast(page)
        assert _contrast_of(status) >= ON_THE_SURFACE, mode

    @pytest.mark.parametrize("mode", THEMES)
    def test_a_report_after_a_refusal_is_not_drawn_as_the_error(
        self, aoss_2930f: MigratePage, page: Page, mode: str,
    ) -> None:
        """The footer's line has more than one writer.  Each clears
        what marked the line before it."""
        _in_theme(page, mode)
        status = page.locator(_tid("migrate-rename-status"))
        _refuse(page)
        expect(status).to_have_attribute("data-state", "failed")
        assert alike(ink(status), token_ink(page, "--feedback-danger-text"))
        page.locator(_tid("migrate-rename-modal-reset")).click()
        expect(status).to_have_text("All overrides cleared.")
        assert status.get_attribute("data-state") is None
        assert alike(ink(status), token_ink(page, "--text-faint"))
        _without_the_toast(page)
        assert _contrast_of(status) >= ON_THE_SURFACE, mode

    @pytest.mark.parametrize("mode", THEMES)
    def test_an_apply_the_server_never_answered_says_so_and_stays(
        self, aoss_2930f: MigratePage, page: Page, mode: str,
    ) -> None:
        _in_theme(page, mode)
        status = page.locator(_tid("migrate-rename-status"))
        apply_button = page.locator(_tid("migrate-rename-apply-btn"))
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        expect(apply_button).to_be_enabled()
        before = aoss_2930f.output.inner_text()
        page.route("**/api/v1/migration/plan", lambda route: route.abort())
        apply_button.click()
        expect(status).to_have_text(
            re.compile(r"^Not applied — the server did not answer \(.+\)\.$")
        )
        expect(status).to_have_attribute("data-state", "failed")
        assert alike(ink(status), token_ink(page, "--feedback-danger-text"))
        expect(page.locator(_tid("toast"))).to_contain_text("Not applied: the server did not answer")
        _without_the_toast(page)
        assert _contrast_of(status) >= ON_THE_SURFACE, mode
        # Nothing was applied, and Apply can be pressed again.
        assert aoss_2930f.output.inner_text() == before
        expect(apply_button).to_be_enabled()
        expect(apply_button).to_have_text("Apply & regenerate")
        page.unroute("**/api/v1/migration/plan")
        _apply(page)
        expect(status).to_have_text("Applied. Rendered output refreshed.")
        assert status.get_attribute("data-state") is None
    @pytest.mark.parametrize(
        "reason", ["x" * 3000, "a reason " * 600], ids=["one-word", "many-lines"],
    )
    def test_a_reason_of_any_length_leaves_the_buttons_and_the_table(
        self, aoss_2930f: MigratePage, page: Page, reason: str,
    ) -> None:
        """A refusal can quote what it refuses, at any length.  The
        line breaks anywhere and scrolls in a few lines of its own."""
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        width = _box(page, "#mig-rename-apply-btn")["width"]
        # Written on the element: this is about how the line is drawn.
        page.evaluate(
            """(reason) => {
                const line = document.getElementById('mig-rename-status');
                line.textContent = reason;
                line.setAttribute('data-state', 'failed');
            }""",
            reason,
        )
        rem = page.evaluate("parseFloat(getComputedStyle(document.documentElement).fontSize)")
        button = _box(page, "#mig-rename-apply-btn")
        cancel = _box(page, _tid("migrate-rename-cancel-btn"))
        footer = _box(page, "#mig-rename-modal-footer")
        modal = _box(page, "#mig-rename-modal")
        assert button["width"] == pytest.approx(width, abs=0.5)
        for each in (button, cancel):
            assert modal["left"] <= each["left"] and each["right"] <= modal["right"], (each, modal)
            assert footer["top"] <= each["top"] and each["bottom"] <= footer["bottom"]
        assert footer["height"] <= 6 * rem, footer
        # It breaks where it has to; it is not read by scrolling sideways.
        wide = page.evaluate(
            """() => {
                const line = document.getElementById('mig-rename-status');
                return [line.scrollWidth, line.clientWidth];
            }"""
        )
        assert wide[0] <= wide[1] + 1, wide
        assert footer["bottom"] <= modal["bottom"] + 0.5
        assert _box(page, "#mig-rename-modal-body")["height"] >= 13 * rem - 1
        # Apply is still under the mouse.
        hit = page.evaluate(
            """() => {
                const box = document.getElementById('mig-rename-apply-btn').getBoundingClientRect();
                const at = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
                return at && at.id;
            }"""
        )
        assert hit == "mig-rename-apply-btn"


# ---------------------------------------------------------------------------
# Before Apply: the rows are in the source device's port order
# ---------------------------------------------------------------------------

_PORT_ROWS = """() => Array.from(
    document.querySelectorAll('[data-testid^="migrate-rename-source-"]')
).map((cell) => cell.textContent.trim()).filter((name) => /^[0-9]+$/.test(name))"""


def _port_rows(page: Page, first: list[str]) -> list[str]:
    """The numbered ports in the order the table lists them, once the
    list begins with *first* (the table is redrawn a moment after a
    device changes)."""
    page.wait_for_function(
        "(first) => JSON.stringify(("
        + _PORT_ROWS
        + ")().slice(0, first.length)) === JSON.stringify(first)",
        arg=first,
    )
    return page.evaluate(_PORT_ROWS)


#: A stanza for port 30, after the capture's one stanza (port 1).
_A_STANZA_FOR_PORT_30 = 'interface 30\n   name "late"\n   exit\n'


@pytest.fixture()
def aoss_with_a_late_stanza(page: Page, live_server_url: str) -> MigratePage:
    """The 2930F config with a second ``interface`` stanza, translated
    AOS-S to AOS-S, modal open."""
    mp = _translate(
        page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F + _A_STANZA_FOR_PORT_30,
    )
    page.locator(_tid("migrate-rename-open-btn")).click()
    expect(page.locator(_tid("migrate-rename-modal"))).to_be_visible()
    return mp


class TestTheTableBeforeApplyIsInPortOrder:
    """The job lists an AOS-S config's ports in the order of its
    interface records: the ports that have an ``interface`` stanza as
    their stanzas come, then every other port the VLANs' lists name,
    in port order -- 1, 30, 2, 3... for a switch with a stanza for
    ports 1 and 30.  (It used to list them as the config first
    mentions them, VLAN by VLAN: 1, 48-52, 35-47, 2...)  That is the
    table's order until Apply.  Where the source device is declared
    the rows are in its port order."""

    def test_a_declared_source_puts_the_rows_in_its_port_order(
        self, aoss_with_a_late_stanza: MigratePage, page: Page,
    ) -> None:
        # The source device is read from the config: 52 ports, 1 to 52.
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("52 ports")
        numbered = [str(n) for n in range(1, 53)]
        assert _port_rows(page, ["1", "2", "3"]) == numbered
        # Not declared, the order is the job's: the two ports with a
        # stanza, then the rest as an operator counts them.
        source = page.locator(_tid("migrate-device-source-model-select"))
        source.select_option(value="")
        as_named = _port_rows(page, ["1", "30", "2"])
        assert as_named == ["1", "30", *(str(n) for n in range(2, 53) if n != 30)]
        assert sorted(as_named, key=int) == numbered and as_named != numbered
        # A device with fewer ports: its own in its order, and the names
        # it does not have after them, in the order they had.
        source.select_option(value="fam:2930F:2930F-24G-4SFP")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("28 ports")
        rows = _port_rows(page, ["1", "2", "3"])
        assert rows[:28] == numbered[:28]
        assert rows[28:] == [name for name in as_named if int(name) > 28]

    def test_after_apply_the_order_is_the_plans(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The plan's rows are in the plan's order -- the source
        device's -- with whatever the operator did to them."""
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        assert _port_rows(page, ["1", "2", "3"]) == [str(n) for n in range(1, 53)]


# ---------------------------------------------------------------------------
# Nothing paired is not said to be paired
# ---------------------------------------------------------------------------

#: An AOS-S config whose banner names a device no model family
#: describes (a ProCurve 2848).
_UNDESCRIBED = (
    "; J4904A Configuration Editor; Created on release #I.10.107\n"
    'hostname "sw-edge-01"\n'
    'vlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-24\n   tagged 25-26\n   exit\n'
)

_WARN = "--badge-partial-bg"


class TestNothingPairedIsNotSaidToBePaired:
    """Two roads ended on a screen that said it had gone well when no
    port had been paired.  With a source device chosen by hand that is
    not the config's, "Accept as shown" and Apply gave a green strip
    headed "Ports paired by position" over "0 paired", ``completed``.
    And with a target declared and no source at all, Apply said
    "Applied. Rendered output refreshed." over an output that named
    twenty-six ports the target does not have -- the owner of this
    project, at sign-off, could not tell why nothing had changed."""

    def test_a_source_that_is_not_the_configs_pairs_nothing_and_says_so(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        # The config is of a 2930F (ports 1-52); a stacked 2930M is chosen.
        page.locator(_tid("migrate-device-source-model-select")).select_option(value=TARGET_2930M_48G)
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("1/1")
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        title = page.locator(_tid("migrate-rename-plan-title"))
        expect(title).to_have_text("No port was paired by position")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("0 paired")
        expect(page.locator(_tid("migrate-rename-plan-off-inventory"))).to_have_text(
            "52 not on the source device"
        )
        # Accepting what is on screen records the decisions.  It pairs nothing.
        page.locator(_tid("migrate-rename-plan-accept")).click()
        job = _apply_and_read(page)
        # Held for the manager account alone: nothing about a port.
        assert (job["status"], job["error"]) == ("partial", LEFT_OUT_THE_ACCOUNT)
        expect(title).to_have_text("No port was paired by position")
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(_plan(page)).to_have_attribute("data-outcome", "nothing-paired")
        assert alike(painted_background(_plan(page)), painted_token(page, TOP, _WARN))
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text(
            "Applied. No port was paired by position — see above."
        )
        expect(page.locator(_tid("toast"))).to_have_class(re.compile(r"\btoast-info\b"))

    def test_a_pairing_that_was_made_is_still_headed_as_one(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-title"))).to_have_text("Ports paired by position")
        expect(_plan(page)).to_have_attribute("data-outcome", "paired")
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text("Applied. Rendered output refreshed.")
        expect(page.locator(_tid("toast"))).to_have_class(re.compile(r"\btoast-success\b"))
        # Every paired port dropped by the operator is still a pairing
        # that was made: the heading is about the plan, not the count.
        for port in ("1", "2"):
            choose_override(page, port, "__DROP__")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-title"))).to_have_text("Ports paired by position")

    def test_a_target_with_no_source_says_what_the_output_names(
        self, page: Page, live_server_url: str,
    ) -> None:
        mp = _open(page, live_server_url, _UNDESCRIBED)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        expect(hint).to_have_text(
            "Ports are NOT paired by position: no source device is declared. 26 port names in "
            "the output are not ports of the target device (1, 2, 3, 4 …). Choose the source "
            "device, then Apply."
        )
        expect(_plan(page)).to_have_attribute("data-outcome", "unpaired-names")
        assert alike(painted_background(_plan(page)), painted_token(page, TOP, _WARN))
        before = mp.output.inner_text()
        body = _apply(page)
        assert "source_deployment" not in body and "target_deployment" not in body
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text(
            "Applied. Ports were NOT paired by position — see above."
        )
        expect(page.locator(_tid("toast"))).to_have_class(re.compile(r"\btoast-info\b"))
        assert mp.output.inner_text() == before
        # With the source chosen the same Apply pairs them.
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="fam:2930F:2930F-24G-4SFP"
        )
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("28 ports")
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-title"))).to_have_text("Ports paired by position")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("26 paired")
        expect(mp.output).to_contain_text("untagged 1/1-1/")
        expect(mp.output).to_contain_text("tagged 1/A1-1/A")
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text("Applied. Rendered output refreshed.")

    def test_a_target_whose_names_the_output_has_is_a_hint_as_it_was(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A flat profile of a switch that stands alone names its ports
        as the config does: nothing in the output is off the target."""
        _open(page, live_server_url, _UNDESCRIBED)
        page.locator(_tid("migrate-rename-target-model-select")).select_option(value="2930F-48G")
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        expect(hint).to_have_text(
            "Choose the source device as well to pair ports by position. Until then the "
            "target\u2019s port list only fills the choices below."
        )
        assert _plan(page).get_attribute("data-outcome") is None
        assert alike(painted_background(_plan(page)), painted_token(page, TOP, "--alert-info-bg"))
        _apply(page)
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text("Applied. Rendered output refreshed.")
        expect(page.locator(_tid("toast"))).to_have_class(re.compile(r"\btoast-success\b"))

    def test_a_device_cleared_after_a_pairing_says_what_apply_would_do(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(aoss_2930f.output).to_contain_text("1/A1")
        page.locator(_tid("migrate-device-source-model-select")).select_option(value="")
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        expect(hint).to_contain_text("The table below is still the mapping made with the devices as they were.")
        expect(hint).to_contain_text("Apply now would go back to translating port names by their shape.")
        expect(_plan(page)).to_have_attribute("data-stale", "true")


# ---------------------------------------------------------------------------
# An Apply ends
# ---------------------------------------------------------------------------


class TestAnApplyEnds:
    """An Apply had three ways not to end: its request outlived the job
    it was pressed for and held the button for the next one; a request
    the server never answered was never given up; and an answer the
    page could not read, or a translation that failed, left the footer
    empty or saying "Applied."."""

    def test_an_apply_is_given_up_when_its_job_is_replaced(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        held: list = []

        def hold_the_first(route) -> None:
            if held:
                route.continue_()
            else:
                held.append(route)

        page.route("**/api/v1/migration/plan", hold_the_first)
        button = page.locator(_tid("migrate-rename-apply-btn"))
        with page.expect_request("**/api/v1/migration/plan"):
            button.click()
        expect(button).to_have_text("Applying…")
        # A newer translation, behind the modal, while that Apply is out.
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _NO_DEVICE_STATED)
        expect(aoss_2930f.output).to_contain_text("printer")
        # Apply is free for the job now on the page, at once, and the
        # footer says nothing about a request nobody is waiting for.
        expect(button).to_have_text("Apply & regenerate")
        expect(button).to_be_enabled()
        expect(page.locator(_tid("migrate-rename-status"))).to_have_text("")
        expect(page.locator(_tid("toast"))).not_to_contain_text("Not applied")
        page.unroute("**/api/v1/migration/plan")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text("Applied")

    def test_an_apply_the_server_never_answers_is_given_up_at_its_limit(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        page.clock.install()
        held: list = []
        page.route("**/api/v1/migration/plan", lambda route: held.append(route))
        button = page.locator(_tid("migrate-rename-apply-btn"))
        before = aoss_2930f.output.inner_text()
        button.click()
        expect(button).to_have_text("Applying…")
        page.clock.fast_forward(119_000)
        expect(button).to_have_text("Applying…")
        page.clock.fast_forward(2_000)
        status = page.locator(_tid("migrate-rename-status"))
        expect(status).to_have_text("Not applied — the server did not answer in 120 seconds.")
        expect(status).to_have_attribute("data-state", "failed")
        expect(button).to_have_text("Apply & regenerate")
        expect(button).to_be_enabled()
        assert aoss_2930f.output.inner_text() == before
        assert len(held) == 1
        page.unroute("**/api/v1/migration/plan")

    def test_an_answer_the_page_cannot_read_is_not_applied_and_says_so(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A proxy's own page with a 200 in front of it."""
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        before = aoss_2930f.output.inner_text()
        page.route(
            "**/api/v1/migration/plan",
            lambda route: route.fulfill(status=200, content_type="text/html", body="<html>gateway</html>"),
        )
        page.locator(_tid("migrate-rename-apply-btn")).click()
        status = page.locator(_tid("migrate-rename-status"))
        expect(status).to_have_text(re.compile(r"^Not applied — the server\u2019s answer could not be read \(.+\)\.$"))
        expect(status).to_have_attribute("data-state", "failed")
        assert aoss_2930f.output.inner_text() == before
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()
        # An answer that is JSON and no job is no better.
        page.unroute("**/api/v1/migration/plan")
        page.route(
            "**/api/v1/migration/plan",
            lambda route: route.fulfill(status=200, content_type="application/json", body="{}"),
        )
        page.locator(_tid("migrate-rename-apply-btn")).click()
        expect(status).to_have_text("Not applied — the server\u2019s answer could not be read.")
        assert aoss_2930f.output.inner_text() == before
        page.unroute("**/api/v1/migration/plan")

    def test_a_translation_that_failed_is_not_applied_and_says_so(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        before = aoss_2930f.output.inner_text()
        page.route(
            "**/api/v1/migration/plan",
            lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"status": "failed", "error": "render: no such thing"}),
            ),
        )
        page.locator(_tid("migrate-rename-apply-btn")).click()
        status = page.locator(_tid("migrate-rename-status"))
        expect(status).to_have_text("Not applied — the translation failed: render: no such thing")
        expect(status).to_have_attribute("data-state", "failed")
        expect(page.locator(_tid("toast"))).to_have_class(re.compile(r"\btoast-error\b"))
        # The output is what it was, and the modal still describes it.
        assert aoss_2930f.output.inner_text() == before
        expect(page.locator(_tid("migrate-rename-row-1"))).to_be_visible()
        page.unroute("**/api/v1/migration/plan")
        _apply(page)
        expect(status).to_have_text("Applied. Rendered output refreshed.")


# ---------------------------------------------------------------------------
# A name is a name
# ---------------------------------------------------------------------------


class TestAPortNamedLikeAnObjectsOwnProperty:
    """RouterOS lets an operator name a port anything, ``__proto__``
    among them.  The override map has no prototype, so the row showed
    the entry; Apply then copied the map onto an ordinary object, where
    assigning that key sets the prototype and makes no entry.  The row
    said overridden, the request did not hold it, the job said
    ``completed``."""

    @pytest.mark.parametrize("name", ["__proto__", "constructor", "toString"])
    def test_what_the_row_shows_is_what_is_sent_and_what_is_kept(
        self, page: Page, live_server_url: str, name: str,
    ) -> None:
        config = _ROUTEROS_NAMED.replace("core-a", name)
        assert config.count(name) == 2
        _translate(page, live_server_url, "mikrotik_routeros", "mikrotik_routeros", config)
        page.locator(_tid("migrate-rename-open-btn")).click()
        field = page.locator(_tid("migrate-rename-override-" + name))
        field.click()
        field.press_sequentially("wan-b")
        body = _apply(page)
        assert body["port_rename_map"] == {name: "wan-b"}
        kept = page.evaluate(
            """() => Object.keys(localStorage)
                .filter((key) => key.startsWith('netcanon.rename-ack'))
                .map((key) => localStorage.getItem(key))"""
        )
        assert [json.loads(text)["ports"] for text in kept] == [{name: "wan-b"}]
        # Dropped, it is sent as dropped.
        page.locator(_tid("migrate-rename-drop-" + name)).click()
        assert _apply(page)["port_rename_map"] == {name: None}



# ---------------------------------------------------------------------------
# A release the page never sees
# ---------------------------------------------------------------------------

_ROW_ONE_IS_A_LIST = """(testid) => {
    for (const el of document.querySelectorAll('[data-testid]')) {
        if (el.getAttribute('data-testid') === testid) return el.tagName === 'SELECT';
    }
    return false;
}"""


def _press_and_no_release(page: Page) -> None:
    page.evaluate(
        "document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, buttons: 1}))"
    )


def _a_target_that_answers_after_the_press(page: Page) -> None:
    """Choose the target, press (and do not release) while its preview
    is out, then let the preview answer: the table's rebuild is now
    waiting for a release."""
    held: list = []
    page.route("**/api/v1/migration/inventory", lambda route: held.append(route))
    page.locator(_tid("migrate-rename-target-model-select")).select_option(value=TARGET_2930M_48G)
    expect(page.locator(_tid("migrate-device-target-note-checking"))).to_be_visible()
    _press_and_no_release(page)
    for route in held:
        route.continue_()
    page.unroute("**/api/v1/migration/inventory")
    expect(page.locator(_tid("migrate-device-target-note-ports"))).to_be_visible()
    _settle(page)
    # The wait is real: the device is declared and the table has not been redrawn.
    assert page.locator(_tid("migrate-rename-override-1")).evaluate("(el) => el.tagName") == "INPUT"


class TestAReleaseThePageNeverSees:
    """A rebuild of the table that nobody asked for by acting on it
    waits while a mouse button is down.  A list the browser draws
    outside the page can take the release with it; the page then waited
    for the next click, with a target device chosen and the table still
    offering free text.  Any later sign that no button is down ends the
    wait."""

    def test_a_pointer_that_moves_with_no_button_down_ends_the_wait(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _a_target_that_answers_after_the_press(page)
        page.mouse.move(40, 40)
        page.mouse.move(60, 60)
        page.wait_for_function(_ROW_ONE_IS_A_LIST, arg="migrate-rename-override-1")

    def test_a_key_ends_the_wait(self, aoss_2930f: MigratePage, page: Page) -> None:
        expect(_source_note(page)).to_be_visible()
        _a_target_that_answers_after_the_press(page)
        page.keyboard.press("Shift")
        page.wait_for_function(_ROW_ONE_IS_A_LIST, arg="migrate-rename-override-1")

    def test_a_pointer_that_moves_with_a_button_down_does_not(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A drag is a press that has not ended: the click it may
        become must still find its element."""
        expect(_source_note(page)).to_be_visible()
        _a_target_that_answers_after_the_press(page)
        page.evaluate(
            "document.body.dispatchEvent(new PointerEvent('pointermove', {bubbles: true, buttons: 1}))"
        )
        _settle(page)
        assert page.locator(_tid("migrate-rename-override-1")).evaluate("(el) => el.tagName") == "INPUT"
        page.evaluate(
            "document.body.dispatchEvent(new PointerEvent('pointerup', {bubbles: true}))"
        )
        page.wait_for_function(_ROW_ONE_IS_A_LIST, arg="migrate-rename-override-1")


#: Two ports, and a banner no model family describes (a ProCurve 2848).
_TWO_PORTS = (
    "; J4904A Configuration Editor; Created on release #I.10.107\n"
    'hostname "two"\n'
    "vlan 1\n   untagged 1-2\n   exit\n"
)


class TestWhatTheStripCallsAPairing:
    def test_every_pair_dropped_by_the_operator_is_still_a_pairing(
        self, page: Page, live_server_url: str,
    ) -> None:
        """"No port was paired" is about the plan -- no port the config
        uses is a port of the source device -- not about how many pairs
        still stand after the operator's own entries."""
        _open(page, live_server_url, _TWO_PORTS)
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="fam:2930F:2930F-24G-4SFP"
        )
        _pick_target(page, TARGET_2930M_24G)
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("2 paired")
        for port in ("1", "2"):
            choose_override(page, port, "__DROP__")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("0 paired")
        expect(page.locator(_tid("migrate-rename-plan-your-drops"))).to_have_text(
            "2 paired ports dropped by your own entries"
        )
        expect(page.locator(_tid("migrate-rename-plan-title"))).to_have_text("Ports paired by position")
        expect(_plan(page)).to_have_attribute("data-outcome", "paired")

    def test_names_translated_onto_the_targets_ports_are_not_strays(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Onto another vendor every name is translated by its shape.
        What is counted is the name in the OUTPUT: two Catalyst ports
        written ``1/1`` and ``1/2`` are ports of a 2930M stack -- and
        not of a 2930F that stands alone, whose ports are ``1``, ``2``
        (the next test)."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_SRC)
        page.locator(_tid("migrate-rename-open-btn")).click()
        _pick_target(page, TARGET_2930M_48G)
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        expect(hint).to_be_visible()
        expect(hint).not_to_contain_text("NOT paired")
        assert _plan(page).get_attribute("data-outcome") is None

    def test_a_name_is_counted_once_and_a_dropped_port_not_at_all(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Two Catalyst ports both read ``1/1``, which a 2930F that
        stands alone does not have; the uplink the translator dropped
        is in no output."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_TWO_ON_ONE_NAME)
        page.locator(_tid("migrate-rename-open-btn")).click()
        page.locator(_tid("migrate-rename-target-model-select")).select_option(value="2930F-48G")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(re.compile(
            r"^Ports are NOT paired by position: .+\. 1 port name in the output is not a port of "
            r"the target device \(1/1\)\. .+\.$"
        ))

    def test_the_window_losing_the_focus_ends_the_wait_for_a_release(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _a_target_that_answers_after_the_press(page)
        page.evaluate("window.dispatchEvent(new Event('blur'))")
        page.wait_for_function(_ROW_ONE_IS_A_LIST, arg="migrate-rename-override-1")


# ---------------------------------------------------------------------------
# The other four panes
# ---------------------------------------------------------------------------

#: A VLAN, two users, a community and two SNMPv3 users whose names are
#: properties every object has.
_CISCO_NAMED_LIKE_PROPERTIES = """hostname cat
!
username constructor privilege 15 secret 0 fakeSecretForTests
username netops privilege 15 secret 0 fakeSecretForTests
!
vlan 10
 name users
!
vlan 20
 name voice
!
interface GigabitEthernet1/0/1
 description desk
 switchport mode access
 switchport access vlan 10
!
snmp-server community fakeCommunity RO
snmp-server group opsgroup v3 priv
snmp-server user toString opsgroup v3 auth sha fakeAuthPass priv aes 128 fakePrivPass
snmp-server user opsuser opsgroup v3 auth sha fakeAuthPass priv aes 128 fakePrivPass
!
end
"""


def _open_pane(page: Page, base: str, rail: str, raw: str = _CISCO_WITH_EVERYTHING) -> None:
    _translate(page, base, "cisco_iosxe_cli", "cisco_iosxe_cli", raw)
    page.locator(_tid("migrate-rename-open-btn")).click()
    page.locator(_tid(f"migrate-rename-rail-{rail}")).click()


class TestTheOtherPanesCanBeTypedIn:
    """The ports table was rebuilt on every key until the device
    pickers landed, and its fix was made for that table only.  The
    VLAN, local-user, SNMP and SNMPv3 tables still were: ``private9``
    typed at a keyboard was ``p``, the focus was on the page, and ``p``
    was the community Apply sent.  Every test of these panes used
    ``fill``, which sets a value in one event."""

    @pytest.mark.parametrize(
        "rail,field,typed,key,sent",
        [
            ("local-users", "migrate-rename-local-user-override-netops", "netadmin9",
             "local_user_rename_map", {"netops": "netadmin9"}),
            ("snmp", "migrate-rename-snmp-community-override-0", "private9",
             "snmp_community_rename_map", {"fakeCommunity": "private9"}),
            ("snmpv3", "migrate-rename-snmpv3-user-override-opsuser", "opsuser9",
             "snmpv3_user_rename_map", {"opsuser": "opsuser9"}),
            ("vlans", "migrate-rename-vlan-override-10", "409",
             "vlan_rename_map", {"10": 409}),
        ],
    )
    def test_what_is_typed_is_held_and_sent(
        self, page: Page, live_server_url: str,
        rail: str, field: str, typed: str, key: str, sent: dict,
    ) -> None:
        _open_pane(page, live_server_url, rail)
        box = page.locator(_tid(field))
        box.click()
        typed_into = box.element_handle()
        box.press_sequentially(typed, delay=20)
        expect(box).to_have_value(typed)
        expect(box).to_be_focused()
        # The field that was clicked, not a copy made for each key.
        assert typed_into.evaluate("el => el.isConnected")
        assert _apply(page)[key] == sent

    def test_a_field_left_for_another_keeps_both(
        self, page: Page, live_server_url: str,
    ) -> None:
        _open_pane(page, live_server_url, "local-users", _CISCO_NAMED_LIKE_PROPERTIES)
        first = page.locator(_tid("migrate-rename-local-user-override-netops"))
        second = page.locator(_tid("migrate-rename-local-user-override-constructor"))
        first.click()
        first.press_sequentially("alpha")
        second.click()
        # Leaving a field rebuilds the table, which marks its row, and
        # the field that was clicked -- an element the rebuild made --
        # has the focus.  What comes next is typed where the focus
        # is: ``press_sequentially`` would put it on the field first.
        expect(page.locator(_tid("migrate-rename-local-user-row-netops"))).to_have_class(
            re.compile(r"\bhas-override\b")
        )
        expect(second).to_be_focused()
        page.keyboard.type("beta")
        expect(second).to_have_value("beta")
        expect(second).to_be_focused()
        expect(first).to_have_value("alpha")
        assert _apply(page)["local_user_rename_map"] == {"netops": "alpha", "constructor": "beta"}

    def test_a_drop_pressed_from_a_field_is_kept(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Leaving the field rebuilds the table.  A rebuild between the
        press on "drop" and its release replaces the link, and the
        click goes nowhere: the rebuild waits for the release."""
        _open_pane(page, live_server_url, "vlans", _CISCO_NAMED_LIKE_PROPERTIES)
        box = page.locator(_tid("migrate-rename-vlan-override-10"))
        box.click()
        box.press_sequentially("30")
        link = page.locator(_tid("migrate-rename-vlan-drop-20"))
        place = link.bounding_box()
        page.mouse.move(place["x"] + place["width"] / 2, place["y"] + place["height"] / 2)
        page.mouse.down()
        _settle(page)
        page.mouse.up()
        expect(page.locator(_tid("migrate-rename-vlan-row-20"))).to_have_class(re.compile(r"\bhas-drop\b"))
        expect(page.locator(_tid("migrate-rename-vlan-override-10"))).to_have_value("30")
        assert _apply(page)["vlan_rename_map"] == {"10": 30, "20": None}

    @pytest.mark.parametrize("typed", ["4095", "0", "40950"])
    def test_a_bad_vlan_id_is_kept_and_not_sent(
        self, page: Page, live_server_url: str, typed: str,
    ) -> None:
        """An id out of range was not stored, and the field was left
        showing it: after ``409`` and then ``4095`` the screen said
        4095 and Apply sent 409."""
        _open_pane(page, live_server_url, "vlans", _CISCO_NAMED_LIKE_PROPERTIES)
        box = page.locator(_tid("migrate-rename-vlan-override-10"))
        box.click()
        box.press_sequentially("409")
        box.press("Control+a")
        box.press_sequentially(typed)
        expect(box).to_have_value(typed)
        expect(box).to_have_attribute("aria-invalid", "true")
        expect(box).to_have_attribute("title", "Not a VLAN id (1-4094): nothing is sent for VLAN 10")
        # Left, the table is rebuilt and the field is another element.
        # It still says what was typed, and is still marked.  (Waited
        # for: read at once, it is the field that was typed in.)
        typed_into = box.element_handle()
        page.locator(_tid("migrate-rename-vlan-override-20")).click()
        page.wait_for_function("(field) => !field.isConnected", arg=typed_into)
        expect(box).to_have_value(typed)
        expect(box).to_have_attribute("aria-invalid", "true")
        # And it is DRAWN as what it is: with the focus elsewhere, a
        # red ring, where the field beside it has none.
        other = page.locator(_tid("migrate-rename-vlan-override-20"))
        page.locator(_tid("migrate-rename-apply-btn")).focus()
        failed = painted_token(page, _tid("migrate-rename-vlan-row-10"), "--badge-failed-fg")
        assert alike(painted_ring(box), failed), painted_ring(box)
        assert painted_ring(other) is None
        assert "vlan_rename_map" not in _apply(page)
        # Put right, it is an entry like any other.
        box = page.locator(_tid("migrate-rename-vlan-override-10"))
        box.click()
        box.press("Control+a")
        box.press_sequentially("30")
        assert box.get_attribute("aria-invalid") is None
        assert _apply(page)["vlan_rename_map"] == {"10": 30}

    def test_a_user_named_constructor_is_a_user(
        self, page: Page, live_server_url: str,
    ) -> None:
        """``constructor`` read from a map with a prototype is a
        function: the row opened as overridden to it.  And read so
        from what the job renamed, the row said the server had
        renamed the user to ``function Object() { [native code] }``."""
        _open_pane(page, live_server_url, "local-users", _CISCO_NAMED_LIKE_PROPERTIES)
        row = page.locator(_tid("migrate-rename-local-user-row-constructor"))
        expect(row).to_be_visible()
        expect(row).not_to_have_class(re.compile(r"\bhas-override\b"))
        expect(row).to_have_text("constructor(no rewrite)drop")
        box = page.locator(_tid("migrate-rename-local-user-override-constructor"))
        expect(box).to_have_value("")
        expect(box).to_have_attribute("placeholder", "target username (leave blank to keep)")
        box.click()
        box.press_sequentially("builder")
        body = _apply(page)
        assert body["local_user_rename_map"] == {"constructor": "builder"}
        page.locator(_tid("migrate-rename-rail-snmpv3")).click()
        expect(page.locator(_tid("migrate-rename-snmpv3-user-row-toString"))).to_have_text(
            "toString(no rewrite)drop"
        )
        v3 = page.locator(_tid("migrate-rename-snmpv3-user-override-toString"))
        expect(v3).to_have_value("")
        v3.click()
        v3.press_sequentially("stringer")
        body = _apply(page)
        assert body["snmpv3_user_rename_map"] == {"toString": "stringer"}
        assert body["local_user_rename_map"] == {"constructor": "builder"}
        kept = page.evaluate(
            """() => Object.keys(localStorage)
                .filter((key) => key.startsWith('netcanon.rename-ack'))
                .map((key) => localStorage.getItem(key))"""
        )
        (record,) = [json.loads(text) for text in kept]
        assert record["local_users"] == {"constructor": "builder"}
        assert record["snmpv3_users"] == {"toString": "stringer"}


#: Count every rebuild of a rename table from now on: each empties the
#: table's container, one record that takes nodes out of it.
_COUNT_THE_REBUILDS = """(id) => {
    window.__rename_rebuilds = 0;
    new MutationObserver((records) => {
        window.__rename_rebuilds += records.filter((r) => r.removedNodes.length).length;
    }).observe(document.getElementById(id), {childList: true});
}"""


class TestAFieldLeftIsOneRebuild:
    """A field left for another, and typed into at once, rebuilt the
    table twice.  The rebuild the press puts off lands after the keys
    typed next (the browser runs input before timers); it took out the
    field just typed into, whose ``change`` asked for a rebuild again,
    on the next turn.  On a slow runner that second rebuild replaced a
    link between ``bounding_box()`` finding it and measuring it, and
    the test that presses a link straight out of a field read no box.
    (The SNMP pane has one field, and is not here: no field of it can
    be left for another.)"""

    @pytest.mark.parametrize(
        "rail,sections,first,second,typed",
        [
            ("ports", "mig-rename-sections",
             "migrate-rename-override-GigabitEthernet1/0/1",
             "migrate-rename-override-AppGigabitEthernet1/0/1", ("1/17", "1/9")),
            ("vlans", "mig-rename-vlans-sections",
             "migrate-rename-vlan-override-10", "migrate-rename-vlan-override-20",
             ("30", "40")),
            ("local-users", "mig-rename-local-users-sections",
             "migrate-rename-local-user-override-netops",
             "migrate-rename-local-user-override-constructor", ("alpha", "beta")),
            ("snmpv3", "mig-rename-snmpv3-sections",
             "migrate-rename-snmpv3-user-override-opsuser",
             "migrate-rename-snmpv3-user-override-toString", ("ops9", "str9")),
        ],
    )
    def test_one_rebuild(
        self, page: Page, live_server_url: str,
        rail: str, sections: str, first: str, second: str, typed: tuple[str, str],
    ) -> None:
        if rail == "ports":
            _translate(
                page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_TWO_ON_ONE_NAME,
            )
            page.locator(_tid("migrate-rename-open-btn")).click()
        else:
            _open_pane(page, live_server_url, rail, _CISCO_NAMED_LIKE_PROPERTIES)
        one = page.locator(_tid(first))
        one.click()
        one.press_sequentially(typed[0])
        expect(one).to_have_value(typed[0])
        page.evaluate(_COUNT_THE_REBUILDS, sections)
        two = page.locator(_tid(second))
        two.click()
        two.press_sequentially(typed[1])
        expect(two).to_have_value(typed[1])
        _settle(page)
        # One rebuild, for the field that was left -- counted, so the
        # watch is not blind -- and the focus where it was being typed.
        assert page.evaluate("window.__rename_rebuilds") == 1
        expect(two).to_be_focused()
        expect(two).to_have_value(typed[1])
        expect(one).to_have_value(typed[0])


# ---------------------------------------------------------------------------
# Smaller things in the modal
# ---------------------------------------------------------------------------

_SAME_HOST_ONE = (
    "; JL260A Configuration Editor; Created on release #WC.16.07.0002\n"
    'hostname "sw"\n'
    'vlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-4,49-50\n   exit\n'
    'vlan 30\n   name "thirty"\n   tagged 49\n   exit\n'
)
_SAME_HOST_TWO = (
    "; JL260A Configuration Editor; Created on release #WC.16.07.0002\n"
    'hostname "sw"\n'
    'vlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-2,5-8\n   exit\n'
)


class TestOverridesKeptForAnotherConfig:
    """Overrides are remembered by source, target and HOST NAME.  Two
    configs can share a host name; the second then opened with the
    first one's entries -- those for ports it does not have with no
    row to show them, and Apply sent them all the same."""

    def test_an_entry_with_no_row_is_left_out(
        self, page: Page, live_server_url: str,
    ) -> None:
        _open(page, live_server_url, _SAME_HOST_ONE)
        for port, target in (("3", "9/9"), ("49", "9/8"), ("1", "9/7")):
            box = page.locator(_tid("migrate-rename-override-" + port))
            box.click()
            box.press_sequentially(target)
        page.locator(_tid("migrate-rename-rail-vlans")).click()
        vlan = page.locator(_tid("migrate-rename-vlan-override-30"))
        vlan.click()
        vlan.press_sequentially("31")
        page.locator(_tid("migrate-rename-rail-ports")).click()
        assert _apply(page)["port_rename_map"] == {"3": "9/9", "49": "9/8", "1": "9/7"}
        # The other config of that host name, behind the modal.
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _SAME_HOST_TWO)
        expect(page.locator(_tid("migrate-rename-row-5"))).to_be_visible()
        status = page.locator(_tid("migrate-rename-status"))
        expect(status).to_contain_text("Restored prior overrides (1 port)")
        expect(status).to_contain_text(
            "3 kept for this host name are for a name this config does not have, and were left out."
        )
        expect(page.locator(_tid("migrate-rename-override-1"))).to_have_value("9/7")
        expect(page.locator(_tid("migrate-rename-row-3"))).to_have_count(0)
        body = _apply(page)
        assert body["port_rename_map"] == {"1": "9/7"}
        assert "vlan_rename_map" not in body

    def test_what_was_left_out_is_still_kept(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Left out of the second config, the first one's entries
        were also dropped from what the browser keeps: back on the
        first config one port came back of three, and the VLAN did
        not."""
        _open(page, live_server_url, _SAME_HOST_ONE)
        for port, target in (("3", "9/9"), ("49", "9/8"), ("1", "9/7")):
            box = page.locator(_tid("migrate-rename-override-" + port))
            box.click()
            box.press_sequentially(target)
        page.locator(_tid("migrate-rename-rail-vlans")).click()
        vlan = page.locator(_tid("migrate-rename-vlan-override-30"))
        vlan.click()
        vlan.press_sequentially("31")
        page.locator(_tid("migrate-rename-rail-ports")).click()
        first = _apply(page)
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _SAME_HOST_TWO)
        expect(page.locator(_tid("migrate-rename-row-5"))).to_be_visible()
        _settle(page)
        # An entry of the second config's own, so that a save is made.
        box = page.locator(_tid("migrate-rename-override-5"))
        box.click()
        box.press_sequentially("9/5")
        assert _apply(page)["port_rename_map"] == {"1": "9/7", "5": "9/5"}
        (kept,) = _saved_overrides(page).values()
        assert kept["ports"] == {"3": "9/9", "49": "9/8", "1": "9/7", "5": "9/5"}
        assert kept["vlans"] == {"30": 31}
        # Back on the first config: its three ports and its VLAN.
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _SAME_HOST_ONE)
        expect(page.locator(_tid("migrate-rename-row-49"))).to_be_visible()
        _settle(page)
        for port, target in (("3", "9/9"), ("49", "9/8"), ("1", "9/7")):
            expect(page.locator(_tid("migrate-rename-override-" + port))).to_have_value(target)
        again = _apply(page)
        assert again["port_rename_map"] == first["port_rename_map"]
        assert again["vlan_rename_map"] == first["vlan_rename_map"] == {"30": 31}

    def test_reset_all_leaves_the_other_configs_entries(
        self, page: Page, live_server_url: str,
    ) -> None:
        _open(page, live_server_url, _SAME_HOST_ONE)
        for port, target in (("3", "9/9"), ("1", "9/7")):
            box = page.locator(_tid("migrate-rename-override-" + port))
            box.click()
            box.press_sequentially(target)
        _apply(page)
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _SAME_HOST_TWO)
        expect(page.locator(_tid("migrate-rename-row-5"))).to_be_visible()
        _settle(page)
        page.locator(_tid("migrate-rename-modal-reset")).click()
        expect(page.locator(_tid("migrate-rename-override-1"))).to_have_value("")
        # Port 1 is this config's too and is forgotten; port 3 is not.
        (kept,) = _saved_overrides(page).values()
        assert kept["ports"] == {"3": "9/9"}


    def test_another_hosts_entries_do_not_follow(
        self, page: Page, live_server_url: str,
    ) -> None:
        """What is set aside is for one host name.  A config of
        another host that has nothing kept starts with nothing set
        aside: the first host's entries are not written into its
        record."""
        _open(page, live_server_url, _SAME_HOST_ONE)
        box = page.locator(_tid("migrate-rename-override-3"))
        box.click()
        box.press_sequentially("9/9")
        _apply(page)
        # The second config of that host: port 3 is set aside.
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", _SAME_HOST_TWO)
        expect(page.locator(_tid("migrate-rename-row-5"))).to_be_visible()
        _settle(page)
        # A config of another host, with a port 5 of its own.
        other = _SAME_HOST_TWO.replace('hostname "sw"', 'hostname "other"')
        assert other != _SAME_HOST_TWO
        _translate_behind_the_modal(page, "aruba_aoss", "aruba_aoss", other)
        expect(page.locator(_tid("migrate-rename-row-5"))).to_be_visible()
        _settle(page)
        box = page.locator(_tid("migrate-rename-override-5"))
        box.click()
        box.press_sequentially("9/5")
        _apply(page)
        records = _saved_overrides(page)
        assert sorted(record["ports"] for record in records.values() if "5" in record["ports"]) == [
            {"5": "9/5"}
        ]


class TestSmallerThingsInTheModal:
    def test_a_long_name_does_not_slide_the_top(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The table's cells and the footer break a name anywhere; the
        lines under the strip and the notes did not, and one long name
        slid the pickers, the notes and the strip off to the left."""
        name = "x" * 300
        raw = _SAME_HOST_TWO + f'interface {name}\n   name "long"\n   exit\n'
        _open(page, live_server_url, raw)
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-report"))).to_contain_text(name)
        widths = page.evaluate(
            """() => {
                const top = document.getElementById('mig-rename-modal-top');
                top.scrollLeft = 5000;
                return [top.scrollWidth, top.clientWidth, top.scrollLeft];
            }"""
        )
        assert widths[0] <= widths[1] + 1 and widths[2] == 0, widths

    def test_a_closed_list_is_wide_enough_to_read(
        self, page: Page, live_server_url: str,
    ) -> None:
        """With a remark in the cell beside it the list was ninety-nine
        pixels wide: ``sfp-sfpplus11`` and ``sfp-sfpplus12`` both read
        ``sfp-sfpplu``."""
        _translate(page, live_server_url, "mikrotik_routeros", "mikrotik_routeros", _ROUTEROS_NAMED)
        _declare(page, "CRS310-8G+2S+", "CCR2004-1G-12S+2XS")
        _apply(page)
        choose_override(page, "ether1", "sfp-sfpplus12")
        rem = page.evaluate("parseFloat(getComputedStyle(document.documentElement).fontSize)")
        for port in ("ether1", "core-a"):
            box = page.locator(_tid("migrate-rename-override-" + port)).bounding_box()
            assert box["width"] >= 11 * rem - 1, (port, box)
        fits = page.locator(_tid("migrate-rename-override-ether1")).evaluate(
            """(list) => {
                const probe = document.createElement('span');
                probe.style.font = getComputedStyle(list).font;
                probe.style.visibility = 'hidden';
                probe.textContent = list.options[list.selectedIndex].textContent;
                document.body.appendChild(probe);
                const needed = probe.getBoundingClientRect().width;
                probe.remove();
                return [needed, list.getBoundingClientRect().width];
            }"""
        )
        assert fits[0] + 24 <= fits[1], fits
        # The table still fits its pane.
        pane = page.evaluate(
            """() => {
                const pane = document.getElementById('mig-rename-table-pane');
                return [pane.scrollWidth, pane.clientWidth];
            }"""
        )
        assert pane[0] <= pane[1] + 1, pane

    def test_profiles_are_under_their_own_heading(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Four 2930F switches are both a flat profile and a family
        model, under the same words.  The profiles go under a heading
        that says what they are."""
        groups = page.locator(_tid("migrate-rename-target-model-select")).evaluate(
            """(list) => Array.from(list.options).filter((o) => o.value).map((o) => [
                o.textContent, o.parentElement.tagName === 'OPTGROUP' ? o.parentElement.label : '',
            ])"""
        )
        flat = [label for label, group in groups if group == "Profiles — one fixed port list"]
        family = [label for label, group in groups if "model family" in group]
        assert "Aruba 2930F-48G-4SFP (JL260A)" in flat and "Aruba 2930F-48G-4SFP (JL260A)" in family
        assert all(group for _label, group in groups), groups
        # The families come first, as in the source list.
        assert groups[0][1].endswith("model family (mode, modules, stack members)")

    def test_a_vendor_with_no_families_has_none(
        self, page: Page, live_server_url: str,
    ) -> None:
        _translate(page, live_server_url, "cisco_iosxe_cli", "cisco_iosxe_cli", _CISCO_SRC)
        page.locator(_tid("migrate-rename-open-btn")).click()
        page.locator(_tid("migrate-rename-target-vendor-select")).select_option(value="arista_eos")
        parents = page.locator(_tid("migrate-rename-target-model-select")).evaluate(
            "(list) => Array.from(list.options).map((o) => o.parentElement.tagName)"
        )
        assert set(parents) == {"SELECT"} and len(parents) > 3

    def test_late_profiles_keep_the_chosen_vendor(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The vendor list is filled by the model families too.  The
        profiles, arriving after a family model was chosen, refilled it
        bare: "(none)" over a model, a mode, a member and a bay."""
        held: list = []
        page.route("**/api/v1/migration/target-profiles", lambda route: held.append(route))
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        # The vendor list is there without the profiles: the families filled it.
        vendor = page.locator(_tid("migrate-rename-target-vendor-select"))
        vendor.select_option(value="aruba_aoss")
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        source = page.locator(_tid("migrate-device-source-model-select"))
        before = source.evaluate("(list) => list.options.length")
        for route in held:
            route.continue_()
        page.unroute("**/api/v1/migration/target-profiles")
        page.wait_for_function(
            "(count) => document.getElementById('mig-device-source-model').options.length > count",
            arg=before,
        )
        expect(vendor).to_have_value("aruba_aoss")
        expect(page.locator(_tid("migrate-rename-target-model-select"))).to_have_value(TARGET_2930M_48G)
        expect(source).to_have_value(SOURCE_2930F_48G)
        assert "target_deployment" in _apply(page)

    def test_a_bay_named_constructor_is_a_bay(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """No shipped family can have one (a bay is one letter); the
        answer is edited on its way to the page.  The note used to
        throw, and the strip stayed on "Checking the device" for good."""

        def with_a_strange_bay(route) -> None:
            answer = route.fetch()
            data = answer.json()
            for member in data.get("members", []):
                member["unstated_bays"] = ["constructor"]
            route.fulfill(response=answer, json=data)

        page.route("**/api/v1/migration/inventory", with_a_strange_bay)
        _pick_target(page, TARGET_2930M_48G)
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_be_visible()
        expect(_target_note(page)).to_contain_text("bay constructor")
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        page.unroute("**/api/v1/migration/inventory")


# ---------------------------------------------------------------------------
# The footer's line, the keyboard, and detection that ends
# ---------------------------------------------------------------------------


class TestTheFooterIsAboutTheLastThing:
    """The line stayed until the next one was written.  So it outlived
    what it was about: a refusal of a member number that had since
    been corrected, "4 decisions recorded -- Apply to confirm" beside
    devices that had since changed (Apply then forgets them), "All
    overrides cleared." beside two overrides."""

    def test_a_refusal_goes_with_a_device_edit(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        status = page.locator(_tid("migrate-rename-status"))
        _refuse(page)
        expect(status).to_have_attribute("data-state", "failed")
        member = page.locator(_tid("migrate-device-target-member-0-id"))
        member.fill("2")
        member.dispatch_event("change")
        expect(status).to_have_text("")
        assert status.get_attribute("data-state") is None

    def test_what_was_recorded_goes_with_a_device(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        status = page.locator(_tid("migrate-rename-status"))
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        page.locator(_tid("migrate-rename-plan-accept")).click()
        # The button's own line is written after the clearing.
        expect(status).to_have_text("4 decisions recorded — Apply to confirm.")
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        expect(status).to_have_text("")

    def test_all_cleared_goes_with_a_new_override(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        status = page.locator(_tid("migrate-rename-status"))
        page.locator(_tid("migrate-rename-modal-reset")).click()
        expect(status).to_have_text("All overrides cleared.")
        box = page.locator(_tid("migrate-rename-override-1"))
        box.click()
        box.press_sequentially("9")
        expect(status).to_have_text("")

    def test_a_drop_clears_it_and_a_pane_does_not(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        status = page.locator(_tid("migrate-rename-status"))
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(status).to_have_text("Applied. Rendered output refreshed.")
        # Looking at another pane changes nothing.
        page.locator(_tid("migrate-rename-rail-vlans")).click()
        page.locator(_tid("migrate-rename-rail-ports")).click()
        expect(status).to_have_text("Applied. Rendered output refreshed.")
        page.locator(_tid("migrate-rename-rail-vlans")).click()
        page.locator(_tid("migrate-rename-vlan-drop-1")).click()
        expect(status).to_have_text("")


#: The test id of every control the open modal shows, in the order
#: of the page.
_CONTROLS_SHOWN = """() => Array.from(
    document.querySelectorAll('#mig-rename-modal [data-testid]')
).filter((el) => el.matches('button, select, input, textarea, summary, a[href]')
    && !el.disabled && el.getClientRects().length > 0
).map((el) => el.getAttribute('data-testid'))"""

_FOCUSED = """() => {
    const at = document.activeElement;
    return at ? (at.getAttribute('data-testid') || at.tagName) : '';
}"""


class TestTheKeyboardReachesIt:
    def test_tab_walks_the_modal_and_esc_leaves(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Opened from the keyboard, the modal takes the focus; Tab
        then stops at every control it shows, as far as Apply; Esc
        closes it and gives the focus back to the button that opened
        it.  The other tests reach a control with ``focus()``, which
        one taken out of the tab order accepts all the same."""
        _open(page, live_server_url, _SAME_HOST_ONE)
        # A source chosen by hand, so that the config's own is offered
        # back; a target with no uplink, so that two ports need a
        # decision.  Every kind of control is then on screen.
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="fam:2930F:2930F-48G-PoEP-4SFPP"
        )
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        page.locator(_tid("migrate-rename-modal-close")).click()
        opener = page.locator(_tid("migrate-rename-open-btn"))
        opener.focus()
        page.keyboard.press("Enter")
        modal = page.locator(_tid("migrate-rename-modal"))
        expect(modal).to_be_visible()
        expect(page.locator(_tid("migrate-rename-modal-close"))).to_be_focused()
        for name in (
            "migrate-device-source-use-detected",
            "migrate-device-target-add-member",
            "migrate-rename-plan-accept",
            "migrate-rename-override-49",
        ):
            expect(page.locator(_tid(name))).to_be_visible()
        # One control comes before the close button; from it, forwards.
        page.keyboard.press("Shift+Tab")
        expect(page.locator(_tid("migrate-rename-modal-reset"))).to_be_focused()
        shown = page.evaluate(_CONTROLS_SHOWN)
        stops = [page.evaluate(_FOCUSED)]
        while stops[-1] != "migrate-rename-apply-btn" and len(stops) < 2 * len(shown):
            page.keyboard.press("Tab")
            stops.append(page.evaluate(_FOCUSED))
        assert stops[-1] == "migrate-rename-apply-btn", stops
        # Every control was a stop, once, in the order of the page.
        missed = [name for name in shown if name not in stops]
        assert [name for name in stops if name in shown] == shown, ("not reached", missed)
        page.keyboard.press("Escape")
        expect(modal).to_be_hidden()
        expect(opener).to_be_focused()

    def test_tab_reaches_drop_and_enter_presses(
        self, page: Page, live_server_url: str,
    ) -> None:
        """It was a ``<span>``: no keyboard reached it."""
        _open_pane(page, live_server_url, "vlans")
        for testid in ("migrate-rename-vlan-drop-10",):
            link = page.locator(_tid(testid))
            assert link.evaluate("(el) => el.tagName") == "BUTTON"
        box = page.locator(_tid("migrate-rename-vlan-override-10"))
        box.focus()
        page.keyboard.press("Tab")
        expect(page.locator(_tid("migrate-rename-vlan-drop-10"))).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator(_tid("migrate-rename-vlan-row-10"))).to_have_class(re.compile(r"\bhas-drop\b"))
        # The focus is still on the button, which now undoes it.
        expect(page.locator(_tid("migrate-rename-vlan-drop-10"))).to_be_focused()
        expect(page.locator(_tid("migrate-rename-vlan-drop-10"))).to_have_text("un-drop")
        page.keyboard.press("Enter")
        expect(page.locator(_tid("migrate-rename-vlan-row-10"))).not_to_have_class(re.compile(r"\bhas-drop\b"))

    @pytest.mark.parametrize(
        "rail,testid",
        [
            ("ports", "migrate-rename-drop-GigabitEthernet1/0/1"),
            ("local-users", "migrate-rename-local-user-drop-netops"),
            ("snmp", "migrate-rename-snmp-community-drop-0"),
            ("snmpv3", "migrate-rename-snmpv3-user-drop-opsuser"),
        ],
    )
    def test_every_panes_drop_is_a_button(
        self, page: Page, live_server_url: str, rail: str, testid: str,
    ) -> None:
        _open_pane(page, live_server_url, rail)
        link = page.locator(_tid(testid))
        expect(link).to_be_visible()
        assert link.evaluate("(el) => [el.tagName, el.type]") == ["BUTTON", "button"]

    def test_apply_by_keyboard_keeps_the_focus(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The button is disabled while the request is out, which drops
        the focus to the page: the next Tab started from the top."""
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        button = page.locator(_tid("migrate-rename-apply-btn"))
        button.focus()
        with page.expect_response("**/api/v1/migration/plan"):
            page.keyboard.press("Enter")
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text("Applied")
        expect(button).to_be_focused()

    def test_a_name_typed_on_a_list_chooses_it(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Each key is a choice, and the table was rebuilt at each: the
        list was a new one and the name began again -- ``47`` typed
        chose port 7."""
        page.locator(_tid("migrate-rename-target-model-select")).select_option(value="2930F-48G")
        page.wait_for_function(_ROW_ONE_IS_A_LIST, arg="migrate-rename-override-1")
        row = page.locator(_tid("migrate-rename-override-3"))
        row.focus()
        page.keyboard.type("47", delay=60)
        expect(row).to_have_value("47")
        expect(row).to_be_focused()
        # Once the typing has stopped the row is marked.
        expect(page.locator(_tid("migrate-rename-row-3"))).to_have_class(
            re.compile(r"\bhas-override\b"), timeout=4_000,
        )
        expect(page.locator(_tid("migrate-rename-override-3"))).to_have_value("47")
        # Port 47 has that name already: two rows on it, and Apply says so.
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_contain_text("(47)")
        expect(page.locator(_tid("migrate-rename-row-7"))).not_to_have_class(re.compile(r"\bhas-collision\b"))

    def test_a_space_typed_before_a_redraw_stays(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The map holds a name trimmed.  A redraw from elsewhere, in
        the middle of a name with a space in it, gave the field the
        trimmed text back: ``my port`` came out ``myport``."""
        expect(_source_note(page)).to_be_visible()
        held: list = []
        page.route("**/api/v1/migration/inventory", lambda route: held.append(route))
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="fam:2930F:2930F-24G-4SFP"
        )
        box = page.locator(_tid("migrate-rename-override-1"))
        box.click()
        box.press_sequentially("my ")
        for route in held:
            route.continue_()
        page.unroute("**/api/v1/migration/inventory")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("28 ports")
        _settle(page)
        box = page.locator(_tid("migrate-rename-override-1"))
        expect(box).to_be_focused()
        expect(box).to_have_value("my ")
        box.press_sequentially("port")
        expect(box).to_have_value("my port")

    def test_a_kept_port_does_not_ask_for_a_name(
        self, page: Page, live_server_url: str,
    ) -> None:
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_TWO_ON_ONE_NAME)
        page.locator(_tid("migrate-rename-open-btn")).click()
        page.locator(_tid("migrate-rename-drop-TenGigabitEthernet1/1/1")).click()
        expect(page.locator(_tid("migrate-rename-row-TenGigabitEthernet1/1/1"))).to_have_class(
            re.compile(r"\bhas-override\b")
        )
        cell = page.locator(_tid("migrate-rename-auto-TenGigabitEthernet1/1/1"))
        expect(cell).not_to_contain_text("needs override")


class TestDetectionEnds:
    """Reading the device from the config had no time limit, said
    nothing while it was out, and was never asked for again for a text
    it had not answered for."""

    def test_it_says_so_gives_up_and_asks_again(
        self, page: Page, live_server_url: str,
    ) -> None:
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.clock.install()
        asked: list = []
        page.route("**/api/v1/migration/detect-deployment", lambda route: asked.append(route))
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-device-source-note-detecting"))).to_have_text(
            "Reading the source device from the config …"
        )
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        page.clock.fast_forward(21_000)
        failed = page.locator(_tid("migrate-device-source-note-detect-failed"))
        expect(failed).to_contain_text("no answer from the server in 20 seconds")
        assert len(asked) == 1
        # Asked again the next time the modal opens, and answered this time.
        page.unroute("**/api/v1/migration/detect-deployment")
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(SOURCE_2930F_48G)

    def test_families_that_fail_are_said_at_once(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The note went on saying no family describes the device until
        the modal was reopened."""
        held: list = []
        page.route("**/api/v1/migration/model-families", lambda route: held.append(route))
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        missing = page.locator(_tid("migrate-device-source-note-families-missing"))
        expect(missing).to_contain_text("No model family loaded here describes it")
        for route in held:
            route.abort()
        page.unroute("**/api/v1/migration/model-families")
        expect(missing).to_contain_text("The model families could not be loaded")


# ---------------------------------------------------------------------------
# The strip is a live region
# ---------------------------------------------------------------------------

#: Count every rewrite of the strip's content from now on.
_WATCH_THE_STRIP = """() => {
    window.__strip_rewrites = 0;
    new MutationObserver((records) => { window.__strip_rewrites += records.length; })
        .observe(document.getElementById('mig-rename-plan'),
                 {childList: true, characterData: true, subtree: true});
}"""


class TestAStripThatSaysTheSameIsLeftAlone:
    """The strip is a polite live region, and it is drawn again with
    every summary -- one for each key typed in a row.  It was emptied
    and refilled each time: four keys, four rewrites of a strip whose
    words had not changed, each of them something a screen reader may
    read out again."""

    def test_typing_leaves_the_same_strip_alone(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        expect(_plan(page)).to_have_attribute("aria-live", "polite")
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        expect(hint).to_have_text("Choose the target device to pair ports by position.")
        said = hint.element_handle()
        page.evaluate(_WATCH_THE_STRIP)
        field = page.locator(_tid("migrate-rename-override-1"))
        field.click()
        field.press_sequentially("1/17")
        expect(field).to_have_value("1/17")
        _settle(page)
        assert page.evaluate("window.__strip_rewrites") == 0
        assert said.evaluate("el => el.isConnected")
        # What it says changing is drawn, and is counted: the watch
        # is not blind.
        _pick_target(page, TARGET_2930M_48G)
        expect(_plan(page)).to_have_attribute("data-state", "ready")
        expect(hint).to_have_text(
            "Both devices are declared — Apply to pair their ports by position."
        )
        assert page.evaluate("window.__strip_rewrites") > 0
        assert not said.evaluate("el => el.isConnected")

    def test_a_strip_that_fails_is_taken_away(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """Drawn aside, a strip that fails half way is never put in.
        Then the one before it must not be left either, saying what
        it said about a job that is no longer the one on the page:
        here the answer's plan cannot be read, and the strip that said
        both devices were declared is taken away."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        expect(hint).to_have_text(
            "Both devices are declared — Apply to pair their ports by position."
        )

        def with_pairings_that_are_no_list(route) -> None:
            answer = route.fetch()
            job = answer.json()
            job["port_mapping_plan"]["pairings"] = 5
            route.fulfill(response=answer, json=job)

        page.route("**/api/v1/migration/plan", with_pairings_that_are_no_list)
        page.locator(_tid("migrate-rename-apply-btn")).click()
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text(
            "this dialog could not be redrawn"
        )
        expect(aoss_2930f.output).to_contain_text("1/A1")
        expect(hint).to_have_count(0)
        expect(_plan(page)).to_be_hidden()
        page.unroute("**/api/v1/migration/plan")


# ---------------------------------------------------------------------------
# A config from the store
# ---------------------------------------------------------------------------


@pytest.fixture()
def store(_e2e_configs_dir: Path) -> Iterator[Callable[[str, str], str]]:
    """Put a text in the config store as a backup of a host, laid out
    as the file store lays one out, and get its file name back.  Dated
    long ago: a test that takes the newest stored config does not get
    this one.

    The store is the session's, so what a test puts there it takes
    out when it ends, and the store is then checked to hold no config
    of this kind.  Left behind, the two files were the stored configs
    another module's test found: one written for a session whose
    only stored configs are the canned Cisco backups."""
    kind = _e2e_configs_dir / "Aruba"
    made: list[Path] = []

    def put(host: str, text: str) -> str:
        name = f"Aruba_{host}_20200101_000000.cfg"
        home = kind / host
        home.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(text, encoding="utf-8")
        made.append(home / name)
        return name

    yield put
    for path in made:
        path.unlink(missing_ok=True)
    for home in [*{path.parent for path in made}, kind]:
        if home.is_dir() and not any(home.iterdir()):
            home.rmdir()
    assert not kind.exists(), sorted(kind.rglob("*"))


def _translate_stored(page: Page, base: str, name: str) -> MigratePage:
    """The stored config *name* translated AOS-S to AOS-S."""
    mp = MigratePage(page)
    page.goto(base + "/migrate")
    mp.source_select.wait_for(state="visible", timeout=5_000)
    mp.pick_source("aruba_aoss")
    mp.pick_target("aruba_aoss")
    page.locator(_tid("migrate-input-mode-filename")).click()
    page.locator(_tid("migrate-filename-select")).select_option(value=name)
    mp.submit_and_wait()
    return mp


def _asked_about(page: Page) -> list[dict]:
    """Every question the page puts about a config's hardware from
    now on, as it is sent."""
    asked: list[dict] = []
    page.on(
        "request",
        lambda request: asked.append(json.loads(request.post_data or "{}"))
        if request.url.endswith("/detect-deployment") else None,
    )
    return asked


class TestAStoredConfigMeetsTheModal:
    """Every other test here pastes its config.  One translated from
    the store has no text on the page: what the server is asked about,
    and what tells one config from the next, is the file's name."""

    def test_it_is_asked_about_by_its_file_name(
        self, page: Page, live_server_url: str, store: Callable[[str, str], str],
    ) -> None:
        name = store("10-99-0-1", _SAME_HOST_ONE)
        asked = _asked_about(page)
        _translate_stored(page, live_server_url, name)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            SOURCE_2930F_48G
        )
        expect(page.locator(_tid("migrate-device-source-note-read-from"))).to_contain_text(
            "Read from the config"
        )
        assert asked == [{"source": "aruba_aoss", "source_filename": name}]
        # Apply names the file too, and sends no text.
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        body = _apply(page)
        assert body["source_filename"] == name and "raw_text" not in body
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("6 paired")

    def test_two_files_of_one_codec_are_two_texts(
        self, page: Page, live_server_url: str, store: Callable[[str, str], str],
    ) -> None:
        """The second file is asked about for itself, and its device
        is the one shown: not the first file's."""
        first = store("10-99-0-1", _SAME_HOST_ONE)
        second = store("10-99-0-2", _stack_of(2))
        asked = _asked_about(page)
        mp = _translate_stored(page, live_server_url, first)
        page.locator(_tid("migrate-rename-open-btn")).click()
        source = page.locator(_tid("migrate-device-source-model-select"))
        expect(source).to_have_value(SOURCE_2930F_48G)
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-filename-select")).select_option(value=second)
        with page.expect_response("**/api/v1/migration/plan"):
            mp.submit_btn.click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(source).to_have_value("fam:2930M:2930M-48G-PoEP")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("96 ports")
        assert [each.get("source_filename") for each in asked] == [first, second]


# ---------------------------------------------------------------------------
# The names no pairing decides
# ---------------------------------------------------------------------------

#: Two Junos VLAN interfaces, which EOS writes as one ``Vlan100``.
_JUNOS_TWO_VLAN_INTERFACES = """set system host-name r1
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24
set interfaces irb unit 100 family inet address 192.0.2.65/26
set interfaces vlan unit 100 family inet address 192.0.2.2/32
"""

#: A FortiGate aggregate an operator called ``LAG_CORE``: no
#: classifier reads the name, and Junos has no interface of it.
_FORTIGATE_LAG_NAMED = """config system interface
    edit "internal1"
        set type physical
    next
    edit "internal2"
        set type physical
    next
    edit "LAG_CORE"
        set ip 192.168.1.1 255.255.255.0
        set type aggregate
        set member "internal1" "internal2"
    next
end
"""


class TestTheNamesNoPairingDecides:
    """With both devices declared the pairing decides the hardware
    ports, and the job says of every other name what it says with no
    devices declared.  The strip draws that beside the plan's own
    account, in the same chips; Apply is held for two names on one;
    the footer does not call such a job refreshed; and an entry
    settles each name."""

    def test_two_vlan_interfaces_on_one_hold_the_job_and_apply(
        self, page: Page, live_server_url: str,
    ) -> None:
        mp = _translate(
            page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_TWO_VLAN_INTERFACES,
        )
        _declare(page, "EX4300-48T", "DCS-7050SX-64")
        job = _apply_and_read(page)
        assert job["port_mapping_plan"]["applied"]
        assert job["port_mapping_plan"]["fused"] == {}
        assert job["fused_ports"] == {"Vlan100": ["irb.100", "vlan.100"]}
        expect(mp.status_summary).to_contain_text("partial")
        strip = _plan(page)
        expect(strip).to_have_attribute("data-state", "block")
        expect(page.locator(_tid("migrate-rename-plan-title"))).to_have_text(
            "Ports paired by position"
        )
        chip = page.locator(_tid("migrate-rename-names-fused"))
        expect(chip).to_have_text("1 name of the output given more than one source name")
        expect(page.locator(_tid("migrate-rename-names-how"))).to_have_text(
            "Give all but one of the rows that share a name a target of their own, "
            "or drop them. Then Apply."
        )
        # The devices are declared: the strip does not offer them, and
        # has one title, the plan's.
        expect(strip).not_to_contain_text("choose both devices")
        expect(page.locator(_tid("migrate-rename-names-title"))).to_have_count(0)
        assert alike(painted_background(strip), painted_token(page, TOP, "--badge-failed-bg"))
        assert ink(chip) == token_ink(page, "--feedback-danger-text")
        assert page.locator(_tid("migrate-rename-status")).inner_text() == (
            "Applied. The mapping reports something that has to be put right — see above."
        )
        # The rows are the job's: Apply is held, and says why.
        button = page.locator(_tid("migrate-rename-apply-btn"))
        expect(button).to_be_disabled()
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_have_text(
            "Apply is held: two rows end on one target name (Vlan100) — "
            "give one another target, or drop it."
        )
        page.locator(_tid("migrate-rename-drop-vlan.100")).click()
        expect(button).to_be_enabled()
        settled = _apply_and_read(page)
        assert settled["status"] == "completed" and settled["fused_ports"] == {}
        expect(chip).to_have_count(0)
        expect(strip).to_have_attribute("data-state", "ok")
        expect(mp.status_summary).to_contain_text("completed")

    def test_a_name_left_under_its_source_name_needs_a_decision(
        self, page: Page, live_server_url: str,
    ) -> None:
        mp = _translate(page, live_server_url, "fortigate_cli", "juniper_junos", _FORTIGATE_LAG_NAMED)
        _declare(page, "60F", "EX4300-48T")
        job = _apply_and_read(page)
        assert job["untranslated_ports"] == ["LAG_CORE"]
        assert job["port_mapping_plan"]["unresolved_ports"] == []
        strip = _plan(page)
        expect(strip).to_have_attribute("data-state", "warn")
        left = page.locator(_tid("migrate-rename-names-left"))
        expect(left).to_have_text(
            "1 name left under its source name: not read as any kind of port"
        )
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "1 needs your decision"
        )
        # Not decided by "Accept as shown": whether the name is right
        # on the target is said row by row.
        expect(page.locator(_tid("migrate-rename-plan-accept"))).to_have_count(0)
        assert alike(painted_background(strip), painted_token(page, TOP, "--badge-partial-bg"))
        assert ink(left) == token_ink(page, "--feedback-warn-text")
        # Not "Rendered output refreshed" over a job that is partial.
        assert page.locator(_tid("migrate-rename-status")).inner_text() == (
            "Applied. Port names are still not settled — see above."
        )
        expect(page.locator(_tid("migrate-rename-decision-LAG_CORE"))).to_be_visible()
        # The list keeps the name, drops it, or puts it on a port of
        # the target.  Dropped by the operator's own entry, it is
        # decided.
        choose_override(page, "LAG_CORE", "__DROP__")
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "1 decision recorded — Apply to confirm"
        )
        settled = _apply_and_read(page)
        assert (settled["status"], settled["untranslated_ports"]) == ("completed", [])
        assert "LAG_CORE" in settled["port_drops"]
        expect(left).to_have_count(0)
        expect(strip).to_have_attribute("data-state", "ok")
        expect(mp.status_summary).to_contain_text("completed")

    @pytest.mark.parametrize(
        ("choice", "entry", "status", "drops"),
        [
            ("__KEEP__", "fortilink", "partial", []),
            ("__DROP__", None, "completed", ["fortilink"]),
        ],
    )
    def test_the_stock_aggregate_is_decided_on_its_own_row(
        self, page: Page, live_server_url: str,
        choice: str, entry: str | None, status: str, drops: list[str],
    ) -> None:
        """``fortilink``, left under its source name, is decided in its
        row's list and not by the strip's button.  Kept or dropped, the
        choice is sent, recorded, and asked for no more.  Kept, the job
        stays ``partial`` for the bundle that Junos knows by another
        name, and says which."""
        mp = _translate(
            page, live_server_url, "fortigate_cli", "juniper_junos",
            _FORTIGATE_WITH_AN_AGGREGATE,
        )
        _declare(page, "100E", "QFX5120-48Y")
        before = _apply_and_read(page)
        assert before["untranslated_ports"] == ["fortilink"]
        pending = page.locator(_tid("migrate-rename-plan-pending"))
        expect(pending).to_have_text("1 needs your decision")
        expect(page.locator(_tid("migrate-rename-plan-accept"))).to_have_count(0)

        choose_override(page, "fortilink", choice)
        expect(pending).to_have_text("1 decision recorded — Apply to confirm")
        with page.expect_request(
            lambda sent: sent.method == "POST" and "/migration/plan" in sent.url
        ) as sent:
            after = _apply_and_read(page)
        assert sent.value.post_data_json["port_rename_map"] == {"fortilink": entry}

        assert (after["status"], after["untranslated_ports"], after["port_drops"]) == (
            status, [], drops,
        )
        assert any(
            "the LAG fortilink is written as ae0" in line for line in after["warnings"]
        ) == (choice == "__KEEP__")
        expect(pending).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-names-left"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-decision-fortilink"))).to_have_count(0)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(mp.status_summary).to_contain_text(status)
