"""
E2E tests for the device pickers in the rename modal.

The operator says which device a config came from and which device it
is going to; Apply then pairs the two port lists by position, and the
table shows the pairing and every name it could not place.

The headline case is the one the feature was built for: a real
standalone Aruba 2930F-48G config moved onto a 2930M-48G with an SFP+
module, deployed as a one-member stack.  Same vendor on both sides, so
the name-shape translation renames nothing -- before this the ports
pane listed only the nine names its warnings quoted, and for a clean
config none at all.

The corridor tests run two committed real captures through the real
server; the stack, RouterOS, FortiGate, Catalyst and detection cases
run small configs written beside them.  Nothing is mocked.  What is
drawn and what is sent are held in
``test_migrate_device_models_drawn.py``.  The pairing itself is pinned in
``tests/unit/migration/test_run_plan_with_models.py`` and the API in
``tests/integration/test_migration_models_api.py``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.drawn import (
    alike,
    choose_override,
    contrast,
    ink,
    override_options,
    painted_background,
    painted_token,
    token_ink,
)
from tests.e2e.helpers import MigratePage

pytestmark = pytest.mark.e2e

REPO_ROOT = Path(__file__).resolve().parents[2]

#: A real standalone 2930F-48G-4SFP (JL260A): ports 1-52.
CAPTURE_2930F = (
    REPO_ROOT / "tests/fixtures/real/aruba_aoss/hpe_community_2930f_wc1607_intervlan.cfg"
).read_text(encoding="utf-8")

#: A real one-member 2930M stack: JL323A with a JL083A in bay A.
CAPTURE_2930M = (
    REPO_ROOT / "tests/fixtures/real/aruba_aoss/user_contrib_2930m_wc1611.cfg"
).read_text(encoding="utf-8")

#: What AOS-S leaves out of :data:`CAPTURE_2930F`, onto itself, for a
#: reason of its own: the manager account, which holds no password in
#: a printout made without credentials.  A job of it is ``partial``
#: for that alone, in these words, where nothing else holds it.
LEFT_OUT_THE_ACCOUNT = (
    "The target left out 1 record(s), or wrote them otherwise than the "
    "source states them, for a reason of its own; the job's warnings "
    "name each."
)


def _held_for_the_account_alone(mp: MigratePage) -> None:
    """The job on the page is ``partial`` for the account AOS-S leaves
    out of :data:`CAPTURE_2930F` and for nothing else: its banner
    holds that one sentence."""
    expect(mp.status_summary).to_contain_text("partial")
    expect(mp.banner).to_have_text("Error: " + LEFT_OUT_THE_ACCOUNT)


#: A switch numbered 2, with its type on the line that provisions it.
_CISCO_SWITCH_2 = """hostname test-sw
!
switch 2 provision c9300-24p
!
interface GigabitEthernet2/0/1
 description user
 switchport mode access
 switchport access vlan 10
!
end
"""

_ARISTA_SRC = """hostname test-sw
!
interface Ethernet1
   description user
   switchport access vlan 10
!
end
"""

_ARISTA_7060 = """! Command: show running-config
! device: test-sw (DCS-7060CX-32S, EOS-4.23.1F)
!
hostname test-sw
!
interface Ethernet1/1
   description user
   switchport access vlan 10
!
interface Ethernet33
   description uplink
!
end
"""

_JUNOS_SRC = """set system host-name test-sw
set interfaces ge-0/0/1 description user
set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members v10
set vlans v10 vlan-id 10
"""

_CISCO_SRC = """hostname test-sw
!
interface GigabitEthernet1/0/1
 description user
 switchport mode access
 switchport access vlan 10
!
interface GigabitEthernet1/0/2
 description user
 switchport mode access
 switchport access vlan 10
!
end
"""

#: Nothing here for any pane but one hardware port: no VLAN, no user,
#: no SNMP, no rename (same vendor) and no warning.
_AOSS_ONE_PORT = (
    "; JL260A Configuration Editor; Created on release #WC.16.07.0002\n"
    'hostname "sw"\n'
    "interface 7\n"
    '   name "printer"\n'
    "   exit\n"
)

_JL322A_TOP = (
    "; JL322A Configuration Editor; Created on release #WC.16.07.0003\n"
    'hostname "sw"\n'
    "module 1 type jl322a\n"
)
_STACK_BANNER = "; hpStack_WC Configuration Editor; Created on release #WC.16.07.0003\n"

#: Uses the module's ports and has no ``flexible-module`` line.
_AOSS_2930M_NO_MODULE_LINE = _JL322A_TOP + "vlan 1\n   untagged 1-48,A1-A4\n   exit\n"

#: Ten ranges of stack-style names a switch that stands alone does not have.
_AOSS_2930M_MANY_MISSING = (
    _JL322A_TOP
    + "vlan 1\n   untagged 1-48,"
    + ",".join(f"{member}/1-{member}/48" for member in range(1, 11))
    + "\n   exit\n"
)

#: A VLAN, so the modal has something to open for, and no port anywhere.
#: A 2930F: it has no module bay, so nothing else turns the note amber.
_AOSS_NO_PORT_NAMED = (
    "; JL260A Configuration Editor; Created on release #WC.16.07.0002\n"
    'hostname "sw"\n'
    "module 1 type jl260a\n"
    'vlan 10\n   name "users"\n   exit\n'
)

_AOSS_STACK_ONE_LINE_UNREAD = (
    _STACK_BANNER
    + 'stacking\n   member 1 type "JL322A"\n   member 2 type "JL322A-B21"\n   exit\n'
    + "vlan 1\n   untagged 1/1-1/48\n   exit\n"
)

_AOSS_TWO_FAMILIES = (
    _STACK_BANNER
    + 'stacking\n   member 1 type "JL322A"\n   member 2 type "JL260A"\n   exit\n'
    + "vlan 1\n   untagged 1/1-1/48\n   exit\n"
)

_AOSS_UNKNOWN_PART = (
    "; ZZ999A Configuration Editor; Created on release #WC.16.07.0003\n"
    'hostname "sw"\n'
    "module 1 type zz999a\n"
    "vlan 1\n   untagged 1-24\n   exit\n"
)

SOURCE_2930F_48G = "fam:2930F:2930F-48G-4SFP"
TARGET_2930M_48G = "fam:2930M:2930M-48G-PoEP"
TARGET_2930M_24G = "fam:2930M:2930M-24G"


def _tid(name: str) -> str:
    return f'[data-testid="{name}"]'


def _translate(page: Page, base: str, source: str, target: str, raw: str) -> MigratePage:
    mp = MigratePage(page)
    page.goto(base + "/migrate")
    mp.source_select.wait_for(state="visible", timeout=5_000)
    mp.pick_source(source)
    mp.pick_target(target)
    mp.fill_raw(raw)
    mp.submit_and_wait()
    return mp


@pytest.fixture()
def aoss_2930f(page: Page, live_server_url: str) -> MigratePage:
    """A 2930F config translated AOS-S to AOS-S, modal open."""
    mp = _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930F)
    page.locator(_tid("migrate-rename-open-btn")).click()
    expect(page.locator(_tid("migrate-rename-modal"))).to_be_visible()
    return mp


def _open(page: Page, base: str, raw: str) -> MigratePage:
    """*raw* translated AOS-S to AOS-S, modal open."""
    mp = _translate(page, base, "aruba_aoss", "aruba_aoss", raw)
    page.locator(_tid("migrate-rename-open-btn")).click()
    expect(page.locator(_tid("migrate-rename-modal"))).to_be_visible()
    expect(_source_note(page)).to_be_visible()
    return mp


def _source_note(page: Page):
    return page.locator(_tid("migrate-device-source-note"))


def _target_note(page: Page):
    return page.locator(_tid("migrate-device-target-note"))


def _plan(page: Page):
    return page.locator(_tid("migrate-rename-plan"))


def _dropped(page: Page, port: str) -> bool:
    """Whether *port*'s row is DRAWN as dropped: its name faint, with
    a line through it.  The class that asks for that is not the
    drawing -- with the rule behind it gone, the class is still
    there.  (A line through a name is not a tint that stacks: what is
    computed for it is what is drawn.)"""
    name = page.locator(_tid("migrate-rename-source-" + port))
    struck = name.evaluate("el => getComputedStyle(el).textDecorationLine") == "line-through"
    return struck and ink(name) == token_ink(page, "--text-faint")


def _pick_target(page: Page, value: str, bay_a: str | None = None) -> None:
    page.locator(_tid("migrate-rename-target-model-select")).select_option(value=value)
    expect(_target_note(page)).to_be_visible()
    if bay_a is not None:
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value=bay_a)


def _apply_request(page: Page) -> dict:
    """Click Apply; return the body of the plan request it sent,
    without waiting for an answer the caller wants to read itself."""
    with page.expect_request("**/api/v1/migration/plan") as request:
        page.locator(_tid("migrate-rename-apply-btn")).click()
    return json.loads(request.value.post_data or "{}")


def _apply(page: Page) -> dict:
    """Click Apply; return the body of the plan request it sent."""
    with (
        page.expect_request("**/api/v1/migration/plan") as request,
        page.expect_response("**/api/v1/migration/plan"),
    ):
        page.locator(_tid("migrate-rename-apply-btn")).click()
    return json.loads(request.value.post_data or "{}")


# ---------------------------------------------------------------------------
# Without any device: a same-vendor translation is no longer a dead end
# ---------------------------------------------------------------------------


class TestSameVendorTranslationHasRows:
    def test_the_modal_opens_and_lists_the_ports_the_config_uses(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """AOS-S to AOS-S renames no port, and the table used to say
        "No port names recognised".  Every port the config uses now has
        a row, shown as unchanged."""
        expect(page.locator(_tid("migrate-rename-table-empty"))).to_be_hidden()
        row = page.locator(_tid("migrate-rename-row-49"))
        expect(row).to_be_visible()
        expect(row).to_contain_text("(unchanged)")
        expect(page.locator(_tid("migrate-rename-row-1"))).to_be_visible()


    def test_a_config_with_nothing_but_a_port_still_opens_the_modal(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The button used to need a rename, a warning, a VLAN, a
        user or a community.  A port the config uses is enough: it
        is exactly the config whose devices are worth declaring."""
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", _AOSS_ONE_PORT)
        button = page.locator(_tid("migrate-rename-open-btn"))
        expect(button).to_be_visible()
        button.click()
        expect(page.locator(_tid("migrate-rename-row-7"))).to_contain_text("(unchanged)")
        expect(page.locator(_tid("migrate-rename-rail-ports-count"))).to_have_text("1")
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            SOURCE_2930F_48G
        )


