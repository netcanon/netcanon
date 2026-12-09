"""
E2E tests for the Configs page's **Clean up old configs** panel, which
drives ``POST /api/v1/configs/prune``: a preview that deletes nothing, then
a delete of the rule that was previewed.

Every test narrows the rule to a host only it backs up, so the configs of
other tests are never in scope.  The hosts are dotted names with no hyphen:
the store spells a host back from its filename, where a dot is written as a
hyphen.  All selectors use data-testid attributes;
see tests/testid_reference.md.
"""
from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.helpers import _wait_for_job

pytestmark = pytest.mark.e2e


def _back_up(page: Page, host: str) -> None:
    resp = page.request.post(
        "/api/v1/backups/",
        data={
            "devices": [
                {
                    "type_key": "Cisco",
                    "host": host,
                    "credentials": {"username": "admin", "password": "pw"},
                }
            ]
        },
    )
    assert resp.ok
    _wait_for_job(page, resp.json()["id"])


def _stored(page: Page, host: str) -> list[str]:
    resp = page.request.get("/api/v1/configs/")
    assert resp.ok
    return [r["filename"] for r in resp.json() if r["host"] == host]


def _rows(page: Page, host: str):
    return page.locator('[data-testid="config-row"]').filter(
        has=page.locator('[data-testid="config-host"]', has_text=host)
    )


def _open_panel(page: Page) -> None:
    page.goto("/configs")
    page.locator('[data-testid="prune-toggle"]').click()
    expect(page.locator('[data-testid="prune-preview-btn"]')).to_be_visible()


class TestCleanUpOldConfigs:
    def test_preview_deletes_nothing_and_delete_keeps_the_newest(
        self, page: Page, base_url: str
    ):
        host = "newest.prune.e2e.test"
        _back_up(page, host)
        _back_up(page, host)
        before = _stored(page, host)
        assert len(before) >= 2

        _open_panel(page)
        page.locator('[data-testid="prune-keep-newest"]').fill("1")
        page.locator('[data-testid="prune-host"]').select_option(host)
        page.locator('[data-testid="prune-preview-btn"]').click()

        items = page.locator('[data-testid="prune-selected-item"]')
        expect(items).to_have_count(len(before) - 1)
        delete = page.locator('[data-testid="prune-delete-btn"]')
        expect(delete).to_be_visible()
        expect(delete).to_have_text(
            f"Delete {len(before) - 1} config" + ("" if len(before) == 2 else "s")
        )
        # The preview is a dry run: every config is still stored.
        assert sorted(_stored(page, host)) == sorted(before)

        delete.click()
        expect(page.locator('[data-testid="prune-summary"]')).to_contain_text(
            "Deleted"
        )
        expect(_rows(page, host)).to_have_count(1)
        after = _stored(page, host)
        assert len(after) == 1
        assert after[0] in before

    def test_a_change_to_the_rule_takes_delete_away(
        self, page: Page, base_url: str
    ):
        host = "change.prune.e2e.test"
        _back_up(page, host)
        _back_up(page, host)

        _open_panel(page)
        page.locator('[data-testid="prune-keep-newest"]').fill("1")
        page.locator('[data-testid="prune-host"]').select_option(host)
        page.locator('[data-testid="prune-preview-btn"]').click()
        delete = page.locator('[data-testid="prune-delete-btn"]')
        expect(delete).to_be_visible()

        page.locator('[data-testid="prune-keep-days"]').fill("30")
        expect(delete).to_be_hidden()
        expect(page.locator('[data-testid="prune-result"]')).to_be_hidden()
        assert len(_stored(page, host)) >= 2

    def test_a_rule_that_keeps_nothing_is_not_posted(
        self, page: Page, base_url: str
    ):
        host = "norule.prune.e2e.test"
        _back_up(page, host)
        _back_up(page, host)

        _open_panel(page)
        page.locator('[data-testid="prune-host"]').select_option(host)
        page.locator('[data-testid="prune-preview-btn"]').click()
        expect(page.locator('[data-testid="prune-result"]')).to_be_hidden()
        expect(page.locator('[data-testid="prune-delete-btn"]')).to_be_hidden()
        assert len(_stored(page, host)) >= 2
