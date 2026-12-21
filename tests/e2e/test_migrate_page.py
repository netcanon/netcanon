"""
E2E tests for the ``/migrate`` translator workbench.

Covers the shipped form + result surfaces:

* Page loads, nav link works, adapter dropdowns populate from the API.
* Switching input mode hides/shows the right form field.
* Submit → result region reveals.
* iosxe → iosxe happy path produces ``mig-banner-ok``.
* Submitting malformed XML still renders a result (failed job, not a
  server error) so the user gets actionable feedback.
* Class-hint warning appears when source + target classes are disjoint.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.helpers import MigratePage, ensure_cisco_config

pytestmark = pytest.mark.e2e


_IOSXE_MIN = """<?xml version="1.0"?>
<interfaces xmlns="http://openconfig.net/yang/interfaces">
  <interface>
    <name>Gi0/0/0</name>
    <config>
      <name>Gi0/0/0</name>
      <description>e2e test</description>
      <enabled>true</enabled>
    </config>
  </interface>
</interfaces>
"""

#: The sentence the page gives every row that begins ``disabled:`` or
#: ``incomplete:``: a DHCP row (a server's, a pool's or a client's), a
#: route's, a time server's, an SNMPv3
#: user's, an account's and a gateway's all begin with the one word.
_DISABLED_NOTE = (
    "A line that begins disabled: is a statement the source held and did "
    "not run, and its brackets say which: a DHCP server, pool or setting it "
    "did not serve, a route it did not install, a time server it did not "
    "poll, an SNMPv3 user of a switch that did not run SNMPv3, a default "
    "gateway of a device that routes, a DHCP client that asked for "
    "no address, or an "
    "account or a gateway it held disabled. One that begins "
    "incomplete: is a DHCP pool the server discards. None of them did "
    "anything there (where its brackets say that is not established, it may "
    "have), and each is left out here for that reason. Write it on "
    "the target by hand only if it is to be in force there."
)

#: The sentence the page gives a row that begins ``stated twice:``.
_TWICE_NOTE = (
    "A line that begins stated twice: counts entries the source states more "
    "than once, each equal in every field to one stated before it (a route, "
    "an address or a server entered again), by the part of the "
    "configuration that holds them. The device holds each once, so each is "
    "written once here, and nothing is left out. The source has the entry "
    "more than once, which may be worth tidying there."
)


# ---------------------------------------------------------------------------
# Navigation + structure
# ---------------------------------------------------------------------------


class TestMigratePageStructure:
    def test_nav_link_visible(self, page: Page, base_url: str):
        page.goto("/")
        expect(page.locator('[data-testid="nav-migrate"]')).to_be_visible()

    def test_nav_link_navigates(self, page: Page, base_url: str):
        page.goto("/")
        page.locator('[data-testid="nav-migrate"]').click()
        expect(page).to_have_url(f"{base_url}/migrate")

    def test_page_title(self, page: Page, base_url: str):
        page.goto("/migrate")
        expect(page).to_have_title("Migrate — Netcanon")

    def test_form_renders(self, page: Page, base_url: str):
        page.goto("/migrate")
        mig = MigratePage(page)
        expect(mig.form).to_be_visible()
        expect(mig.source_select).to_be_visible()
        expect(mig.target_select).to_be_visible()
        expect(mig.raw_input).to_be_visible()
        expect(mig.submit_btn).to_be_visible()

    def test_result_region_hidden_on_load(self, page: Page, base_url: str):
        page.goto("/migrate")
        expect(MigratePage(page).result).to_be_hidden()


# ---------------------------------------------------------------------------
# Adapter dropdown — hydrated from the live API
# ---------------------------------------------------------------------------


class TestAdapterDropdownsPopulate:
    def test_source_select_lists_registered_adapters(
        self, page: Page, base_url: str
    ):
        """The adapter list is fetched via JS on page load."""
        page.goto("/migrate")
        mig = MigratePage(page)
        # Wait for JS to hydrate — after load the select has >0 options.
        page.wait_for_function(
            """() => {
                const sel = document.querySelector(
                  '[data-testid="migrate-source-select"]'
                );
                return sel && sel.options.length > 0;
            }""",
            timeout=5_000,
        )
        values = mig.source_select.evaluate(
            "sel => Array.from(sel.options).map(o => o.value)"
        )
        # Public, user-selectable codecs appear in the source dropdown...
        assert "cisco_iosxe" in values
        assert "cisco_iosxe_cli" in values
        assert "opnsense" in values
        # ...but the internal reference 'mock' codec is hidden from the
        # user-facing dropdown (run3 mock-codec-exposed-prod, #148 —
        # build_codec_info_list consumes list_public_codecs).
        assert "mock" not in values

    def test_codec_info_updates_on_change(self, page: Page, base_url: str):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        expect(mig.codec_info).to_be_visible()
        expect(mig.codec_info).to_contain_text("Source")
        expect(mig.codec_info).to_contain_text("Target")


# ---------------------------------------------------------------------------
# Input-mode toggle
# ---------------------------------------------------------------------------


class TestInputModeToggle:
    def test_raw_visible_by_default(self, page: Page, base_url: str):
        page.goto("/migrate")
        expect(
            page.locator('[data-testid="migrate-raw-wrap"]')
        ).to_be_visible()
        expect(
            page.locator('[data-testid="migrate-filename-wrap"]')
        ).to_be_hidden()

    def test_switching_to_filename_hides_textarea(
        self, page: Page, base_url: str
    ):
        page.goto("/migrate")
        page.locator('[data-testid="migrate-input-mode-filename"]').click()
        expect(
            page.locator('[data-testid="migrate-raw-wrap"]')
        ).to_be_hidden()
        expect(
            page.locator('[data-testid="migrate-filename-wrap"]')
        ).to_be_visible()


# ---------------------------------------------------------------------------
# Submit flow: end-to-end against the live API
# ---------------------------------------------------------------------------


class TestMigrateSubmitFlow:
    def test_iosxe_roundtrip_yields_ok_banner(
        self, page: Page, base_url: str
    ):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        mig.fill_raw(_IOSXE_MIN)
        mig.submit_and_wait()
        expect(mig.result).to_be_visible()
        assert mig.banner_severity_class() == "ok"
        expect(mig.status_summary).to_contain_text("completed")

    def test_rendered_output_panel_appears(
        self, page: Page, base_url: str
    ):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        mig.fill_raw(_IOSXE_MIN)
        mig.submit_and_wait()
        output_section = page.locator(
            '[data-testid="migrate-output-section"]'
        )
        expect(output_section).to_be_visible()
        expect(mig.output).to_contain_text("Gi0/0/0")

    def test_parse_failure_renders_failed_status_not_http_error(
        self, page: Page, base_url: str
    ):
        """Parse failures are JOB outcomes, not HTTP errors — the page
        must still render the result region with a failure status."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        mig.fill_raw("<not>real</xml")
        mig.submit_and_wait()
        expect(mig.result).to_be_visible()
        expect(mig.status_summary).to_contain_text("failed")
        # A block-severity banner isn't rendered on parse failure (no
        # validation ran); the error banner uses mig-banner-info colour
        # because we don't yet have a "job-failed" severity.  Accept
        # either info (Phase 1) or block (future).
        severity = mig.banner_severity_class()
        assert severity in ("info", "block")

    def test_parse_failure_suggestion_shows_real_vendor_not_undefined(
        self, page: Page, base_url: str
    ):
        """Regression (2026-07-03 review, UX-1): the parse-failure "Did you
        mean:" recovery banner + retry button must render the suggested
        vendor's display name, not a literal "undefined".

        The enrichment read ``.vendor_display_name`` / ``.name`` off
        ``adapterEntry()``, which returns ``{codec, label, …}`` and has
        neither key — so both the banner and the "Switch source to … and
        retry" button showed the word "undefined".

        Deterministic trigger: pick the XML netconf codec (cisco_iosxe) but
        paste IOS CLI text.  Parse fails (malformed XML) and ``/detect``
        confidently identifies cisco_iosxe_cli (≠ the selected source), so
        the async suggestion enrichment fires.  cisco_iosxe_cli's vendor
        record is "Cisco IOS-XE".
        """
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        mig.fill_raw(
            "hostname r1\n!\ninterface GigabitEthernet1/0/1\n"
            " ip address 10.0.0.1 255.255.255.0\n!\nrouter ospf 1\n!\n"
        )
        mig.submit_and_wait()
        expect(mig.status_summary).to_contain_text("failed")
        # The suggestion button is appended after the async /detect call.
        suggest_btn = page.locator(
            '[data-testid="migrate-parse-failure-detect-suggest"]'
        )
        expect(suggest_btn).to_be_visible()
        btn_text = suggest_btn.text_content() or ""
        assert "undefined" not in btn_text, btn_text
        assert "Cisco IOS-XE" in btn_text, btn_text

    def test_validation_block_still_shows_result(
        self, page: Page, base_url: str
    ):
        """An unsupported path produces a ``partial`` job — result
        region must render with a block banner so the user sees the
        warning AND the rendered output for review."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        # cisco_iosxe_cli → cisco_iosxe (the NETCONF stub) carrying surfaces
        # the stub declares unsupported (hostname + SNMP community) → a
        # partial job whose validation severity is block.  (Previously this
        # used mock → mock via /unsafe/kernel_module; mock is now hidden from
        # the dropdown — #148 — so a real codec pair drives the same outcome.)
        mig.pick_source("cisco_iosxe_cli")
        mig.pick_target("cisco_iosxe")
        mig.fill_raw("hostname R1\nsnmp-server community public RO\n!\n")
        mig.submit_and_wait()
        expect(mig.result).to_be_visible()
        assert mig.banner_severity_class() == "block"
        expect(mig.status_summary).to_contain_text("partial")


# ---------------------------------------------------------------------------
# Bug #10b regression: banner severity must match job outcome
# ---------------------------------------------------------------------------


class TestBannerSeverityMatchesJobOutcome:
    """Locks in the fix for the manual-QA finding that a ``render failed``
    job was rendering with a GREEN banner because validate ran OK before
    render blew up.  Rule: any job.error / failed / partial status forces
    the banner to block (red)."""

    def _setup(self, page):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        return mig

    def test_failed_job_renders_block_banner_not_ok(
        self, page: Page, base_url: str
    ):
        """Parse failure ⇒ data-severity='block' (red) regardless of
        whether validation.severity could have been 'ok'."""
        mig = self._setup(page)
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        mig.fill_raw("<not>real</xml")
        mig.submit_and_wait()
        assert mig.banner_severity_attr() == "block"

    def test_partial_job_renders_block_banner(
        self, page: Page, base_url: str
    ):
        """partial ⇒ block banner — rendered output exists but unsafe
        to deploy as-is, so the banner must scream 'read me'."""
        mig = self._setup(page)
        # cisco_iosxe_cli → cisco_iosxe stub drops hostname + SNMP → partial.
        # (Was mock → mock; mock is now hidden from the dropdown, #148.)
        mig.pick_source("cisco_iosxe_cli")
        mig.pick_target("cisco_iosxe")
        mig.fill_raw("hostname R1\nsnmp-server community public RO\n!\n")
        mig.submit_and_wait()
        assert mig.banner_severity_attr() == "block"

    def test_happy_path_renders_ok_banner(
        self, page: Page, base_url: str
    ):
        """Sanity: when nothing is wrong, severity IS 'ok' (not just
        'never block')."""
        mig = self._setup(page)
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        mig.fill_raw(_IOSXE_MIN)
        mig.submit_and_wait()
        assert mig.banner_severity_attr() == "ok"


# ---------------------------------------------------------------------------
# Format hint + Load sample button
# ---------------------------------------------------------------------------


class TestFormatHint:
    """The hint banner tells the user WHAT to paste.  Critical because
    the paste box doesn't accept CLI text, a trap that cost ~30 min of
    QA confusion during the first manual pass."""

    def test_hint_shows_declared_format_for_source(
        self, page: Page, base_url: str
    ):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        expect(mig.format_hint).to_be_visible()
        assert mig.format_hint_format() == "xml-netconf"
        expect(mig.format_hint).to_contain_text("OpenConfig NETCONF")

    def test_hint_updates_when_source_changes(
        self, page: Page, base_url: str
    ):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        assert mig.format_hint_format() == "xml-netconf"
        mig.pick_source("opnsense")
        assert mig.format_hint_format() == "xml-opnsense"

    def test_load_sample_button_populates_textarea(
        self, page: Page, base_url: str
    ):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        assert mig.raw_input.input_value() == ""
        mig.load_sample_btn.click()
        value = mig.raw_input.input_value()
        # The iosxe sample includes a GigabitEthernet interface.
        assert "<interfaces" in value
        assert "GigabitEthernet" in value

    def test_loaded_sample_successfully_translates(
        self, page: Page, base_url: str
    ):
        """End-to-end sanity — the shipped sample actually roundtrips."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe")
        mig.pick_target("cisco_iosxe")
        mig.load_sample_btn.click()
        mig.submit_and_wait()
        assert mig.banner_severity_attr() == "ok"