# ---------------------------------------------------------------------------
# The source device is read from the config
# ---------------------------------------------------------------------------


class TestSourceDeviceIsReadFromTheConfig:
    def test_the_picker_is_filled_and_says_where_from(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        select = page.locator(_tid("migrate-device-source-model-select"))
        expect(select).to_have_value(SOURCE_2930F_48G)
        expect(page.locator(_tid("migrate-device-source-mode-select"))).to_have_value("standalone")
        note = _source_note(page)
        expect(note).to_be_visible()
        expect(note).to_contain_text("JL260A")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_have_text(
            re.compile(r"^52 ports: 1 . 52$")
        )
        # The committed capture IS this model: its names are proven.
        expect(note).to_have_attribute("data-evidence", "capture")
        lines = page.locator(_tid("migrate-device-source-note-read-from"))
        expect(lines).to_contain_text("Read from the config")
        lines.locator("summary").click()
        expect(lines).to_contain_text("; JL260A Configuration Editor")

    def test_a_module_the_config_does_not_state_is_said(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A 2930M that uses ``A1``-``A4`` and has no ``flexible-module``
        line: the device is read with an empty bay, and the modal says
        four names do not fit it."""
        _open(page, live_server_url, _AOSS_2930M_NO_MODULE_LINE)
        said = page.locator(_tid("migrate-device-source-note-inconsistent"))
        expect(said).to_have_text(
            "4 port names the config uses are not on this device: A1, A2, A3, A4"
        )
        expect(_source_note(page)).to_have_class(re.compile(r"\bnotice-warn\b"))

    def test_more_missing_names_than_the_server_lists_are_still_counted(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The server caps the list it sends and counts them all; the
        modal shows the count, not the length of the list."""
        _open(page, live_server_url, _AOSS_2930M_MANY_MISSING)
        said = page.locator(_tid("migrate-device-source-note-inconsistent"))
        expect(said).to_contain_text("480 port names the config uses are not on this device: ")
        expect(said).to_contain_text(" …")

    def test_a_config_that_names_no_port_is_not_shown_as_checked(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The device is stated and nothing could be checked against
        it.  That is said, in amber: it is not a pass."""
        _open(page, live_server_url, _AOSS_NO_PORT_NAMED)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            SOURCE_2930F_48G
        )
        expect(page.locator(_tid("migrate-device-source-note-inconsistent"))).to_have_count(0)
        expect(_source_note(page)).to_contain_text("The config names no port")
        expect(_source_note(page)).to_have_class(re.compile(r"\bnotice-warn\b"))

    def test_a_member_line_that_could_not_be_read_is_said(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A stack of two whose second member carries an order suffix
        the detector does not read comes back as a stack of one -- and
        says a line was left out."""
        _open(page, live_server_url, _AOSS_STACK_ONE_LINE_UNREAD)
        expect(_source_note(page)).to_contain_text("1 line(s) of the stanza begin")
        expect(_source_note(page)).to_contain_text("could not be read as a member")

    def test_when_nothing_is_proposed_the_reason_is_shown(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Two families in one stanza: no device is proposed, and the
        line starts with the reason.  The detector's own remarks
        follow it."""
        _open(page, live_server_url, _AOSS_TWO_FAMILIES)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        expect(page.locator(_tid("migrate-device-source-note-detect-note-0"))).to_contain_text(
            "The members belong to different model families"
        )
        expect(page.locator(_tid("migrate-device-source-note-detect-note-1"))).to_contain_text(
            "A member line shows what the stack is provisioned for"
        )

    def test_a_part_no_family_describes_is_named(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Nothing is proposed, so the server's notes are shown, the
        reason first -- it names the part and says what can be done."""
        _open(page, live_server_url, _AOSS_UNKNOWN_PART)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value("")
        expect(page.locator(_tid("migrate-device-source-note-detect-note-0"))).to_contain_text(
            "No model family describes ZZ999A"
        )
        expect(page.locator(_tid("migrate-device-source-note-detect-note-0"))).to_contain_text(
            "A target profile for that device can be declared instead"
        )

    def test_a_standalone_device_has_no_member_number(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-member-0-id"))).to_have_count(0)
        expect(page.locator(_tid("migrate-device-source-add-member"))).to_be_hidden()

    def test_with_no_target_the_strip_asks_for_one(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_contain_text(
            "Choose the target device"
        )

    def test_a_stack_capture_is_read_with_its_member_and_module(
        self, page: Page, live_server_url: str,
    ) -> None:
        """``member 1 type "JL323A"`` and ``member 1 flexible-module A
        type JL083A`` are lines of the config, and are quoted."""
        _translate(page, live_server_url, "aruba_aoss", "aruba_aoss", CAPTURE_2930M)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            "fam:2930M:2930M-40G-8SR-PoEP"
        )
        expect(page.locator(_tid("migrate-device-source-mode-select"))).to_have_value("stacked")
        expect(page.locator(_tid("migrate-device-source-member-0-id"))).to_have_value("1")
        expect(page.locator(_tid("migrate-device-source-member-0-bay-A"))).to_have_value("JL083A")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("1/A4")
        # What a provisioning line does and does not prove is said.
        expect(_source_note(page)).to_contain_text("does not show that a module is fitted")

    def test_choosing_another_model_offers_the_detected_one_back(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        select = page.locator(_tid("migrate-device-source-model-select"))
        select.select_option(value="fam:2930F:2930F-24G-4SFP")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("28 ports")
        expect(page.locator(_tid("migrate-device-source-note-config-says"))).to_contain_text("JL260A")
        page.locator(_tid("migrate-device-source-use-detected")).click()
        expect(select).to_have_value(SOURCE_2930F_48G)
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("52 ports")

    def test_a_vendor_with_no_detector_says_so(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A Junos config does not state its device's model: the
        picker stays empty, lists that vendor's families and profiles,
        and says why."""
        _translate(page, live_server_url, "juniper_junos", "aruba_aoss", _JUNOS_SRC)
        page.locator(_tid("migrate-rename-open-btn")).click()
        select = page.locator(_tid("migrate-device-source-model-select"))
        expect(select).to_have_value("")
        expect(select).to_be_enabled()
        # The whole reason: it names the codec the config was asked
        # about as, and that is the SOURCE's.
        expect(page.locator(_tid("migrate-device-source-note-detect-note-0"))).to_have_text(
            "A juniper_junos configuration does not state the model of its device, "
            "so no device is read from it; declare the device yourself."
        )
        values = select.locator("option").evaluate_all("els => els.map(e => e.value)")
        assert "profile:EX4300-48T" in values
        # A family offers its models to be chosen by hand.
        assert "fam:EX4300:EX4300-48T" in values
        assert "fam:QFX5120-48Y:QFX5120-48Y" in values

    def test_a_catalyst_is_read_from_its_provision_line(
        self, page: Page, live_server_url: str,
    ) -> None:
        """``switch 2 provision c9300-24p``: the model, the stack mode
        and the switch number are filled in, and the line is quoted."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_SWITCH_2)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            "fam:C9300:C9300-24P"
        )
        expect(page.locator(_tid("migrate-device-source-mode-select"))).to_have_value("stack")
        expect(page.locator(_tid("migrate-device-source-member-0-id"))).to_have_value("2")
        expect(_source_note(page)).to_contain_text("no switch is proposed with one fitted")
        lines = page.locator(_tid("migrate-device-source-note-read-from"))
        lines.locator("summary").click()
        expect(lines).to_contain_text("switch 2 provision c9300-24p")

    def test_an_arista_is_read_from_its_device_line(
        self, page: Page, live_server_url: str,
    ) -> None:
        """``! device: test-sw (DCS-7060CX-32S, EOS-4.23.1F)``: the model
        and its one mode are filled in, and the line is quoted without
        the switch's host name."""
        _translate(page, live_server_url, "arista_eos", "aruba_aoss", _ARISTA_7060)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            "fam:7060X:DCS-7060CX-32S"
        )
        expect(page.locator(_tid("migrate-device-source-mode-select"))).to_have_value("standalone")
        expect(page.locator(_tid("migrate-device-source-note-detect-note-0"))).to_contain_text(
            "The `! device:` line is a comment"
        )
        lines = page.locator(_tid("migrate-device-source-note-read-from"))
        lines.locator("summary").click()
        expect(lines).to_contain_text("! device: \u2026 (DCS-7060CX-32S, EOS-4.23.1F)")
        expect(lines).not_to_contain_text("test-sw")

    def test_a_mikrotik_is_read_from_its_model_line(
        self, page: Page, live_server_url: str,
    ) -> None:
        """``# model = CRS310-8G+2S+``: the model and its one mode are
        filled in, the line is quoted without the serial number beside
        it, and the port the export renamed is not called missing."""
        _translate(page, live_server_url, "mikrotik_routeros", "aruba_aoss", _ROUTEROS_EXPORT)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            "fam:CRS3xx:CRS310-8G+2S+"
        )
        expect(page.locator(_tid("migrate-device-source-mode-select"))).to_have_value("standalone")
        expect(page.locator(_tid("migrate-device-source-note-detect-note-0"))).to_contain_text(
            "The `# model =` line is a comment"
        )
        lines = page.locator(_tid("migrate-device-source-note-read-from"))
        lines.locator("summary").click()
        expect(lines).to_contain_text("# model = CRS310-8G+2S+")
        expect(_source_note(page)).not_to_contain_text("FAKE")
        expect(page.locator(_tid("migrate-device-source-note-inconsistent"))).to_have_count(0)

    def test_an_arista_config_that_states_no_switch_says_so(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A paste with no ``! device:`` line: the picker stays empty,
        lists the Arista families and profiles, and says why."""
        _translate(page, live_server_url, "arista_eos", "aruba_aoss", _ARISTA_SRC)
        page.locator(_tid("migrate-rename-open-btn")).click()
        select = page.locator(_tid("migrate-device-source-model-select"))
        expect(select).to_have_value("")
        expect(page.locator(_tid("migrate-device-source-note-detect-note-0"))).to_have_text(
            "The config does not say which device it came from; declare the "
            "device yourself."
        )
        values = select.locator("option").evaluate_all("els => els.map(e => e.value)")
        assert "profile:DCS-7050SX-64" in values
        assert "fam:7050X:DCS-7050SX-64" in values

    def test_a_cisco_config_that_states_no_switch_says_so(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A paste with no ``switch N provision`` line: the picker
        stays empty, lists the Catalyst families and profiles, and
        says why."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_SRC)
        page.locator(_tid("migrate-rename-open-btn")).click()
        select = page.locator(_tid("migrate-device-source-model-select"))
        expect(select).to_have_value("")
        expect(page.locator(_tid("migrate-device-source-note-detect-note-0"))).to_have_text(
            "The config does not say which device it came from; declare the "
            "device yourself."
        )
        values = select.locator("option").evaluate_all("els => els.map(e => e.value)")
        assert "profile:C9300-48P" in values
        assert "fam:C9300:C9300-48P" in values


# ---------------------------------------------------------------------------
# The corridor the feature was built for
# ---------------------------------------------------------------------------


class TestStandalone2930FOntoStacked2930M:
    def test_a_family_model_brings_its_mode_and_bay(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        _pick_target(page, TARGET_2930M_48G)
        expect(page.locator(_tid("migrate-device-target-mode-select"))).to_have_value("stacked")
        expect(page.locator(_tid("migrate-device-target-member-0-id"))).to_have_value("1")
        # The profile module select belongs to flat profiles.
        expect(page.locator(_tid("migrate-rename-target-module-select"))).to_be_hidden()
        # A bay nobody stated is said, in amber: it is counted as empty.
        note = _target_note(page)
        expect(page.locator(_tid("migrate-device-target-note-unstated"))).to_contain_text("bay A")
        expect(note).to_have_class(re.compile(r"\bnotice-warn\b"))
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("48 ports")
        page.locator(_tid("migrate-device-target-member-0-bay-A")).select_option(value="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^52 ports: 1/1 . 1/A4$")
        )
        expect(note).not_to_have_class(re.compile(r"\bnotice-warn\b"))
        expect(note).to_have_attribute("data-evidence", "vendor-doc")
        expect(_plan(page)).to_have_attribute("data-state", "ready")

    def test_a_port_paired_with_a_port_of_the_same_name_is_shown_as_paired(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The same model on both sides: every port is paired with its
        namesake.  A row shows that name as its target -- not a note
        that nothing was mapped."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, SOURCE_2930F_48G)
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("52 paired")
        row = page.locator(_tid("migrate-rename-row-49"))
        expect(row).to_have_attribute("data-plan-state", "paired")
        expect(page.locator(_tid("migrate-rename-auto-49"))).to_have_text("49")
        expect(page.locator(_tid("migrate-rename-auto-1"))).to_have_text("1")
        # No paired row says nothing was mapped.  (A row for a name the
        # translator left as it was -- a VLAN interface, a LAG -- still
        # may: that is what the note is for.)
        expect(
            page.locator(
                '[data-testid^="migrate-rename-row-"][data-plan-state="paired"]'
            ).get_by_text("needs override")
        ).to_have_count(0)

    def test_apply_pairs_every_port_by_position(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        body = _apply(page)
        assert body["source_deployment"] == {
            "mode": "standalone",
            "members": [{"model": "2930F-48G-4SFP", "modules": {}}],
        }
        assert body["target_deployment"] == {
            "mode": "stacked",
            "members": [{"model": "2930M-48G-PoEP", "id": 1, "modules": {"A": "JL083A"}}],
        }
        assert "target_profile" not in body and "source_profile" not in body

        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("52 paired")
        # The built-in uplinks land on the module's ports, by position.
        row = page.locator(_tid("migrate-rename-row-49"))
        expect(row).to_have_attribute("data-plan-state", "paired")
        expect(page.locator(_tid("migrate-rename-auto-49"))).to_have_text("1/A1")
        expect(page.locator(_tid("migrate-rename-why-49"))).to_have_text("uplink 1")
        expect(page.locator(_tid("migrate-rename-why-1"))).to_have_text("access 1")
        expect(aoss_2930f.output).to_contain_text("untagged 1/48,1/A1-1/A4")
        _held_for_the_account_alone(aoss_2930f)
        # The per-kind count banner gives way to the plan, which names
        # the ports instead of counting them by the shape of a name.
        expect(page.locator(_tid("migrate-rename-fitcheck"))).to_be_hidden()

    def test_an_override_picks_among_the_targets_ports_of_the_same_role(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        # A list's target ports are made when the list is first used:
        # until then it holds the choices that are not ports.
        override = page.locator(_tid("migrate-rename-override-49"))
        unused = override.locator("option").evaluate_all("els => els.map(e => e.value)")
        assert unused == ["", "__DROP__"]
        values = [value for value, _text in override_options(page, "49")]
        assert [v for v in values if "/" in v] == ["1/A1", "1/A2", "1/A3", "1/A4"]
        access_values = [value for value, _text in override_options(page, "1")]
        assert "1/48" in access_values and "1/A1" not in access_values
        # A press fills it as a key does: the mouse reaches the same list.
        pressed = page.locator(_tid("migrate-rename-override-50"))
        pressed.dispatch_event("pointerdown")
        assert "1/A2" in pressed.locator("option").evaluate_all("els => els.map(e => e.value)")
        # A choice is kept across the redraw it causes, and the list
        # that made it still has the focus.
        choose_override(page, "49", "1/A2")
        expect(override).to_have_value("1/A2")
        expect(override).to_be_focused()
        # A row that was never touched shows its choice without its list.
        untouched = page.locator(_tid("migrate-rename-override-51"))
        assert untouched.locator("option").evaluate_all("els => els.map(e => e.value)") == [
            "", "__DROP__",
        ]


# ---------------------------------------------------------------------------
# A Nexus with an uplink module: its bay is numbered, not lettered
# ---------------------------------------------------------------------------

TARGET_9396PX = "fam:9300:N9K-C9396PX"


class TestANexusWithItsUplinkModule:
    """A first-generation Nexus 9396PX: 48 ports of its own, module 1,
    and an uplink module in a bay that is module 2."""

    def test_the_2930fs_uplinks_land_on_module_2(
        self, page: Page, live_server_url: str,
    ) -> None:
        mp = _translate(page, live_server_url, "aruba_aoss", "cisco_nxos", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        # NX-OS has model families and no flat profile: the vendor is
        # chosen from the families.
        expect(page.locator(_tid("migrate-rename-target-vendor-select"))).to_have_value(
            "cisco_nxos"
        )
        _pick_target(page, TARGET_9396PX)
        expect(page.locator(_tid("migrate-device-target-mode-select"))).to_have_value("standalone")
        expect(page.locator(_tid("migrate-device-target-member-0-id"))).to_have_count(0)
        # A bay nobody stated is said: it is counted as empty.
        expect(page.locator(_tid("migrate-device-target-note-unstated"))).to_contain_text("bay 2")
        page.locator(_tid("migrate-device-target-member-0-bay-2")).select_option(value="N9K-M12PQ")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^61 ports: Ethernet1/1 . mgmt0$")
        )
        body = _apply(page)
        assert body["target_deployment"] == {
            "mode": "standalone",
            "members": [{"model": "N9K-C9396PX", "modules": {"2": "N9K-M12PQ"}}],
        }
        expect(page.locator(_tid("migrate-rename-auto-1"))).to_have_text("Ethernet1/1")
        expect(page.locator(_tid("migrate-rename-auto-48"))).to_have_text("Ethernet1/48")
        expect(page.locator(_tid("migrate-rename-auto-49"))).to_have_text("Ethernet2/1")
        expect(page.locator(_tid("migrate-rename-why-49"))).to_have_text("uplink 1")
        expect(page.locator(_tid("migrate-rename-auto-52"))).to_have_text("Ethernet2/4")
        expect(mp.output).to_contain_text("interface Ethernet2/4")


# ---------------------------------------------------------------------------
# Ports with no place on the target
# ---------------------------------------------------------------------------


class TestPortsWithNoPlace:
    def test_they_are_listed_and_need_a_decision(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The module bay left empty: the four uplinks have nowhere to
        go.  They are dropped, each has a row that says so, and the job
        is not a clean success until the operator has decided."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("48 paired")
        expect(page.locator(_tid("migrate-rename-plan-unplaced"))).to_contain_text("4 with no place")
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_contain_text("4 need your decision")
        row = page.locator(_tid("migrate-rename-row-49"))
        expect(row).to_have_class(re.compile(r"\bneeds-decision\b"))
        expect(page.locator(_tid("migrate-rename-plan-state-49"))).to_have_text(
            re.compile(r"^no uplink port left on the target . dropped$")
        )
        expect(page.locator(_tid("migrate-rename-decision-49"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-section-decisions-physical"))).to_contain_text(
            "4 need a decision"
        )
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text(
            "4 port names still need your decision"
        )
        expect(aoss_2930f.status_summary).to_contain_text("partial")
        # What the mapping reported is listed, in the server's words.
        expect(page.locator(_tid("migrate-rename-plan-report"))).to_contain_text(
            "4 source uplink port(s) have no uplink port left on the target"
        )

    def test_accepting_what_is_shown_settles_the_job(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        page.locator(_tid("migrate-rename-plan-accept")).click()
        expect(page.locator(_tid("migrate-rename-status"))).to_contain_text("4 decisions recorded")
        expect(page.locator(_tid("migrate-rename-row-49"))).not_to_have_class(
            re.compile(r"\bneeds-decision\b")
        )
        # Recorded in the modal is not sent: the job on the page is
        # still the one that needs them, and the strip is still amber.
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "4 decisions recorded — Apply to confirm"
        )
        assert alike(
            painted_background(_plan(page)),
            painted_token(page, "#mig-rename-modal-top", "--badge-partial-bg"),
        )
        expect(aoss_2930f.status_summary).to_contain_text("partial")
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_focused()
        body = _apply(page)
        assert body["port_rename_map"] == {
            "49": None, "50": None, "51": None, "52": None,
        }
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-accept"))).to_have_count(0)
        _held_for_the_account_alone(aoss_2930f)

    def test_an_unplaced_port_can_be_given_any_port_of_the_target(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A port with no place among its own kind is offered the
        target's other ports too.  Giving it one another port holds is
        caught before Apply, as any collision is."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        values = [value for value, _text in override_options(page, "49")]
        assert "1/48" in values and "__DROP__" in values
        choose_override(page, "49", "1/48")
        expect(page.locator(_tid("migrate-rename-row-49"))).to_have_class(
            re.compile(r"\bhas-collision\b")
        )
        # And is painted as one: the class stays when its rule is gone.
        name = page.locator(_tid("migrate-rename-source-49"))
        red = painted_token(page, "#mig-rename-table-pane", "--badge-failed-bg")
        assert alike(painted_background(name), red)
        # Held, and it says why -- beside the button and in its title.
        button = page.locator(_tid("migrate-rename-apply-btn"))
        expect(button).to_be_disabled()
        why = page.locator(_tid("migrate-rename-apply-why"))
        expect(why).to_be_visible()
        expect(why).to_have_text(
            "Apply is held: two rows end on one target name (1/48) — "
            "give one another target, or drop it."
        )
        expect(button).to_have_attribute("title", re.compile(r"^Apply is held: two rows end on"))
        # Undone, it is available again and says nothing.
        choose_override(page, "49", "")
        assert not alike(painted_background(page.locator(_tid("migrate-rename-source-49"))), red)
        expect(button).to_be_enabled()
        expect(why).to_be_hidden()
        expect(button).to_have_attribute("title", "")

    def test_a_dropped_port_does_not_hold_its_old_name(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """48 ports onto a 24-port switch of the same series, both
        standalone, so both number their ports alike: the uplinks
        ``49``-``52`` land on ``25``-``28``, the names of four access
        ports that were dropped.  A dropped port reaches no target,
        so that is no collision and Apply stays available."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, "fam:2930F:2930F-24G-4SFP")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^28 ports: 1 . 28$")
        )
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("28 paired")
        row = page.locator(_tid("migrate-rename-row-49"))
        expect(page.locator(_tid("migrate-rename-auto-49"))).to_have_text("25")
        expect(row).not_to_have_class(re.compile(r"\bhas-collision\b"))
        expect(page.locator(_tid("migrate-rename-row-25"))).to_have_class(
            re.compile(r"\bhas-drop\b")
        )
        assert _dropped(page, "25") and not _dropped(page, "49")
        expect(page.locator(_tid("migrate-rename-apply-btn"))).to_be_enabled()
        # Two rules make that true -- the table's and the summary's --
        # and the summary's is the one that holds the button.
        expect(page.locator(_tid("migrate-rename-summary"))).not_to_contain_text("collision")
        expect(page.locator(_tid("migrate-rename-apply-why"))).to_be_hidden()

    def test_a_smaller_switch_leaves_access_ports_behind_too(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_24G, bay_a="JL083A")
        _apply(page)
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("28 paired")
        expect(page.locator(_tid("migrate-rename-plan-unplaced"))).to_contain_text("24 with no place")
        expect(page.locator(_tid("migrate-rename-plan-state-25"))).to_contain_text(
            "no access port left on the target"
        )
        # The uplinks still found their place, on the module.
        expect(page.locator(_tid("migrate-rename-auto-49"))).to_have_text("1/A1")


# ---------------------------------------------------------------------------
# Stack members
# ---------------------------------------------------------------------------


class TestStackMembers:
    def test_a_member_is_added_and_removed(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        page.locator(_tid("migrate-device-target-add-member")).click()
        # A copy of the first member, with the next free member number.
        expect(page.locator(_tid("migrate-device-target-member-1-id"))).to_have_value("2")
        expect(page.locator(_tid("migrate-device-target-member-1-model"))).to_have_value(
            "2930M-48G-PoEP"
        )
        expect(page.locator(_tid("migrate-device-target-member-1-bay-A"))).to_have_value("JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^104 ports: 1/1 . 2/A4$")
        )
        page.locator(_tid("migrate-device-target-member-1-remove")).click()
        expect(page.locator(_tid("migrate-device-target-member-1"))).to_have_count(0)
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")

    def test_a_free_port_of_the_second_member_is_offered_and_marked(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        page.locator(_tid("migrate-device-target-add-member")).click()
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("104 ports")
        body = _apply(page)
        assert [m["id"] for m in body["target_deployment"]["members"]] == [1, 2]
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        texts = [text for _value, text in override_options(page, "52")]
        assert any(t.startswith("2/A1") and "(free)" in t for t in texts), texts
        assert not any(t.startswith("1/A1") and "(free)" in t for t in texts), texts
        choose_override(page, "52", "2/A1")
        _apply(page)
        expect(aoss_2930f.output).to_contain_text("2/A1")
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        # The strip says what happened: 51 ports stand where they were
        # paired, and one is where the operator sent it.
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("51 paired")
        expect(page.locator(_tid("migrate-rename-plan-your-moves"))).to_have_text(
            "1 paired port sent elsewhere by your own entries"
        )
        expect(page.locator(_tid("migrate-rename-why-52"))).to_contain_text(
            "sent to 2/A1 by your own entry"
        )

    def test_a_member_number_outside_the_stack_is_refused_in_words(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        before = aoss_2930f.output.inner_text()
        member = page.locator(_tid("migrate-device-target-member-0-id"))
        member.fill("11")
        member.dispatch_event("change")
        error = page.locator(_tid("migrate-device-target-note-error"))
        expect(error).to_be_visible()
        expect(error).to_contain_text("member id 11 is outside 1-10")
        expect(_target_note(page)).to_have_class(re.compile(r"\bnotice-block\b"))
        expect(_target_note(page)).to_have_attribute("data-state", "invalid")
        # The strip says what Apply will do, in red.
        hint = page.locator(_tid("migrate-rename-plan-hint"))
        expect(hint).to_contain_text("A device declaration is not valid")
        expect(hint).to_contain_text("the server will refuse it")
        expect(_plan(page)).to_have_attribute("data-state", "invalid")
        assert alike(
            painted_background(_plan(page)),
            painted_token(page, "#mig-rename-modal-top", "--badge-failed-bg"),
        )
        # The declaration IS sent.  Left out, the server would translate
        # by name shape and the toast would say the rename was applied:
        # the pairing on screen gone from the output, reported as success.
        with page.expect_response("**/api/v1/migration/plan") as answer:
            body = _apply_request(page)
        assert body["target_deployment"]["members"][0]["id"] == 11
        assert "source_deployment" in body
        assert answer.value.status == 422
        toast = page.locator(_tid("toast"))
        expect(toast).to_have_class(re.compile(r"\btoast-error\b"))
        expect(toast).to_contain_text("Request rejected")
        expect(toast).to_contain_text("member id 11 is outside 1-10")
        # And in the footer, where it stays when the toast is gone.
        status = page.locator(_tid("migrate-rename-status"))
        expect(status).to_contain_text("Not applied — the server refused the request: ")
        expect(status).to_contain_text("member id 11 is outside 1-10")
        # Nothing was applied: the output is what it was.
        assert aoss_2930f.output.inner_text() == before
        # Put right, the error is gone and the device is as declared.
        member.fill("2")
        member.dispatch_event("change")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^52 ports: 2/1 . 2/A4$")
        )
        expect(error).to_have_count(0)
        expect(_target_note(page)).not_to_have_class(re.compile(r"\bnotice-block\b"))
        assert _apply(page)["target_deployment"]["members"][0]["id"] == 2
        expect(aoss_2930f.output).to_contain_text("2/A1")

    def test_standing_alone_takes_the_member_number_away(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        page.locator(_tid("migrate-device-target-mode-select")).select_option(value="standalone")
        expect(page.locator(_tid("migrate-device-target-member-0-id"))).to_have_count(0)
        expect(page.locator(_tid("migrate-device-target-add-member"))).to_be_hidden()
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^52 ports: 1 . A4$")
        )


# ---------------------------------------------------------------------------
# A stack on both sides
# ---------------------------------------------------------------------------

#: Two 2930F-48G-4SFP as one VSF fabric; ``{m}`` is the number of the
#: second member.  Not a capture: no committed capture names a port of
#: a second member.  The port names are the ones the family's VSF mode
#: gives, the ``vsf`` stanza is the nested form of HPE's guide with
#: placeholder addresses, and ports 51-52 of each member are the
#: fabric's own links.  The two members carry different VLANs.
_VSF_FABRIC_OF = """; hpStack_WC Configuration Editor; Created on release #WC.16.07.0002
hostname "fabric"
vsf
   enable domain 1
   member 1
      type "JL260A" mac-address aabbcc-000001
      priority 200
      link 1 1/51-1/52
      exit
   member {m}
      type "JL260A" mac-address aabbcc-00000{m}
      link 1 {m}/51-{m}/52
      exit
   port-speed 1g
   exit
trunk 1/49,{m}/49 trk1 lacp
interface 1/1
   name "desk-a"
   exit
interface {m}/1
   name "desk-b"
   exit
vlan 1
   name "DEFAULT_VLAN"
   no untagged 1/1-1/10,{m}/1-{m}/30
   untagged 1/11-1/48,1/50,{m}/31-{m}/48,{m}/50
   tagged Trk1
   exit
vlan 10
   name "users"
   untagged 1/1-1/10,{m}/1-{m}/4
   tagged Trk1,{m}/50
   exit
vlan 20
   name "voice"
   untagged {m}/5-{m}/30
   tagged Trk1,1/50
   exit
"""


def _open_fabric(page: Page, base: str, second: int = 2) -> MigratePage:
    """The fabric translated AOS-S to AOS-S, modal open, source read."""
    mp = _translate(page, base, "aruba_aoss", "aruba_aoss", _VSF_FABRIC_OF.format(m=second))
    page.locator(_tid("migrate-rename-open-btn")).click()
    expect(_source_note(page)).to_be_visible()
    return mp


def _pick_a_two_member_stack(page: Page) -> None:
    _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
    page.locator(_tid("migrate-device-target-add-member")).click()
    expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
        re.compile(r"^104 ports: 1/1 . 2/A4$")
    )


class TestAStackOnBothSides:
    """A two-member VSF fabric as the source and a two-member 2930M
    stack as the target.  The members pair row by row, in the order
    the two pickers list them."""

    def test_the_fabric_is_read_from_the_config_member_by_member(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Each ``member N`` block of the ``vsf`` stanza is a row of
        the source picker, with the number the config gives it."""
        _open_fabric(page, live_server_url, second=3)
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            SOURCE_2930F_48G
        )
        expect(page.locator(_tid("migrate-device-source-mode-select"))).to_have_value("vsf")
        expect(page.locator(_tid("migrate-device-source-member-0-id"))).to_have_value("1")
        expect(page.locator(_tid("migrate-device-source-member-1-id"))).to_have_value("3")
        expect(page.locator(_tid("migrate-device-source-member-1-model"))).to_have_value(
            "2930F-48G-4SFP"
        )
        expect(page.locator(_tid("migrate-device-source-member-2"))).to_have_count(0)
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_have_text(
            re.compile(r"^104 ports: 1/1 . 3/52$")
        )

    def test_two_stacks_pair_member_by_member(
        self, page: Page, live_server_url: str,
    ) -> None:
        mp = _open_fabric(page, live_server_url)
        _pick_a_two_member_stack(page)
        body = _apply(page)
        assert body["source_deployment"]["mode"] == "vsf"
        assert [(m["model"], m["id"]) for m in body["source_deployment"]["members"]] == [
            ("2930F-48G-4SFP", 1), ("2930F-48G-4SFP", 2),
        ]
        assert [(m["id"], m["modules"]) for m in body["target_deployment"]["members"]] == [
            (1, {"A": "JL083A"}), (2, {"A": "JL083A"}),
        ]
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        # 104 ports, less the four the fabric uses as its own links.
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("100 paired")
        # The member numbers agree, so there is nothing to say of them.
        expect(page.locator(_tid("migrate-rename-plan-members"))).to_have_count(0)
        # An uplink of the SECOND member lands on the second member's module.
        row = page.locator(_tid("migrate-rename-row-2/49"))
        expect(row).to_have_attribute("data-plan-state", "paired")
        expect(page.locator(_tid("migrate-rename-auto-2/49"))).to_have_text("2/A1")
        expect(page.locator(_tid("migrate-rename-why-2/49"))).to_have_text("uplink 1 · member 2")
        expect(page.locator(_tid("migrate-rename-why-1/50"))).to_have_text("uplink 2 · member 1")
        expect(page.locator(_tid("migrate-rename-why-2/30"))).to_have_text("access 30 · member 2")
        # An access port keeps its name between the two stacks.  That is
        # a pairing like any other, and the row shows it as one.
        expect(page.locator(_tid("migrate-rename-auto-2/30"))).to_have_text("2/30")
        expect(page.locator(_tid("migrate-rename-auto-1/1"))).to_have_text("1/1")
        # No paired row says nothing was mapped.  (A row for a name the
        # translator left as it was -- a VLAN interface, a LAG -- still
        # may: that is what the note is for.)
        expect(
            page.locator(
                '[data-testid^="migrate-rename-row-"][data-plan-state="paired"]'
            ).get_by_text("needs override")
        ).to_have_count(0)
        # A LAG with a port on each member keeps one on each.
        expect(mp.output).to_contain_text("trunk 1/A1,2/A1 trk1 lacp")
        expect(mp.output).to_contain_text("tagged 1/A2,Trk1")

    def test_a_member_that_lands_on_another_number_is_said(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The fabric's second member is number 3; the stack's is 2.
        Rows pair in order, so every port of member 3 is renamed --
        and the strip and each row say why."""
        mp = _open_fabric(page, live_server_url, second=3)
        _pick_a_two_member_stack(page)
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("100 paired")
        expect(page.locator(_tid("migrate-rename-plan-members"))).to_have_text(
            "member 3 → member 2"
        )
        # A renumbering: neither number is declared on the other side.
        expect(page.locator(_tid("migrate-rename-plan-crossed"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-auto-3/49"))).to_have_text("2/A1")
        expect(page.locator(_tid("migrate-rename-why-3/49"))).to_have_text(
            "uplink 1 · member 3 → member 2"
        )
        expect(page.locator(_tid("migrate-rename-auto-3/7"))).to_have_text("2/7")
        expect(page.locator(_tid("migrate-rename-why-1/1"))).to_have_text("access 1 · member 1")
        expect(page.locator(_tid("migrate-rename-plan-report"))).to_contain_text(
            "stack members pair in the order they are declared, not by member number: "
            "source member 3 with target member 2"
        )
        expect(mp.output).to_contain_text("trunk 1/A1,2/A1 trk1 lacp")
        expect(mp.output).not_to_contain_text("3/")

    def test_two_stacks_listed_in_opposite_orders_are_said_to_cross(
        self, page: Page, live_server_url: str,
    ) -> None:
        """The fabric is members 1 and 2; the stack's rows are numbered
        2 then 1.  Rows pair in order, so every port of each member is
        on the other switch.  That is allowed -- the plan is still
        clean -- and it is said in amber, apart from a renumbering."""
        mp = _open_fabric(page, live_server_url)
        _pick_a_two_member_stack(page)
        first = page.locator(_tid("migrate-device-target-member-0-id"))
        second = page.locator(_tid("migrate-device-target-member-1-id"))
        # By way of 3, so that no two rows share a number on the way.
        for control, number in ((first, "3"), (second, "1"), (first, "2")):
            control.fill(number)
            control.dispatch_event("change")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^104 ports: 2/1 . 1/A4$")
        )
        body = _apply(page)
        assert [m["id"] for m in body["target_deployment"]["members"]] == [2, 1]
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("100 paired")
        crossed = page.locator(_tid("migrate-rename-plan-crossed"))
        expect(crossed).to_have_text("crossed: member 1 → member 2; member 2 → member 1")
        expect(crossed).to_have_class(re.compile(r"\bchip-warn\b"))
        # The class is not the colour, and a computed colour is not a
        # pixel.  The strip is green here -- a crossing holds nothing --
        # and the chip once took the strip's green with it; then it got
        # a tint of its own, laid over the strip's tint, and read 2.7:1.
        # What is PAINTED is read: the warning ink, on the opaque
        # surface, apart from the strip, and legible.
        expect(crossed).to_be_visible()
        strip = painted_background(_plan(page))
        assert alike(strip, painted_token(page, "#mig-rename-modal-top", "--badge-completed-bg"))
        ground = painted_background(crossed)
        assert alike(ground, painted_token(page, "#mig-rename-modal-top", "--surface"))
        assert not alike(ground, strip)
        assert ink(crossed) == token_ink(page, "--feedback-warn-text")
        assert contrast(ink(crossed), ground) >= 4.5
        expect(page.locator(_tid("migrate-rename-plan-members"))).to_have_count(0)
        # The plan's own line for it, in the server's words.
        expect(page.locator(_tid("migrate-rename-plan-report"))).to_contain_text(
            "2 stack member(s) are paired with a member of ANOTHER number while one of the "
            "two numbers is declared on both sides"
        )
        expect(page.locator(_tid("migrate-rename-auto-1/1"))).to_have_text("2/1")
        expect(page.locator(_tid("migrate-rename-why-2/49"))).to_have_text(
            "uplink 1 · member 2 → member 1"
        )
        expect(mp.output).to_contain_text("trunk 2/A1,1/A1 trk1 lacp")

    def test_a_member_the_target_has_no_member_for(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Two members onto one switch: the second member's ports have
        no member to go to.  They are dropped, each row says so, and
        the plan waits for a decision."""
        mp = _open_fabric(page, live_server_url)
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("50 paired")
        expect(page.locator(_tid("migrate-rename-plan-unplaced"))).to_have_text(
            "50 with no place on the target"
        )
        row = page.locator(_tid("migrate-rename-row-2/1"))
        expect(row).to_have_attribute("data-plan-state", "unplaced")
        expect(page.locator(_tid("migrate-rename-plan-state-2/1"))).to_have_text(
            "the target has no stack member in this position — dropped"
        )
        expect(page.locator(_tid("migrate-rename-why-2/1"))).to_have_text(
            "access 1 · member 2 → no member"
        )
        expect(page.locator(_tid("migrate-rename-why-1/1"))).to_have_text("access 1 · member 1")
        # The LAG keeps its port on the member that is there.
        expect(mp.output).to_contain_text("trunk 1/A1 trk1 lacp")


# ---------------------------------------------------------------------------
# What is sent, and what is not
# ---------------------------------------------------------------------------


class TestWhatApplySends:
    def test_a_target_alone_is_advice_and_declares_nothing(
        self, page: Page, live_server_url: str,
    ) -> None:
        """A family model on the target with no source device: the
        server would refuse half a declaration, so none is sent.  The
        target's port list still fills the choices."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_SRC)
        page.locator(_tid("migrate-rename-open-btn")).click()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_contain_text(
            "Choose the source device as well"
        )
        expect(_plan(page)).to_have_attribute("data-state", "incomplete")
        values = [value for value, _text in override_options(page, "GigabitEthernet1/0/1")]
        assert "1/1" in values and "1/48" in values
        body = _apply(page)
        assert not [k for k in body if "deployment" in k or "profile" in k]
        expect(_plan(page)).to_have_attribute("data-state", "incomplete")

    def test_a_profile_can_be_the_source(
        self, page: Page, live_server_url: str,
    ) -> None:
        """No family describes a Catalyst yet; its profile declares it.
        The note says its port order is the profile's list order."""
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_SRC)
        page.locator(_tid("migrate-rename-open-btn")).click()
        page.locator(_tid("migrate-device-source-model-select")).select_option(
            value="profile:C9300-48P"
        )
        expect(page.locator(_tid("migrate-device-source-note-order"))).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_contain_text("52 ports")
        body = _apply(page)
        assert body["source_profile"] == "cisco_iosxe/C9300-48P"
        assert "source_deployment" not in body
        assert body["target_deployment"]["members"][0]["model"] == "2930M-48G-PoEP"
        expect(page.locator(_tid("migrate-rename-plan-paired"))).to_have_text("2 paired")
        expect(page.locator(_tid("migrate-rename-auto-GigabitEthernet1/0/2"))).to_have_text("1/2")

    def test_clearing_a_device_takes_it_out_of_the_next_request(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """The request body is a copy of the last one.  A device that
        was declared and then cleared must not ride along."""
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        first = _apply(page)
        assert "source_deployment" in first and "target_deployment" in first
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        page.locator(_tid("migrate-device-source-model-select")).select_option(value="")
        # Two facts: no pair goes out with the next Apply, and the
        # table below is still the mapping made with the devices as
        # they were.
        expect(_plan(page)).to_have_attribute("data-state", "incomplete")
        expect(_plan(page)).to_have_attribute("data-stale", "true")
        expect(page.locator(_tid("migrate-rename-plan-hint"))).to_have_text(
            re.compile(r"^The table below is still the mapping made with the devices as they were\. ")
        )
        second = _apply(page)
        assert "source_deployment" not in second and "target_deployment" not in second
        expect(_plan(page)).to_have_attribute("data-state", "incomplete")
        expect(_plan(page)).not_to_have_attribute("data-stale", "true")
        expect(aoss_2930f.output).not_to_contain_text("1/A1")

    def test_clearing_a_target_profile_takes_it_out_too(
        self, page: Page, live_server_url: str,
    ) -> None:
        _translate(page, live_server_url, "cisco_iosxe_cli", "aruba_aoss", _CISCO_SRC)
        page.locator(_tid("migrate-rename-open-btn")).click()
        model = page.locator(_tid("migrate-rename-target-model-select"))
        model.select_option(value="2930F-48G")
        assert _apply(page)["target_profile"] == "aruba_aoss/2930F-48G"
        model.select_option(value="")
        assert "target_profile" not in _apply(page)

    def test_reset_all_reaches_the_server(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        """A VLAN override that was applied and then reset must not
        be applied again: the next request carries no VLAN map."""
        page.locator(_tid("migrate-rename-rail-vlans")).click()
        page.locator(_tid("migrate-rename-vlan-override-2")).fill("200")
        assert _apply(page)["vlan_rename_map"] == {"2": 200}
        expect(aoss_2930f.output).to_contain_text("vlan 200")
        page.locator(_tid("migrate-rename-modal-reset")).click()
        assert "vlan_rename_map" not in _apply(page)
        expect(aoss_2930f.output).not_to_contain_text("vlan 200")

    def test_the_target_pick_survives_closing_the_modal(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        page.locator(_tid("migrate-rename-modal-close")).click()
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(page.locator(_tid("migrate-rename-target-model-select"))).to_have_value(
            TARGET_2930M_48G
        )
        expect(page.locator(_tid("migrate-device-target-member-0-bay-A"))).to_have_value("JL083A")
        expect(_plan(page)).to_have_attribute("data-state", "ok")


# ---------------------------------------------------------------------------
# Across a page load
# ---------------------------------------------------------------------------


def _kept_devices(page: Page) -> dict:
    """Every device declaration the page keeps across a reload."""
    return page.evaluate(
        """() => {
            const out = {};
            for (let i = 0; i < localStorage.length; i++) {
                const key = localStorage.key(i);
                if (key.startsWith('netcanon.device-decl.')) out[key] = JSON.parse(localStorage.getItem(key));
            }
            return out;
        }"""
    )


class TestDevicesAreKeptAcrossAPageLoad:
    """What the operator chose comes back when the same host is
    translated between the same two codecs after the page has been
    loaded again, as their own overrides do, and the note says it was
    kept.  A source read from the config is read from it again."""

    def test_a_stacked_target_comes_back_whole(
        self, aoss_2930f: MigratePage, page: Page, live_server_url: str,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        page.locator(_tid("migrate-device-target-add-member")).click()
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^104 ports: 1/1 . 2/A4$")
        )
        # A device chosen on this page is not said to be kept.
        expect(page.locator(_tid("migrate-device-target-note-restored"))).to_have_count(0)
        _open(page, live_server_url, CAPTURE_2930F)
        expect(page.locator(_tid("migrate-rename-target-model-select"))).to_have_value(
            TARGET_2930M_48G
        )
        expect(page.locator(_tid("migrate-device-target-member-1-id"))).to_have_value("2")
        expect(page.locator(_tid("migrate-device-target-member-1-bay-A"))).to_have_value("JL083A")
        expect(page.locator(_tid("migrate-device-target-note-ports"))).to_have_text(
            re.compile(r"^104 ports: 1/1 . 2/A4$")
        )
        expect(page.locator(_tid("migrate-device-target-note-restored"))).to_contain_text(
            "Kept from before this page was loaded"
        )
        # The source is the config's own, read again: nothing was kept
        # for it.
        expect(page.locator(_tid("migrate-device-source-model-select"))).to_have_value(
            SOURCE_2930F_48G
        )
        expect(page.locator(_tid("migrate-device-source-note-read-from"))).to_be_visible()
        expect(page.locator(_tid("migrate-device-source-note-restored"))).to_have_count(0)
        body = _apply(page)
        assert [m["id"] for m in body["target_deployment"]["members"]] == [1, 2]
        assert body["source_deployment"]["members"][0]["model"] == "2930F-48G-4SFP"
        # An edit is a choice made on this page.
        page.locator(_tid("migrate-device-target-member-1-remove")).click()
        expect(page.locator(_tid("migrate-device-target-note-restored"))).to_have_count(0)

    def test_a_target_taken_away_is_not_brought_back(
        self, aoss_2930f: MigratePage, page: Page, live_server_url: str,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G)
        assert len(_kept_devices(page)) == 1
        page.locator(_tid("migrate-rename-target-model-select")).select_option(value="")
        assert _kept_devices(page) == {}
        _open(page, live_server_url, CAPTURE_2930F)
        expect(page.locator(_tid("migrate-device-source-note-read-from"))).to_be_visible()
        expect(page.locator(_tid("migrate-rename-target-model-select"))).to_have_value("")
        expect(page.locator(_tid("migrate-device-target-note-restored"))).to_have_count(0)

    def test_a_source_chosen_by_hand_comes_back_with_the_configs_offered(
        self, aoss_2930f: MigratePage, page: Page, live_server_url: str,
    ) -> None:
        select = page.locator(_tid("migrate-device-source-model-select"))
        expect(select).to_have_value(SOURCE_2930F_48G)
        select.select_option(value="fam:2930F:2930F-24G-4SFP")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("28 ports")
        _open(page, live_server_url, CAPTURE_2930F)
        expect(select).to_have_value("fam:2930F:2930F-24G-4SFP")
        expect(page.locator(_tid("migrate-device-source-note-ports"))).to_contain_text("28 ports")
        expect(page.locator(_tid("migrate-device-source-note-restored"))).to_be_visible()
        # Kept, it is still a device chosen by hand: what the config
        # states is offered beside it, not applied over it.
        expect(page.locator(_tid("migrate-device-source-note-config-says"))).to_contain_text("JL260A")
        page.locator(_tid("migrate-device-source-use-detected")).click()
        expect(select).to_have_value(SOURCE_2930F_48G)
        expect(page.locator(_tid("migrate-device-source-note-restored"))).to_have_count(0)
        # Read from the config, it is read from it again next time.
        assert _kept_devices(page) == {}

    def test_another_target_codec_has_its_own(
        self, aoss_2930f: MigratePage, page: Page, live_server_url: str,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _translate(page, live_server_url, "aruba_aoss", "arista_eos", CAPTURE_2930F)
        page.locator(_tid("migrate-rename-open-btn")).click()
        expect(_source_note(page)).to_be_visible()
        expect(page.locator(_tid("migrate-rename-target-model-select"))).to_have_value("")
        expect(page.locator(_tid("migrate-device-target-note-restored"))).to_have_count(0)
        _open(page, live_server_url, CAPTURE_2930F)
        expect(page.locator(_tid("migrate-rename-target-model-select"))).to_have_value(
            TARGET_2930M_48G
        )
        expect(page.locator(_tid("migrate-device-target-member-0-bay-A"))).to_have_value("JL083A")


# ---------------------------------------------------------------------------
# Ports pane only
# ---------------------------------------------------------------------------


class TestDevicePickersBelongToThePortsPane:
    def test_they_hide_on_another_pane_and_come_back(
        self, aoss_2930f: MigratePage, page: Page,
    ) -> None:
        expect(_source_note(page)).to_be_visible()
        _pick_target(page, TARGET_2930M_48G, bay_a="JL083A")
        _apply(page)
        expect(_plan(page)).to_be_visible()
        page.locator(_tid("migrate-rename-rail-vlans")).click()
        for name in (
            "migrate-device-source", "migrate-device-source-note",
            "migrate-device-target-note", "migrate-rename-plan",
            "migrate-rename-target-profile-group",
        ):
            expect(page.locator(_tid(name))).to_be_hidden()
        page.locator(_tid("migrate-rename-rail-ports")).click()
        for name in (
            "migrate-device-source", "migrate-device-source-note",
            "migrate-device-target-note", "migrate-rename-plan",
        ):
            expect(page.locator(_tid(name))).to_be_visible()


# ---------------------------------------------------------------------------
# What the plan says beyond pairs: two names for one port, a stray landing,
# a route left behind
# ---------------------------------------------------------------------------

_ROUTEROS_NAMED = """/interface ethernet
set [ find default-name=ether1 ] comment="wan"
set [ find default-name=ether2 ] name=core-a comment="core A"
/ip address
add address=192.0.2.2/30 interface=ether1
add address=10.0.0.1/24 interface=core-a
"""

#: :data:`_ROUTEROS_NAMED` under the head of an export, as the public
#: exports print it; the software id and serial number are made up.
_ROUTEROS_EXPORT = (
    "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n# software id = FAKE-0000\n#\n"
    "# model = CRS310-8G+2S+\n# serial number = FAKESERIAL00\n" + _ROUTEROS_NAMED
)

_JUNOS_UNIT_HOP = """set system host-name sw
set interfaces xe-0/0/3 unit 0 family inet address 10.0.0.1/30
set interfaces xe-0/0/1 unit 0 family inet address 10.1.0.1/24
set routing-options static route 0.0.0.0/0 next-hop xe-0/0/3.7
"""

_FORTIGATE_WITH_AN_AGGREGATE = """config system interface
    edit "port1"
        set ip 10.1.1.1 255.255.255.0
        set type physical
    next
    edit "port2"
        set ip 10.2.2.1 255.255.255.0
        set type physical
    next
    edit "fortilink"
        set ip 10.255.1.1 255.255.255.0
        set type aggregate
    next
end
"""


#: A loopback called ``DMZ``: the FortiGate codec reads the name as a
#: port.  The translator goes by what the config states, a loopback.
_FORTIGATE_WITH_A_LOOPBACK_READ_AS_A_PORT = """config system interface
    edit "port1"
        set ip 10.1.1.1 255.255.255.0
        set type physical
    next
    edit "port2"
        set ip 10.2.2.1 255.255.255.0
        set type physical
    next
    edit "DMZ"
        set ip 10.255.1.1 255.255.255.0
        set type loopback
    next
end
"""


def _declare(page: Page, source_model: str, target_model: str) -> None:
    page.locator(_tid("migrate-rename-open-btn")).click()
    expect(page.locator(_tid("migrate-rename-modal"))).to_be_visible()
    page.locator(_tid("migrate-device-source-model-select")).select_option(
        value="profile:" + source_model
    )
    # A profile, not a family model: it has no deployment to resolve,
    # so there is no target note to wait for.
    page.locator(_tid("migrate-rename-target-model-select")).select_option(value=target_model)


class TestWhatThePlanSaysBeyondPairs:
    def test_a_port_the_operator_named_keeps_the_name_and_says_where_it_is(
        self, page: Page, live_server_url: str,
    ) -> None:
        """RouterOS keeps a port's factory name beside the name an
        operator gave it.  The row goes by the operator's name, says
        which port of the model it is, and says where its hardware
        went -- the output keeps the name."""
        mp = _translate(
            page, live_server_url, "mikrotik_routeros", "mikrotik_routeros", _ROUTEROS_NAMED,
        )
        _declare(page, "CRS310-8G+2S+", "CCR2004-1G-12S+2XS")
        body = _apply(page)
        assert body["source_profile"] == "mikrotik_routeros/CRS310-8G+2S+"
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        row = page.locator(_tid("migrate-rename-row-core-a"))
        expect(row).to_contain_text("ether2 in the device model")
        expect(row).to_contain_text("a name, not a place")
        expect(row).to_contain_text("the port is on sfp-sfpplus2")
        expect(mp.status_summary).to_contain_text("completed")

    def test_a_port_no_line_of_the_output_finds_is_said(
        self, page: Page, live_server_url: str,
    ) -> None:
        """RouterOS output has no Ethernet line for a port whose name
        reads as a LAG.  The strip says so in a blocking chip, the row
        says what to do, and the job is not a success."""
        mp = _translate(
            page, live_server_url, "mikrotik_routeros", "mikrotik_routeros",
            _ROUTEROS_NAMED.replace("core-a", "bond1"),
        )
        _declare(page, "CRS310-8G+2S+", "CCR2004-1G-12S+2XS")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "block")
        expect(page.locator(_tid("migrate-rename-plan-unbound"))).to_contain_text(
            "1 not found by its hardware in the output"
        )
        row = page.locator(_tid("migrate-rename-row-bond1"))
        expect(row).to_contain_text("no line of the output finds this port (sfp-sfpplus2)")
        expect(page.locator(_tid("migrate-rename-plan-report"))).to_contain_text(
            "bond1 on sfp-sfpplus2"
        )
        expect(mp.status_summary).to_contain_text("partial")

    def test_a_route_left_naming_a_port_that_moved_is_said(
        self, page: Page, live_server_url: str,
    ) -> None:
        """Across vendors a unit the config gives no interface of its
        own (``next-hop xe-0/0/3.7``) is not followed when its port
        moves.  Only entries that keep the name the route uses clear
        that, so the strip says it and the job is not a clean
        success.  (Unit 0, ``xe-0/0/3.0``, is the port's own record,
        and its route goes out of the port the pairing gives it.)"""
        mp = _translate(
            page, live_server_url, "juniper_junos", "arista_eos", _JUNOS_UNIT_HOP,
        )
        _declare(page, "QFX5120-48Y", "DCS-7050SX-64")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-stale-routes"))).to_contain_text(
            "1 route still names a port that moved"
        )
        expect(page.locator(_tid("migrate-rename-plan-report"))).to_contain_text("0.0.0.0/0")
        expect(mp.status_summary).to_contain_text("partial")

    def test_a_loopback_named_like_a_port_is_put_on_no_port(
        self, page: Page, live_server_url: str,
    ) -> None:
        """What the config states decides: ``DMZ`` is a loopback, and is
        left under its source name, said, and asks for a decision."""
        mp = _translate(
            page, live_server_url, "fortigate_cli", "juniper_junos",
            _FORTIGATE_WITH_A_LOOPBACK_READ_AS_A_PORT,
        )
        _declare(page, "100E", "QFX5120-48Y")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-landed"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-names-left"))).to_have_text(
            "1 name left under its source name: not read as any kind of port"
        )
        expect(page.locator(_tid("migrate-rename-decision-DMZ"))).to_be_visible()
        expect(mp.output).not_to_contain_text("ge-0/0/1")
        expect(mp.output).to_contain_text(
            "set interfaces DMZ unit 0 family inet address 10.255.1.1/24"
        )
        expect(mp.status_summary).to_contain_text("partial")

    def test_the_stock_aggregate_is_put_on_no_port(
        self, page: Page, live_server_url: str,
    ) -> None:
        """``fortilink`` is an aggregate by its own ``set type``, and
        has no number for a Junos bundle.  It is left under its source
        name, said, and asks for a decision.  (It was read as a port,
        and its address was on ``ge-0/0/1``.)"""
        mp = _translate(
            page, live_server_url, "fortigate_cli", "juniper_junos",
            _FORTIGATE_WITH_AN_AGGREGATE,
        )
        _declare(page, "100E", "QFX5120-48Y")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "warn")
        expect(page.locator(_tid("migrate-rename-plan-landed"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-names-left"))).to_have_text(
            "1 name left under its source name: not read as any kind of port"
        )
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_text(
            "1 needs your decision"
        )
        expect(page.locator(_tid("migrate-rename-decision-fortilink"))).to_be_visible()
        expect(mp.output).not_to_contain_text("ge-0/0/1")
        expect(mp.output).to_contain_text(
            "set interfaces fortilink unit 0 family inet address 10.255.1.1/24"
        )
        expect(mp.status_summary).to_contain_text("partial")

    def test_between_two_fortigates_it_stays(
        self, page: Page, live_server_url: str,
    ) -> None:
        """From a FortiGate to a FortiGate no name is read at all:
        the aggregate stays ``fortilink``, and nothing asks for a
        decision.  (It was read as a port there too, and written
        ``fortilink1``.)"""
        mp = _translate(
            page, live_server_url, "fortigate_cli", "fortigate_cli",
            _FORTIGATE_WITH_AN_AGGREGATE,
        )
        _declare(page, "100E", "100E")
        _apply(page)
        expect(_plan(page)).to_have_attribute("data-state", "ok")
        expect(page.locator(_tid("migrate-rename-plan-landed"))).to_have_count(0)
        expect(page.locator(_tid("migrate-rename-plan-pending"))).to_have_count(0)
        expect(mp.output).to_contain_text('edit "fortilink"')
        expect(mp.output).not_to_contain_text("fortilink1")
