"""
Reading what a page PAINTED, for E2E tests.

A class name is not a colour, and neither is a computed style.  The
theme's badge backgrounds are translucent tints, so an element's
``background-color`` says what was asked for and not what is on
screen: a tint laid over another tint is darker than either.  A test
that compared two computed colours once passed over a warning chip
whose text had a contrast of 2.7:1.

So a background is read here from a screenshot of the element, and a
token is turned into a colour by painting it on the same ground and
reading that.  A bar down an element's edge and a ring round it are
shadows, and are read the same way: a shadow no pixels wide has a
computed colour too.  Screenshots are decoded with the standard
library: the browser tier installs no imaging package.

Also here: the two helpers for the rename table's override lists,
whose target-port options are filled when a list is first used.
"""

from __future__ import annotations

import math
import struct
import zlib
from collections import Counter
from collections.abc import Iterable

from playwright.sync_api import Locator, Page

RGB = tuple[int, int, int]

#: How many times a box is measured before an element is said to have
#: none (each try waits two frames, and a tenth of a second after it).
_REMEASURE_TRIES = 50


def png_pixels(data: bytes) -> tuple[int, int, list[RGB]]:
    """Width, height and pixels of an 8-bit RGB / RGBA PNG that is not
    interlaced -- what a browser screenshot is."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    at = 8
    width = height = channels = 0
    packed: list[bytes] = []
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + length]
        at += 12 + length
        if kind == b"IHDR":
            width, height, depth, colour, _compress, _filter, interlace = struct.unpack(
                ">IIBBBBB", body
            )
            if depth != 8 or colour not in (2, 6) or interlace:
                raise ValueError(f"PNG kind not read here: depth {depth}, colour {colour}")
            channels = 3 if colour == 2 else 4
        elif kind == b"IDAT":
            packed.append(body)
        elif kind == b"IEND":
            break
    raw = zlib.decompress(b"".join(packed))
    stride = width * channels
    before = bytearray(stride)
    pixels: list[RGB] = []
    at = 0
    for _row in range(height):
        how = raw[at]
        line = bytearray(raw[at + 1:at + 1 + stride])
        at += 1 + stride
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            up = before[i]
            corner = before[i - channels] if i >= channels else 0
            if how == 1:
                line[i] = (line[i] + left) & 255
            elif how == 2:
                line[i] = (line[i] + up) & 255
            elif how == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif how == 4:
                guess = left + up - corner
                by_left, by_up, by_corner = abs(guess - left), abs(guess - up), abs(guess - corner)
                if by_left <= by_up and by_left <= by_corner:
                    nearest = left
                elif by_up <= by_corner:
                    nearest = up
                else:
                    nearest = corner
                line[i] = (line[i] + nearest) & 255
        pixels.extend(
            (line[x * channels], line[x * channels + 1], line[x * channels + 2])
            for x in range(width)
        )
        before = line
    return width, height, pixels


def shot(locator: Locator) -> bytes:
    """A screenshot of *locator*'s box, as a PNG.

    Not ``locator.screenshot()``.  The rename modal is ``position:
    fixed``, and what is above its table scrolls inside it; for an
    element in there the element screenshot returned another part of
    the page whenever the window was scrolled, or the element had
    first to be scrolled into view -- the box was measured in one
    place and captured in another.  Here the element is brought into
    view first, the window is at its top (so the page's coordinates
    are the viewport's, whichever the capture means), two frames are
    let pass, and the viewport is captured, cut to the box."""
    return locator.page.screenshot(clip=_box_in_view(locator))


def _box_in_view(locator: Locator) -> dict[str, float]:
    """*locator*'s box in the viewport, once it has been brought into
    view the way :func:`shot` describes.

    The page may draw the element again while the frames pass -- the
    rename table is drawn anew a frame or two after a plan comes back
    -- and the element first found is then out of the document, with
    a box of nothing, which the capture refuses.  So the locator is
    resolved and measured again until what it finds is in the
    document and has a box; an element that never has one fails in
    words."""
    for _ in range(_REMEASURE_TRIES):
        box = locator.evaluate(
            """async (el) => {
                el.scrollIntoView({block: 'nearest', inline: 'nearest', behavior: 'instant'});
                window.scrollTo(0, 0);
                await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
                const r = el.getBoundingClientRect();
                if (!el.isConnected || r.width === 0 || r.height === 0) return null;
                return {x: r.left, y: r.top, width: r.width, height: r.height};
            }"""
        )
        if box is not None:
            return box
        locator.page.wait_for_timeout(100)
    raise AssertionError(f"{locator} has no box in the page: it is not drawn, or is drawn again and again")


def _snapped(locator: Locator, around: int = 0) -> tuple[int, int, list[RGB]]:
    """Width, height and pixels of *locator*'s box as it is painted,
    with *around* more pixels on every side.  A box is laid out in
    fractions of a pixel and painted on whole ones, each edge rounded
    to the nearest: cut at the fraction, its first column could be
    its neighbour's last."""
    box = _box_in_view(locator)
    left, top = math.floor(box["x"] + 0.5), math.floor(box["y"] + 0.5)
    right = math.floor(box["x"] + box["width"] + 0.5)
    bottom = math.floor(box["y"] + box["height"] + 0.5)
    return png_pixels(locator.page.screenshot(clip={
        "x": left - around, "y": top - around,
        "width": right - left + 2 * around, "height": bottom - top + 2 * around,
    }))


def _commonest(pixels: Iterable[RGB]) -> RGB:
    return Counter(pixels).most_common(1)[0][0]


def painted_background(locator: Locator) -> RGB:
    """The colour painted behind *locator*'s content: the commonest
    pixel of a screenshot of its box.  Text and an outline cover the
    smaller part of any element this is used on."""
    _width, _height, pixels = png_pixels(shot(locator))
    return _commonest(pixels)


def painted_bar(locator: Locator) -> RGB | None:
    """The colour of the bar painted down *locator*'s leading edge, or
    None where there is none: its first column of pixels, unless that
    is the colour of the rest of it.  Not the computed ``box-shadow``,
    which has a colour whether or not it has a width."""
    width, height, pixels = _snapped(locator)
    edge = _commonest(pixels[row * width] for row in range(height))
    return None if alike(edge, _commonest(pixels)) else edge


def painted_ring(locator: Locator, reach: int = 3) -> RGB | None:
    """The colour of the ring painted round *locator*, outside its
    box, or None where there is none: the column of pixels beside its
    leading edge, unless the columns out to *reach* pixels are all
    that colour -- which is then the ground the element stands on.
    Read it with the focus elsewhere: a focus outline is drawn out
    there too."""
    width, height, pixels = _snapped(locator, around=reach)
    columns = [
        _commonest(pixels[row * width + at] for row in range(height))
        for at in range(reach)
    ]
    beside = columns[-1]
    return None if all(alike(column, beside) for column in columns) else beside


def painted_token(page: Page, ground: str, token: str) -> RGB:
    """What ``background: var(<token>)`` paints on the ground the
    element matching *ground* (a CSS selector) is drawn on: a probe is
    put inside it, read, and removed."""
    page.evaluate(
        """([ground, token]) => {
            const probe = document.createElement('div');
            probe.id = 'painted-token-probe';
            probe.style.cssText = 'width:40px;height:16px;background:var(' + token + ')';
            document.querySelector(ground).prepend(probe);
        }""",
        [ground, token],
    )
    try:
        return painted_background(page.locator("#painted-token-probe"))
    finally:
        # The ground may have been redrawn meanwhile and the probe
        # with it: then there is nothing to take out, and whatever
        # failed above is what the test should say.
        page.evaluate("document.getElementById('painted-token-probe')?.remove()")


def ink(locator: Locator) -> RGB:
    """The colour of *locator*'s text.  It must be opaque: then what
    was asked for is what is drawn."""
    red, green, blue, alpha = locator.evaluate(
        """(el) => {
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 1;
            const pen = canvas.getContext('2d', {willReadFrequently: true});
            pen.fillStyle = getComputedStyle(el).color;
            pen.fillRect(0, 0, 1, 1);
            return Array.from(pen.getImageData(0, 0, 1, 1).data);
        }"""
    )
    assert alpha == 255, "the text colour is translucent; read it from pixels instead"
    return (red, green, blue)


def token_ink(page: Page, token: str) -> RGB:
    """The colour ``color: var(<token>)`` resolves to on this page."""
    page.evaluate(
        """(token) => {
            const probe = document.createElement('span');
            probe.id = 'token-ink-probe';
            probe.style.color = 'var(' + token + ')';
            document.body.appendChild(probe);
        }""",
        token,
    )
    try:
        return ink(page.locator("#token-ink-probe"))
    finally:
        page.evaluate("document.getElementById('token-ink-probe').remove()")


def _luminance(colour: RGB) -> float:
    def linear(part: int) -> float:
        value = part / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(part) for part in colour)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: RGB, second: RGB) -> float:
    """The WCAG contrast ratio of two colours."""
    lighter, darker = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def alike(first: RGB, second: RGB, within: int = 2) -> bool:
    """Two painted colours that differ by no more than rounding."""
    return all(abs(a - b) <= within for a, b in zip(first, second, strict=True))


# ---------------------------------------------------------------------------
# The rename table's override lists
# ---------------------------------------------------------------------------


def override_options(page: Page, source: str) -> list[tuple[str, str]]:
    """``(value, text)`` of every option of *source*'s override list.

    The table makes a row's target-port options when the list is first
    used -- focused, or pressed -- so that two stacks of eight are not
    four hundred lists of four hundred options on every redraw.  This
    uses it the way a keyboard does."""
    override = page.locator(f'[data-testid="migrate-rename-override-{source}"]')
    override.focus()
    return [
        (value, text)
        for value, text in override.locator("option").evaluate_all(
            "els => els.map(e => [e.value, e.textContent])"
        )
    ]


def choose_override(page: Page, source: str, value: str) -> None:
    """Choose *value* in *source*'s override list (see
    :func:`override_options` for why it is focused first)."""
    override = page.locator(f'[data-testid="migrate-rename-override-{source}"]')
    override.focus()
    override.select_option(value=value)
