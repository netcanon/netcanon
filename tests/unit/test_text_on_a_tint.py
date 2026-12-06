"""Text in a feedback colour meets WCAG AA (4.5:1) in every theme.

A status badge, a toast, a banner, a note of the migrate page or a row
of its rename table lays a translucent tint of a feedback colour over
the page (the design spec's ``rgba(var(--nc-warn-rgb), .22)`` and the
like), and text in a feedback colour is drawn on it, or on a tint
another rule lays: a flag in a tinted row, a red count on an amber
banner.  Drawn in the feedback colour itself such text was below AA,
as low as 3.4:1 (amber on its tint, in the light mode).  Text in a
feedback colour is now drawn in a ``--feedback-*-text`` token of
``base.html``: the feedback colour mixed toward the ink, darker in the
light mode and lighter in the dark, so that the hue still says which.

Which ground a text lies on is decided by markup and script as much as
by CSS, so no list of rules can be shown complete.  The two halves
here need none:

* every text token is measured on every tint over every ground of the
  page, and on every opaque ground, for every theme of the pinned
  design spec in both modes, from the token values resolved as the
  browser resolves them;
* no template, partial, inline style or script string draws text in a
  raw feedback colour (``color: var(--badge-*-fg)``); a border, a bar
  or a background keeps it, being no text.

See also: ARCHITECTURE.md "Theming (unified design language)";
``netcanon/templates/_vendor/README.md`` for the pinned files.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_TEMPLATES = _ROOT / "netcanon" / "templates"
_VENDOR = _TEMPLATES / "_vendor"
_AA = 4.5

_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_DECL = re.compile(r"(--[\w-]+)\s*:\s*([^;]+?)\s*;")
#: Text drawn in a raw feedback colour: the ``color`` property itself,
#: not ``border-color`` or ``background-color``.
_RAW_TEXT = re.compile(r"(?<![-\w])color\s*:\s*var\(\s*--(?:badge-[a-z]+-fg|alert-info-fg)\b")
_MODES = ("light", "dark")
#: The grounds of the page: every surface token of the compat layer
#: (``--surface``, ``--surface-alt``, ``--surface-elev``, ...) is one of these.
_GROUNDS = ("--nc-bg", "--nc-surface", "--nc-surface-2")


def _css(text: str) -> str:
    """*text* without its comments (a comment in front of a selector
    would be read as part of it)."""
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def _styles(path: Path) -> str:
    """The CSS of *path*'s ``<style>`` blocks (a block's text holds no
    ``<style``: one named in a script or a comment opens nothing)."""
    blocks = re.findall(r"<style[^>]*>((?:(?!<style).)*?)</style>", path.read_text(encoding="utf-8"), re.S)
    return _css("\n".join(blocks))


def _blocks(css: str) -> dict[str, dict[str, str]]:
    """Selector -> its custom properties, blocks of one selector merged
    in order (an ``@media`` wrapper is read through, as the inner
    block's own selector)."""
    out: dict[str, dict[str, str]] = {}
    for selector, body in _RULE.findall(css):
        key = " ".join(selector.split())
        out.setdefault(key, {}).update(dict(_DECL.findall(body)))
    return out


_UI = _blocks(_css((_VENDOR / "netcanon-ui.css").read_text(encoding="utf-8")))
_COMPAT = _blocks(_css((_VENDOR / "compat-netcanon.css").read_text(encoding="utf-8")))
_BASE = _blocks(_styles(_TEMPLATES / "base.html"))
_THEMES = sorted(re.findall(r'^\[data-nc-theme="([a-z]+)"\]$', "\n".join(_UI), re.M))
_TEXT_TOKENS = sorted(t for t in _BASE.get(":root", {}) if re.fullmatch(r"--feedback-[a-z]+-text", t))
_TINTS = sorted(t for t in _COMPAT[":root[data-nc-theme]"] if re.fullmatch(r"--(?:badge-[a-z]+|alert-info)-bg", t))


def _tokens(mode: str, theme: str) -> dict[str, str]:
    """Every custom property as it stands on <html> for *mode* and *theme*,
    later layers over earlier, as their specificity and order decide."""
    layers = [_BASE.get(":root", {}), _UI[":root"], _UI.get(f'[data-nc-theme="{theme}"]', {})]
    if mode == "dark":
        layers += [_UI['[data-nc-mode="dark"]'], _UI.get(f'[data-nc-mode="dark"][data-nc-theme="{theme}"]', {})]
    layers.append(_COMPAT[":root[data-nc-theme]"])
    tokens: dict[str, str] = {}
    for layer in layers:
        tokens.update(layer)
    return tokens


def _split_args(text: str) -> list[str]:
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i].strip())
            start = i + 1
    parts.append(text[start:].strip())
    return parts


