"""
E2E tests for ``tests/e2e/drawn.py`` itself: where a box is measured.

A page that draws an element again while a test reads it -- the rename
table is drawn anew a frame or two after a plan comes back -- leaves the
test holding an element out of the document, whose box is nothing, and
the capture of a box of nothing is refused: the E2E job failed so in
about half of its runs.  The helpers measure the element the locator
finds now, and say so when there is none.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests.e2e import drawn

pytestmark = pytest.mark.e2e


def test_an_element_drawn_again_is_measured_where_it_now_is(page: Page) -> None:
    page.set_content('<div id="row" style="width:40px;height:20px;background:#c00"></div>')
    # The element is replaced in the frame after the helper brings it into
    # view -- while the helper waits, as the rename table is -- so what the
    # helper first holds is out of the document when it measures.  The
    # element put in its place is wider, and has no such hook.
    page.evaluate(
        """() => {
            const row = document.getElementById('row');
            row.scrollIntoView = function (...how) {
                HTMLElement.prototype.scrollIntoView.apply(this, how);
                requestAnimationFrame(() => {
                    const again = document.createElement('div');
                    again.id = 'row';
                    again.style.cssText = 'width:120px;height:20px;background:#c00';
                    row.replaceWith(again);
                });
            };
        }"""
    )
    box = drawn._box_in_view(page.locator("#row"))
    assert (round(box["width"]), round(box["height"])) == (120, 20)


def test_an_element_with_no_box_is_said_to_have_none(
    page: Page, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(drawn, "_REMEASURE_TRIES", 3)
    page.set_content('<div id="row" style="display:none">not drawn</div>')
    with pytest.raises(AssertionError, match="has no box in the page"):
        drawn._box_in_view(page.locator("#row"))
