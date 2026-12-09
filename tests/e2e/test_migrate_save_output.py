"""E2E: "Save as stored config" on the Migrate page.

A translation's output is kept as a stored config under the host the
operator gives, and the Configs page lists it marked as translated.  The
live server's configs folder is shared by the session, so each test takes
away what it saved.
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.helpers import MigratePage

pytestmark = pytest.mark.e2e

_IOSXE_CLI = (
    "hostname edge-1\n"
    "!\n"
    "interface GigabitEthernet1/0/1\n"
    " description uplink\n"
    " no switchport\n"
    " ip address 10.1.1.1 255.255.255.0\n"
    "!\n"
    "end\n"
)


def _translate(page: Page, target: str = "juniper_junos") -> MigratePage:
    page.goto("/migrate")
    mig = MigratePage(page)
    page.wait_for_function(
        """() => document.querySelector(
            '[data-testid="migrate-source-select"]'
        ).options.length > 0"""
    )
    mig.pick_source("cisco_iosxe_cli")
    mig.pick_target(target)
    mig.fill_raw(_IOSXE_CLI)
    mig.submit_and_wait()
    expect(page.locator('[data-testid="migrate-output-section"]')).to_be_visible()
    return mig


def _filenames(page: Page) -> set[str]:
    return {c["filename"] for c in page.request.get("/api/v1/configs/").json()}


class TestSaveAsStoredConfig:
    def test_the_output_is_saved_and_listed_as_translated(self, page: Page, base_url: str) -> None:
        _translate(page)
        before = _filenames(page)
        form = page.locator('[data-testid="migrate-save-output-form"]')
        expect(form).to_be_hidden()
        page.locator('[data-testid="migrate-save-output-btn"]').click()
        expect(form).to_be_visible()
        page.locator('[data-testid="migrate-save-host-input"]').fill("10.20.0.1")
        page.locator('[data-testid="migrate-save-confirm-btn"]').click()
        link = page.locator('[data-testid="migrate-save-config-link"]')
        expect(link).to_have_text(re.compile(r"^Juniper_10-20-0-1_\S+\.cfg$"))
        expect(form).to_be_hidden()
        filename = link.inner_text()
        try:
            assert _filenames(page) - before == {filename}
            saved = page.request.get(f"/api/v1/configs/{filename}").text()
            shown = page.locator('[data-testid="migrate-output"]').text_content() or ""
            assert "edge-1" in saved and saved.strip() == shown.strip()
            link.click()
            page.wait_for_url(re.compile(r"/configs#"))
            row = page.locator(f'[data-testid="config-row"][data-filename="{filename}"]')
            expect(row.locator('[data-testid="config-translated-badge"]')).to_have_text("translated")
            expect(row.locator('[data-testid="config-device-type"]')).to_have_text("Juniper")
            expect(row.locator('[data-testid="config-host"]')).to_have_text("10.20.0.1")
        finally:
            page.request.delete(f"/api/v1/configs/{filename}")

    def test_cancel_saves_nothing_and_a_new_translation_hides_the_form(
        self, page: Page, base_url: str,
    ) -> None:
        mig = _translate(page)
        before = _filenames(page)
        form = page.locator('[data-testid="migrate-save-output-form"]')
        page.locator('[data-testid="migrate-save-output-btn"]').click()
        page.locator('[data-testid="migrate-save-host-input"]').fill("10.20.0.2")
        page.locator('[data-testid="migrate-save-cancel-btn"]').click()
        expect(form).to_be_hidden()
        assert _filenames(page) == before
        page.locator('[data-testid="migrate-save-output-btn"]').click()
        expect(form).to_be_visible()
        mig.submit_and_wait()
        expect(form).to_be_hidden()

    def test_output_with_no_device_type_is_refused_in_words(self, page: Page, base_url: str) -> None:
        _translate(page, target="dell_os10")
        before = _filenames(page)
        page.locator('[data-testid="migrate-save-output-btn"]').click()
        page.locator('[data-testid="migrate-save-host-input"]').fill("10.20.0.3")
        page.locator('[data-testid="migrate-save-confirm-btn"]').click()
        expect(page.locator('[data-testid="toast"]')).to_contain_text("has no device type to be stored under")
        expect(page.locator('[data-testid="migrate-save-result"]')).to_be_hidden()
        assert _filenames(page) == before

    def test_a_proxy_that_passes_no_save_is_said_in_words(self, page: Page, base_url: str) -> None:
        # The public demo's proxy answers a route it does not pass with a bare 404.
        _translate(page)
        page.route(
            "**/api/v1/configs/",
            lambda route: route.fulfill(status=404, body="")
            if route.request.method == "POST" else route.continue_(),
        )
        page.locator('[data-testid="migrate-save-output-btn"]').click()
        page.locator('[data-testid="migrate-save-host-input"]').fill("10.20.0.4")
        page.locator('[data-testid="migrate-save-confirm-btn"]').click()
        expect(page.locator('[data-testid="toast"]')).to_contain_text(
            "This server does not store configs (HTTP 404)."
        )
        expect(page.locator('[data-testid="migrate-save-result"]')).to_be_hidden()