# ---------------------------------------------------------------------------
# Stored-config dropdown compatibility warning
# ---------------------------------------------------------------------------


class TestStoredConfigCompatWarn:
    """When a user picks a stored config whose extension doesn't match
    the source adapter's declared format, warn in-place BEFORE submit."""

    def _setup(self, page):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        return mig

    def test_warn_hidden_on_load(self, page: Page, base_url: str):
        mig = self._setup(page)
        expect(mig.filename_compat_warn).to_be_hidden()

    def test_incompatible_source_extension_shows_store_warning(
        self, page: Page, base_url: str
    ):
        """Picking a stored config whose extension doesn't match the
        selected source codec's expected format must surface the
        filename-mode compatibility warning.

        The test stores a Cisco ``.cfg`` (a CLI dump) through the backups
        API before the page is drawn, since the dropdown is filled when it
        is; ``cisco_iosxe`` is the OpenConfig-NETCONF stub whose
        ``output_extension`` is ``xml`` — so ``.cfg`` ≠ ``.xml`` trips the
        "Translate will almost certainly fail" extension-mismatch warning.

        (Previously this used the ``mock`` codec, which declares no
        ``output_extension`` and tripped the "does not read files from the
        backup store" branch — but mock is now hidden from the dropdown,
        #148, so a real incompatible codec drives the still-live warning.)
        """
        # Stored here, not taken from whatever an earlier test left: a
        # session in which no test before this one stored a config had
        # none, and the test skipped itself, so whether it ran at all
        # depended on the order the tests ran in.
        name = ensure_cisco_config(page)
        mig = self._setup(page)
        page.locator('[data-testid="migrate-input-mode-filename"]').click()
        mig.pick_source("cisco_iosxe")
        sel = page.locator('[data-testid="migrate-filename-select"]')
        sel.select_option(value=name)
        expect(mig.filename_compat_warn).to_be_visible()
        # Accept either warning-text variant — both signal
        # "this combination won't work".
        warn_text = mig.filename_compat_warn.text_content() or ""
        assert "Translate will almost certainly fail" in warn_text, (
            f"expected an extension-mismatch store warning, got: {warn_text!r}"
        )