def _colour(value: str, tokens: dict[str, str]) -> tuple[tuple[float, ...], float]:
    """(rgb, alpha) of a CSS colour value made of the forms the pinned
    files and the templates use."""
    value = value.strip()
    if value.startswith("#") and len(value) == 7:
        return tuple(float(int(value[i:i + 2], 16)) for i in (1, 3, 5)), 1.0
    if value.startswith("var("):
        name, *fallback = _split_args(value[4:-1])
        if name in tokens:
            return _colour(tokens[name], tokens)
        assert fallback, f"{name} is defined nowhere"
        return _colour(fallback[0], tokens)
    if value.startswith("rgba("):
        args = _split_args(value[5:-1])
        channels = args[0]
        while channels.startswith("var("):
            channels = tokens[channels[4:-1].strip()]
        return tuple(float(c) for c in channels.split(",")), float(args[1])
    if value.startswith("color-mix("):
        space, first, second = _split_args(value[10:-1])
        assert space == "in srgb", value
        a_text, share = first.rsplit(" ", 1)
        p = float(share.rstrip("%")) / 100
        a, a_alpha = _colour(a_text, tokens)
        b, b_alpha = _colour(second, tokens)
        assert a_alpha == b_alpha == 1.0, value
        return tuple(p * x + (1 - p) * y for x, y in zip(a, b)), 1.0
    raise AssertionError(f"a colour form this test does not read: {value!r}")


def _over(colour: tuple[tuple[float, ...], float], ground: tuple[float, ...]) -> tuple[float, ...]:
    rgb, alpha = colour
    return tuple(alpha * c + (1 - alpha) * g for c, g in zip(rgb, ground))


def _luminance(rgb: tuple[float, ...]) -> float:
    def channel(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ratio(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _worst(colour: str, mode: str, theme: str) -> tuple[float, str]:
    """The lowest contrast of text in *colour*, over every ground and
    every tint on every ground, with the ground it was found on."""
    tokens = _tokens(mode, theme)
    found = []
    for page in _GROUNDS:
        ground = _colour(f"var({page})", tokens)[0]
        text = _over(_colour(colour, tokens), ground)
        found.append((_ratio(text, ground), page))
        for tint in _TINTS:
            tinted = _over(_colour(f"var({tint})", tokens), ground)
            text = _over(_colour(colour, tokens), tinted)
            found.append((_ratio(text, tinted), f"{tint} on {page}"))
    return min(found)


def _sources() -> list[Path]:
    """Every file the templates are made of, the pinned ones aside."""
    return sorted(
        p for p in _TEMPLATES.rglob("*")
        if p.is_file() and p.suffix in {".html", ".js", ".css"} and _VENDOR not in p.parents
    )


def test_what_is_measured_is_found() -> None:
    """The readers find the tokens, the tints and the themes -- a
    reader that finds nothing passes every case below."""
    assert len(_THEMES) >= 10, _THEMES
    assert _TEXT_TOKENS == [
        "--feedback-danger-text", "--feedback-info-text", "--feedback-muted-text",
        "--feedback-ok-text", "--feedback-warn-text",
    ]
    assert len(_TINTS) == 6, _TINTS
    assert len(_sources()) > 10


def test_the_light_and_dark_blocks_say_the_same() -> None:
    """A token is declared in both of base.html's theme blocks, as the
    theming rules ask, and alike: the modes differ in what it mixes."""
    dark = _BASE['[data-theme="dark"]']
    for token in _TEXT_TOKENS:
        assert dark.get(token) == _BASE[":root"][token], token


def test_the_measurement_sees_the_old_defect() -> None:
    """Amber text on its own tint, as the rules drew it before,
    measures 3.4:1 on the surface in the light mode: what the bug
    said, painted."""
    tokens = _tokens("light", "indigo")
    page = _colour("var(--nc-surface)", tokens)[0]
    tint = _over(_colour("var(--badge-partial-bg)", tokens), page)
    ratio = _ratio(_over(_colour("var(--badge-partial-fg)", tokens), tint), tint)
    assert 3.3 < ratio < 3.5, ratio


@pytest.mark.parametrize("mode", _MODES)
def test_every_text_token_meets_aa_on_every_ground(mode: str) -> None:
    low = []
    for theme in _THEMES:
        for token in _TEXT_TOKENS:
            ratio, ground = _worst(f"var({token})", mode, theme)
            if ratio < _AA:
                low.append(f"{ratio:.2f} {theme} {token} on {ground}")
    assert not low, "\n".join(low)


def test_no_text_is_drawn_in_a_raw_feedback_colour() -> None:
    """Text in a feedback colour is drawn in a ``--feedback-*-text``
    token, wherever it is written: a rule, an inline style, a script
    string."""
    found = []
    for path in _sources():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _RAW_TEXT.search(line):
                found.append(f"{path.relative_to(_TEMPLATES)}:{number}: {line.strip()}")
    assert not found, "\n".join(found)


def test_the_check_of_the_source_sees_a_raw_colour() -> None:
    """The check above finds the forms it is for, and leaves a border."""
    for text in (
        ".x { color:var(--badge-partial-fg); }",
        "style=\"color: var(--alert-info-fg)\"",
        ".y { color: var(--badge-completed-fg, #22863a); }",
    ):
        assert _RAW_TEXT.search(text), text
    for text in ("border-color:var(--badge-failed-fg)", "background-color: var(--badge-partial-fg)"):
        assert not _RAW_TEXT.search(text), text
