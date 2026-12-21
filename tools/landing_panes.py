"""Whether the landing page's hero panes are what ``netcanon demo`` prints.

``site/index.html`` prints two panes and says, above each, that it is the
unedited output of a ``netcanon demo`` command.  A pane shows the demo's
input, its output, its advisories and its Tier-3 list, each a section of
the printout, whole; it leaves out the scenario's description, the
interface-name translations and the closing lines, and leaves out nothing
of a section it shows.

Two callers ask the question of two printouts:

* the unit tests (``tests/unit/tools/test_demo.py``), of what the source
  tree prints, on every change;
* the release leg's ``printed-commands`` job (``.gitlab-ci.yml``), of what
  the image a release has just published prints::

      python tools/landing_panes.py pairs            # the pairs the page prints
      python tools/landing_panes.py check DIRECTORY  # DIRECTORY/<pair>.txt

``check`` exits 1 where a pane is not its printout, where a printout is
missing, and where the page has no pane at all.  It needs the standard
library and nothing of the product, so it runs where only the page is.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

PAGE = Path(__file__).resolve().parent.parent / "site" / "index.html"

RULE = "=" * 72
CLAIM = "This pane is the unedited output of:"
TIER3 = "Tier-3 sections detected but NOT translated"
ADVISORIES = "Advisories"

#: A pair as the demo names one: what a job puts into a file name.
_PAIR = re.compile(r"[a-z0-9_]+__[a-z0-9_]+")


def sections(printout: str) -> dict[str, str]:
    """The demo's printout cut at its rules: each title, and the lines
    under it up to the next rule, without the blank lines it ends with."""
    lines = printout.splitlines()
    found: dict[str, str] = {}
    at = 0
    while at + 2 < len(lines):
        if lines[at] == RULE and lines[at + 2] == RULE:
            end = at + 3
            while end < len(lines) and lines[end] != RULE:
                end += 1
            found[lines[at + 1]] = "\n".join(lines[at + 3 : end]).rstrip()
            at = end
        else:
            at += 1
    return found


def _text(fragment: str) -> str:
    """What a reader sees of a piece of the page: no tags, no entities."""
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).replace("\xa0", " ")


def _listed(fragment: str | None) -> list[str]:
    """The entries of a list the page writes one to a line, each after
    ``- `` and a ``<br>``."""
    if fragment is None:
        return []
    entries = (_text(entry).strip() for entry in fragment.split("<br>"))
    return [entry.removeprefix("- ") for entry in entries if entry]


def panes(page: str) -> dict[str, dict[str, object]]:
    """Each hero pane of *page*, by the pair its printed command names."""
    found: dict[str, dict[str, object]] = {}
    for chunk in page.split('<div class="pane pane-')[1:]:
        shown, _, rest = chunk.partition('<div class="repro">')
        repro = rest.partition("</div>")[0]
        commands = [_text(c) for c in re.findall(r"<code>(.*?)</code>", repro, re.S)]
        pairs = {m.group(1) for c in commands for m in [re.search(r"demo --pair (\S+)$", c.strip())] if m}
        banner = re.search(r'<div class="banner"><strong>(.*?)</strong>(.*?)</div>', shown, re.S)
        advisory = re.search(r'<p class="advisory"><strong>(.*?)</strong>(.*?)</p>', shown, re.S)
        found[",".join(sorted(pairs))] = {
            "labels": [_text(label) for label in re.findall(r'<p class="pane-label">(.*?)</p>', shown, re.S)],
            "blocks": [_text(b) for b in re.findall(r"<pre[^>]*><code>(.*?)</code></pre>", shown, re.S)],
            "banner": None if banner is None else _text(banner.group(1)),
            "items": _listed(None if banner is None else banner.group(2)),
            "advisory": None if advisory is None else _text(advisory.group(1)),
            "advisories": _listed(None if advisory is None else advisory.group(2)),
            "claim": CLAIM in _text(repro),
            "commands": commands,
        }
    return found


def _printed(cut: dict[str, str], title: str) -> list[str]:
    """The entries of a section the demo prints one to a line."""
    return [line.strip().removeprefix("- ") for line in cut.get(title, "").splitlines()]


def disagreements(pane: dict[str, object], printout: str) -> list[str]:
    """Where *pane* is not the demo's *printout*: each a sentence."""
    cut = sections(printout)
    shown = [title for title in cut if title.startswith(("INPUT (", "OUTPUT ("))]
    problems = []
    if pane["labels"] != shown:
        problems.append(f"labels {pane['labels']} are not the printout's {shown}")
    for label, block in zip(pane["labels"], pane["blocks"], strict=False):
        if label in cut and block != cut[label]:
            problems.append(f"the block under {label!r} is not that section of the printout")
    if len(pane["blocks"]) != len(pane["labels"]):
        problems.append(f"{len(pane['blocks'])} blocks under {len(pane['labels'])} labels")
    for title, heading, entries in ((TIER3, "banner", "items"), (ADVISORIES, "advisory", "advisories")):
        printed = _printed(cut, title)
        if pane[heading] != (title if printed else None) or pane[entries] != printed:
            problems.append(f"the {heading} {pane[heading]!r} {pane[entries]} is not the printout's {printed}")
    if not pane["claim"]:
        problems.append("the pane does not say it is the unedited output")
    return problems


def problems_in(page: str, directory: Path) -> list[str]:
    """What is wrong with *page* against ``<directory>/<pair>.txt``: each
    a sentence that names the pane."""
    found = panes(page)
    if not found:
        return ["the page has no pane"]
    said = []
    for pair, pane in found.items():
        if not _PAIR.fullmatch(pair):
            said.append(f"a pane's printed commands name {pair!r}, which is no one pair")
            continue
        printout = directory / f"{pair}.txt"
        if not printout.is_file():
            said.append(f"{pair}: there is no printout")
            continue
        said += [f"{pair}: {what}" for what in disagreements(pane, printout.read_text(encoding="utf-8"))]
    return said


def main(argv: list[str] | None = None) -> int:
    """Print the page's pairs, or check it against printouts."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    what = parser.add_subparsers(dest="what", required=True)
    what.add_parser("pairs", help="the pair of each pane, one a line")
    check = what.add_parser("check", help="hold each pane to DIRECTORY/<pair>.txt")
    check.add_argument("directory", type=Path)
    asked = parser.parse_args(argv)

    page = PAGE.read_text(encoding="utf-8")
    if asked.what == "pairs":
        pairs = list(panes(page))
        wrong = [pair for pair in pairs if not _PAIR.fullmatch(pair)]
        if wrong or not pairs:
            print(f"ERROR: the page's panes name {pairs}", file=sys.stderr)
            return 1
        print("\n".join(pairs))
        return 0
    problems = problems_in(page, asked.directory)
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    if not problems:
        print(f"{len(panes(page))} panes are what was printed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