# ---------------------------------------------------------------------------
# Path list de-duplication (bug #11)
# ---------------------------------------------------------------------------


class TestPathListDeduplication:
    """The top stats count reflects per-leaf impact (occurrences matter),
    but the path LIST de-duplicates with an ×N badge."""

    def test_duplicate_paths_coalesce_in_list(
        self, page: Page, base_url: str
    ):
        """Use the opnsense fixture (3 interfaces → same /if, /ipaddr,
        /enable, /zone paths repeat) routed through opnsense → opnsense."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("opnsense")
        mig.pick_target("opnsense")
        mig.fill_raw(
            '<opnsense>'
            '<interfaces>'
            '<wan><if>em0</if><enable/></wan>'
            '<lan><if>em1</if><enable/></lan>'
            '<opt1><if>em2</if><enable/></opt1>'
            '</interfaces>'
            '</opnsense>'
        )
        mig.submit_and_wait()
        # Stats count is raw (3 * N leaves per interface).
        stat = page.locator('[data-testid="migrate-stat-supported"]').inner_text()
        assert int(stat) >= 3  # at least one repeated path

        # Path LIST entries are coalesced — fewer rows than raw count.
        # Reveal the <details> so playwright can locate-entries.
        page.locator('[data-testid="migrate-paths-summary"]').click()
        entries = page.locator(
            '[data-testid="migrate-paths-supported"] '
            '[data-testid="migrate-path-entry"]'
        )
        assert entries.count() < int(stat), (
            "de-dup should collapse ≥2 entries for the 3-interface input"
        )


class TestScopeAdvisoryBanner:
    """A1 -- the target-platform scope advisory, proven in a real browser.

    The unit tests prove ``check_scope_advisory`` returns the right object and
    that ``run_plan`` attaches it.  Neither proves an operator can SEE it, and
    the design's first candidate channel (``job.warnings``) was rejected
    precisely because it is populated, serialized and then discarded by the
    UI.  These two tests are the live proof that this channel is not.
    """

    def test_banner_visible_translating_into_a_firewall_target(
        self, page: Page, live_server_url: str,
    ):
        mp = MigratePage(page)
        page.goto(live_server_url + "/migrate")
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("cisco_iosxe_cli")
        mp.pick_target("fortigate_cli")
        mp.fill_raw(
            "hostname edge-01\n!\n"
            "interface GigabitEthernet0/0\n ip address 10.0.0.1 255.255.255.0\n!\n"
        )
        mp.submit_and_wait()
        banner = page.locator('[data-testid="migrate-scope-advisory-banner"]')
        expect(banner).to_be_visible()
        expect(banner).to_contain_text("firewall platform")
        # The per-target binding grammar, not a generic sentence.
        expect(banner).to_contain_text("set srcintf")
        expect(
            page.locator('[data-testid="migrate-scope-advisory-0"]')
        ).to_be_visible()

    def test_banner_hidden_translating_into_a_switch_target(
        self, page: Page, live_server_url: str,
    ):
        mp = MigratePage(page)
        page.goto(live_server_url + "/migrate")
        mp.source_select.wait_for(state="visible", timeout=5_000)
        mp.pick_source("cisco_iosxe_cli")
        mp.pick_target("juniper_junos")
        mp.fill_raw("hostname access-01\n!\nvlan 10\n name DATA\n!\n")
        mp.submit_and_wait()
        expect(
            page.locator('[data-testid="migrate-scope-advisory-banner"]')
        ).to_be_hidden()


# ---------------------------------------------------------------------------
# A statement the source had deactivated
# ---------------------------------------------------------------------------

_JUNOS_DEACTIVATED = (
    "set system host-name r1\n"
    "set interfaces ge-0/0/1 unit 0 family inet address 10.0.0.1/24\n"
    "set interfaces ge-0/0/2 unit 0 family inet address 10.0.2.1/24\n"
    "deactivate interfaces ge-0/0/2\n"
)


class TestADeactivatedStatement:
    def test_it_is_listed_and_the_banner_says_what_it_is(
        self, page: Page, base_url: str
    ):
        """It is in the list of what was not translated, and it is not
        a section to apply by hand: the banner says so."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("juniper_junos")
        mig.pick_target("arista_eos")
        mig.fill_raw(_JUNOS_DEACTIVATED)
        mig.submit_and_wait()
        row = page.locator('[data-testid="migrate-tier3-section-0"]')
        expect(row).to_have_text(
            "inactive: interfaces ge-0/0/2 (deactivated in the source; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_contain_text(
            "is a statement the source had deactivated"
        )
        expect(mig.output).to_contain_text("10.0.0.1")
        expect(mig.output).not_to_contain_text("10.0.2.1")
        # Nothing here is a section to apply by hand, and the banner
        # does not say there is one.
        banner = page.locator('[data-testid="migrate-tier3-banner"]')
        expect(banner).to_contain_text("Statements the source held and did not run")
        expect(banner).not_to_contain_text("Operator must apply them manually")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)

    def test_a_config_with_none_has_no_such_sentence(
        self, page: Page, base_url: str
    ):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("juniper_junos")
        mig.pick_target("arista_eos")
        mig.fill_raw(
            "set system host-name r1\n"
            "set firewall family inet filter F term 1 then accept\n"
        )
        mig.submit_and_wait()
        expect(page.locator('[data-testid="migrate-tier3-banner"]')).to_be_visible()
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_count(0)

    def _translate(self, page: Page, text: str) -> MigratePage:
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("juniper_junos")
        mig.pick_target("arista_eos")
        mig.fill_raw(text)
        mig.submit_and_wait()
        return mig

    def test_sections_are_counted_and_it_is_not(
        self, page: Page, base_url: str
    ):
        """Both kinds of row in one banner.  The count is of the
        sections to apply by hand; the sentence is there for the
        other row."""
        self._translate(
            page,
            _JUNOS_DEACTIVATED + "set firewall family inet filter F term 1 then accept\n",
        )
        banner = page.locator('[data-testid="migrate-tier3-banner"]')
        expect(banner).to_contain_text("Tier-3 sections detected in source")
        expect(banner).to_contain_text("Operator must apply them manually")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_text("1")
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "inactive: interfaces ge-0/0/2 (deactivated in the source; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_text(
            "set firewall family inet filter F"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-2"]')).to_have_count(0)
        note = page.locator('[data-testid="migrate-tier3-inactive-note"]')
        expect(note).to_contain_text("not something to apply by hand")
        # A job with no held stanza is told nothing of one.
        expect(note).not_to_contain_text("preconfigure")

    def test_a_capture_pasted_with_its_prompt(self, page: Page, base_url: str):
        """As it leaves a terminal: the prompt and the command, what
        the device printed, the prompt again.  It was read as nothing;
        and the hierarchical form had no row for its filter."""
        mig = self._translate(page, "\n".join([
            "{master:0}",
            "admin@r1> show configuration",
            "## Last commit: 2024-01-01 00:00:00 UTC by admin",
            "version 21.4R3.15;",
            "system {", "    host-name r1;", "}",
            "interfaces {",
            "    ge-0/0/1 {", "        unit 0 {", "            family inet {",
            "                address 10.0.0.1/24;", "            }", "        }", "    }",
            "    inactive: ge-0/0/2 {", "        unit 0 {", "            family inet {",
            "                address 10.0.2.1/24;", "            }", "        }", "    }",
            "}",
            "firewall {", "    family inet {", "        filter F {", "            term 1 {",
            "                then accept;", "            }", "        }", "    }", "}",
            "", "{master:0}", "admin@r1> ", "",
        ]))
        expect(mig.output).to_contain_text("hostname r1")
        expect(mig.output).to_contain_text("10.0.0.1")
        expect(mig.output).not_to_contain_text("10.0.2.1")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_text("1")
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "inactive: interfaces ge-0/0/2 (deactivated in the source; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_text(
            "set firewall family inet filter F"
        )

    def test_a_statement_a_load_file_deletes(self, page: Page, base_url: str):
        mig = self._translate(page, "\n".join([
            "system {", "    host-name r1;", "}",
            "interfaces {",
            "    ge-0/0/1 {", "        mtu 9000;", "    }",
            "    delete: ge-0/0/2 {", "        mtu 1500;", "    }",
            "}", "",
        ]))
        expect(mig.output).to_contain_text("Ethernet1")
        expect(mig.output).not_to_contain_text("Ethernet2")
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "delete: interfaces ge-0/0/2 (marked for deletion in a load file; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_contain_text(
            "a load file marks for deletion"
        )
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)

    def test_a_stanza_held_for_absent_hardware(
        self, page: Page, base_url: str
    ):
        """IOS XR ``interface preconfigure``: listed as a statement
        the source held and did not run, beside a section, and not
        counted with it."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxr")
        mig.pick_target("arista_eos")
        mig.fill_raw(
            "!! IOS XR Configuration 7.5.2\nhostname xr1\n"
            "interface GigabitEthernet0/0/0/1\n ipv4 address 10.0.0.1 255.255.255.0\n!\n"
            "interface preconfigure TenGigE0/0/0/12\n description held-for-a-card\n!\n"
            "router bgp 65000\n!\nend\n"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("10.0.0.1")
        expect(mig.output).not_to_contain_text("held-for-a-card")
        expect(mig.output).not_to_contain_text("preconfigure")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_text("1")
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "router bgp 65000"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_text(
            "preconfigure: interface TenGigE0/0/0/12 "
            "(held for an interface the source does not have; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-2"]')).to_have_count(0)
        # The sentence for this kind of row is its own: a deactivated
        # statement is not something to apply by hand, and a held
        # stanza is, where the target is to hold the same.
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            "A line that begins preconfigure: is configuration an IOS XR router "
            "holds for an interface it does not have: it was not in force there, "
            "and is left out here for that reason. Write it on the target by hand "
            "only if the target is to hold configuration for the same hardware."
        )

    def test_a_sub_interface_with_no_tag(self, page: Page, base_url: str):
        """An EOS sub-interface that states no tag is not up on the
        switch: listed as a statement the source held and did not run,
        under a heading that says so, with a sentence of its own."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("arista_eos")
        mig.pick_target("cisco_iosxe_cli")
        mig.fill_raw(
            "hostname r1\n"
            "interface Ethernet1\n   no switchport\n!\n"
            "interface Ethernet1.7\n   ip address 10.0.7.1/24\n!\n"
            "interface Ethernet1.20\n   encapsulation dot1q vlan 20\n"
            "   ip address 10.0.20.1/24\n!\nend\n"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("10.0.20.1")
        expect(mig.output).not_to_contain_text("10.0.7.1")
        banner = page.locator('[data-testid="migrate-tier3-banner"]')
        expect(banner).to_contain_text("Statements the source held and did not run")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "untagged: interface Ethernet1.7 "
            "(states no 802.1Q tag, so the source passes no traffic on it; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            "A line that begins untagged: is a sub-interface that states no "
            "802.1Q tag, which the source device does not bring up: it was not "
            "in force there, and is left out here for that reason. Write it on "
            "the target by hand, with the tag it is to carry, only if it is to "
            "carry traffic there."
        )

    def test_a_dhcp_pool_of_a_server_that_is_not_enabled(self, page: Page, base_url: str):
        """An AOS-S pool on a switch that states no ``dhcp-server
        enable`` serves nothing there (the server is off by default): no
        pool in the output, and a row under the heading of statements
        the source held and did not run, with a sentence of its own."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("aruba_aoss")
        mig.pick_target("cisco_iosxe_cli")
        mig.fill_raw(
            'hostname "sw1"\n'
            'vlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-4\n'
            "   ip address 192.0.2.1 255.255.255.0\n   dhcp-server\n   exit\n"
            'dhcp-server pool "LAN"\n   network 192.0.2.0 255.255.255.0\n'
            "   range 192.0.2.100 192.0.2.199\n   exit\n"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("192.0.2.1")
        expect(mig.output).not_to_contain_text("ip dhcp pool")
        banner = page.locator('[data-testid="migrate-tier3-banner"]')
        expect(banner).to_contain_text("Statements the source held and did not run")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "disabled: dhcp-server pool LAN "
            "(the source's DHCP server is not enabled, so it serves nothing; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            _DISABLED_NOTE
        )

    def test_a_route_the_source_does_not_install(self, page: Page, base_url: str):
        """An IOS-XE route of administrative distance 255 is one the
        router does not install: no route in the output, and a row under
        the heading of statements the source held and did not run.  Its
        word begins a DHCP row too, so the sentence names each kind and
        points to the reason in the row's brackets."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe_cli")
        mig.pick_target("arista_eos")
        mig.fill_raw(
            "hostname r1\n"
            "interface GigabitEthernet1\n ip address 192.0.2.1 255.255.255.0\n!\n"
            "ip route 198.51.100.0 255.255.255.0 192.0.2.254 255\n!\nend\n"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("192.0.2.1")
        expect(mig.output).not_to_contain_text("198.51.100.0")
        banner = page.locator('[data-testid="migrate-tier3-banner"]')
        expect(banner).to_contain_text("Statements the source held and did not run")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "disabled: ip route 198.51.100.0/24 "
            "(a route of administrative distance 255, which the source does not "
            "install; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            _DISABLED_NOTE
        )

    def test_an_account_the_source_holds_disabled(self, page: Page, base_url: str):
        """An OPNsense account whose ``<disabled>`` is set is locked on
        the firewall: no account in the output, and a row that names no
        account, under the sentence every ``disabled:`` row has."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("opnsense")
        mig.pick_target("cisco_iosxe_cli")
        mig.fill_raw(
            "<opnsense><system><hostname>fw1</hostname>"
            "<user><name>fakeLocked</name><disabled>1</disabled>"
            "<password>$2y$10$fakeHashValue</password></user></system>"
            "<interfaces><lan><if>igb1</if><enable/><ipaddr>192.0.2.1</ipaddr>"
            "<subnet>24</subnet></lan></interfaces></opnsense>"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("192.0.2.1")
        expect(mig.output).not_to_contain_text("fakeLocked")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "disabled: system user (an account the source holds disabled, so no "
            "one logs in with it; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            _DISABLED_NOTE
        )

    def test_a_vxlan_interface_that_is_down(self, page: Page, base_url: str):
        """An AOS-CX ``interface vxlan`` that is down carries none of
        its VNIs: none in the output, and a row under the heading of
        statements the source held and did not run, with a sentence of
        its own."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("aruba_aoscx")
        mig.pick_target("arista_eos")
        mig.fill_raw(
            "hostname sw1\nvlan 11\n"
            "interface vlan 11\n    ip address 192.0.2.1/24\n"
            "interface vxlan 1\n    source ip 198.51.100.1\n    shutdown\n"
            "    vni 10011\n        vlan 11\n"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("192.0.2.1")
        expect(mig.output).not_to_contain_text("10011")
        banner = page.locator('[data-testid="migrate-tier3-banner"]')
        expect(banner).to_contain_text("Statements the source held and did not run")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "shutdown: interface vxlan 1 (a VXLAN interface the source holds "
            "shut, so it carries none of its VNIs; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            "A line that begins shutdown: is a VXLAN interface the source "
            "holds shut: it carried none of its VNIs there, and is left out "
            "here with them for that reason. Write it on the target by hand "
            "only if the overlay is to carry traffic there."
        )

    def test_a_junos_group_applied_nowhere(self, page: Page, base_url: str):
        """A Junos configuration group no ``apply-groups`` statement names
        is in force nowhere: nothing of it in the output, and one row
        under the heading of statements the source held and did not run,
        with a sentence of its own."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("juniper_junos")
        mig.pick_target("arista_eos")
        mig.fill_raw(
            "set system host-name r1\n"
            "set groups SPARE interfaces ge-0/0/3 unit 0 family inet address 198.51.100.9/24\n"
            "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("192.0.2.1")
        expect(mig.output).not_to_contain_text("198.51.100.9")
        banner = page.locator('[data-testid="migrate-tier3-banner"]')
        expect(banner).to_contain_text("Statements the source held and did not run")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "unapplied: groups SPARE (a configuration group no apply-groups "
            "statement names, which the source applies nowhere; not translated)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            "A line that begins unapplied: is a Junos configuration group "
            "that no apply-groups statement names: the source applied it "
            "nowhere, so nothing in it was in force there, and it is left "
            "out here for that reason. Write what it holds on the target by "
            "hand only if it is to be in force there."
        )

    def test_more_routes_than_are_listed(self, page: Page, base_url: str):
        """Past the rows a job lists, one row counts the rest, and it
        begins with the word of its kind.  For a route that word begins
        a DHCP row too, and the counting row has no reason in its
        brackets: the one sentence every ``disabled:`` row has covers
        it, and is given once."""
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe_cli")
        mig.pick_target("arista_eos")
        routes = "".join(
            f"ip route 10.{n // 256}.{n % 256}.0 255.255.255.0 192.0.2.254 255\n" for n in range(203)
        )
        mig.fill_raw(
            "hostname r1\n"
            "interface GigabitEthernet1\n ip address 192.0.2.1 255.255.255.0\n!\n"
            + routes + "!\nend\n"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("192.0.2.1")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-section-200"]')).to_have_text(
            "disabled: ... (3 more statements left out; not listed)"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-201"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            _DISABLED_NOTE
        )


class TestAnEntryStatedTwice:
    """A route the source states twice is written once, and the row
    that says so is neither a section to apply by hand nor a statement
    left out: it has a heading and a sentence of its own."""

    def test_a_route_stated_twice(self, page: Page, base_url: str):
        page.goto("/migrate")
        mig = MigratePage(page)
        page.wait_for_function(
            """() => document.querySelector(
                '[data-testid="migrate-source-select"]'
            ).options.length > 0"""
        )
        mig.pick_source("cisco_iosxe_cli")
        mig.pick_target("arista_eos")
        route = "ip route 198.51.100.0 255.255.255.0 192.0.2.254\n"
        mig.fill_raw(
            "hostname r1\n"
            "interface GigabitEthernet1\n ip address 192.0.2.1 255.255.255.0\n!\n"
            + route + route + "!\nend\n"
        )
        mig.submit_and_wait()
        expect(mig.output).to_contain_text("198.51.100.0")
        assert mig.output.inner_text().count("198.51.100.0") == 1
        banner = page.locator('[data-testid="migrate-tier3-banner"]')
        expect(banner).to_contain_text("Entries the source states more than once")
        expect(page.locator('[data-testid="migrate-tier3-count"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-section-0"]')).to_have_text(
            "stated twice: 1 entry(ies) equal in every field to one stated before "
            "(static_routes: 1): the device holds each once, and each is written once"
        )
        expect(page.locator('[data-testid="migrate-tier3-section-1"]')).to_have_count(0)
        expect(page.locator('[data-testid="migrate-tier3-inactive-note"]')).to_have_text(
            _TWICE_NOTE
        )
