#!/usr/bin/env python
"""Hold the counts a pair's notes give to a run of the mesh.

A reason or a note in a cross-vendor expectation YAML may say what the
committed inputs show for its field, in one of a few fixed sentences::

    Measured over 8 cells: drifted on 3, preserved on 2, both sides
    empty on 3.

    NOT EXERCISED BY THIS CORPUS -- all 8 cells are empty on both sides

    Measured empty on both sides of all 8 cells: ...

    Preserved on all 5 cells that populate it.

    Preserved on 5 of 8 cells; no cell drifts.

    Preserved on 2 of 8 cells, and empty on both sides on the other 6.

    Preserved on 3 of 8 cells. On 2 further cells the whole `interfaces`
    list drifted at once (records added or dropped), ...

    Preserved on 3 of 8 cells. On the other 5 the whole `interfaces`
    list drifted at once (records added or dropped), ...

The numbers are counts of the reconciliation's cells for that pair and
field, by the disposition each cell records for the field: ``drifted``,
``preserved`` and ``trivially_preserved`` (both sides empty).  The last
two sentences say more: that every drifted cell is a drift of the whole
list, which the reconciler files as ``STRUCTURAL_ONLY`` against another
field of it.  The numbers go stale when an input is added or a codec
changes, and nothing in the sentence says so, so
``tests/integration/test_cross_mesh_ci_guard.py`` compares them with its
own run, and this script writes them again.

It reads as well the sentences that give one count or two::

    Preserved on 6 of 8 cells.          Drifts on 2 of 8 cells.
    Preserved on all 8 cells.           Drifts on all 8 cells.
    Preserved on all 5 populated cells (or "cells that populate it").
    Drifts on 2 of the 5 populated cells (or "cells that populate it").
    Drifted on 2 of 5 committed cells that populate it, preserved on 3.
    Drifted on 2 committed cells that populate it.
    Preserved on all 5 cells that carry IPv6.
    Drifts on all 3 cells with bundles.
    Empty on all 8 cells.
    Not populated on any of the 8 cells.
    Not populated on this pair (0 of 8 cells).

"All 8 cells" is every cell of the pair, and "populated" the cells on
which the field is not empty on both sides.  "All 5 cells" followed by
a clause (``that``, ``which``, ``whose``, ``carrying``, ``with``,
``where``) is read as the populated cells: "preserved on all 5 cells
that carry IPv6" is true where the field is preserved on 5 cells and
drifts on none, and "drifts on all 3 cells with bundles" where it
drifts on 3 and is preserved on none.  A clause that counts more cells
than populate the field ("all 4 cells that carry an SNMP block", of a
contact set on 3) is untrue in that reading; say it as "preserved on 3
of 7 cells, and empty on both sides on the other 4".  A sentence that
says the field drifts is untrue of a field that drifts on none, and
one that says it is preserved untrue of a field preserved on none.  A
count of some of the cells with a clause ("on 2 of 5 cells that carry
data for this field"), or a count of the cells that populate another
field ("the 4 cells that populate SNMP"), is none of these, and
nothing reads it.
Nor is a sentence in a comment line read: a comment holds no field.

A count of cells that none of these sentences holds ("STRUCTURAL_ONLY
on the 4 cells with a VLAN") goes stale with nothing to say so.
:func:`unread_counts` finds each one, and
``tests/unit/audit/test_refresh_measured_counts.py`` pins how many each
pair's notes give, compared for equality: a new one fails until it is
written as a sentence this script reads (or the pin is raised, which is
then a line of the diff), and one taken out fails until its pin is
lowered.

A sentence that the run shows to be false whatever its numbers -- "every
cell is empty" of a field some cell is not empty on, "no cell drifts" of
a field that drifts, "the whole list drifted" of a drift the reconciler
does not file as the list's -- is named, never rewritten, and the script
exits 1.  Rewrite it by hand: the reason around it may rest on it.

Usage (from the repo root)::

    # Say which sentences are stale; exit 1 if any is.
    python tools/refresh_measured_counts.py

    # Write the numbers of the run into them.
    python tools/refresh_measured_counts.py --write

    # Read a reconciliation already made, rather than run the mesh.
    python tools/refresh_measured_counts.py --archive \\
        tests/fixtures/real/_phase4_runs/<timestamp>.json

It writes nothing but the expectation YAMLs, and in them only the digits
of these sentences, and ``cell`` or ``cells`` after a number it writes
(not where a plural verb follows, as in ``all 1 cells are``), and
``populates`` or ``populate`` after that: the other
words, the line breaks and the indentation stay as they
were.  A count that moves from or to ``drifted on 0`` can make
the rest of a reason wrong (it may name the cells that drifted), so read
the reason of each one that moves before committing.
"""

from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

_REPO_ROOT = Path(__file__).resolve().parents[1]
_EXPECTATIONS_DIR = _REPO_ROOT / "tests" / "fixtures" / "cross_vendor_expectations"

#: A key of ``per_field_expectation``: two spaces in, quoted or not.
_FIELD_KEY = re.compile(
    r"""^  (?P<q>["']?)(?P<key>[^\s"'#][^"'\r\n]*?)(?P=q):[ \t]*(?:\#.*)?\r?$""",
    re.MULTILINE,
)

#: A number of cells in words of a note's own: "4 cells", "the 9
#: committed cells", "on those 7 populated cells".  Where no sentence of
#: ``SHAPES`` holds it, nothing reads it (:func:`unread_counts`).  The
#: look-behind starts it at the first digit of a number, and the words
#: between are at most two.
_A_CELL_COUNT = re.compile(r"(?<![\w.])\d+(?:\s+[a-z-]+){0,2}?\s+cells?\b")

_CLASSES = ("drifted", "preserved", "trivially_preserved")
#: The reconciler's class for a drift of a whole list, filed against
#: one field of it (its owner) and not against each of the others.
_STRUCTURAL = "STRUCTURAL_ONLY"


class Run(NamedTuple):
    """One field's cells in a run, by the disposition each records."""

    cells: int
    drifted: int
    preserved: int
    empty: int
    #: drifted cells the reconciler files as a drift of the whole list.
    structural: int


#: After "N cells" in a sentence that counts every cell of the pair:
#: no clause that picks some of them out ("on all 4 cells that carry an
#: SNMP block" counts some of them).
_EVERY = r"(?!\s+(?:that|which|whose|carrying|with|where)\b)"


def _whole_list(run: Run, m: re.Match[str], field: str) -> bool:
    """Every drifted cell is a drift of the list the sentence names."""
    return (
        run.drifted > 0
        and run.structural == run.drifted
        and field.startswith(m.group("list") + "[]")
    )


class Shape(NamedTuple):
    """A sentence that gives counts, and when it is true of a run."""

    name: str
    #: Any run of white space (a line break and the indentation of a
    #: folded YAML scalar included) may stand between its words.
    pattern: re.Pattern[str]
    #: The groups that hold numbers, in the order ``numbers`` gives them.
    groups: tuple[str, ...]
    #: The numbers the run gives the sentence, or ``None`` if it is not
    #: true of the run whatever its numbers.
    numbers: Callable[[Run, re.Match[str], str], tuple[int, ...] | None]


SHAPES: tuple[Shape, ...] = (
    Shape(
        "measured",
        re.compile(
            r"Measured\s+over\s+(?P<n>\d+)\s+(?P<n_word>cells?):\s*drifted\s+on\s+(?P<d>\d+),"
            r"\s*preserved\s+on\s+(?P<p>\d+),\s*(?:and\s+)?both\s+sides\s+empty"
            r"\s+on\s+(?P<e>\d+)"
        ),
        ("n", "d", "p", "e"),
        lambda r, m, f: (r.cells, r.drifted, r.preserved, r.empty),
    ),
    Shape(
        "all empty",
        # "all 1 cells are" stays as it is written: the verb is plural.
        re.compile(r"all\s+(?P<n>\d+)\s+cells?\s+are\s+empty\s+on\s+both\s+sides"),
        ("n",),
        lambda r, m, f: (r.cells,) if r.drifted == r.preserved == 0 else None,
    ),
    Shape(
        "empty of all",
        # "... of all 7 cells that carry an SNMP block" counts some cells.
        re.compile(
            r"[Ee]mpty\s+on\s+both\s+sides\s+of\s+all\s+(?P<n>\d+)\s+(?P<n_word>cells?)"
            r"(?!\s+that\b)"
        ),
        ("n",),
        lambda r, m, f: (r.cells,) if r.drifted == r.preserved == 0 else None,
    ),
    Shape(
        "all that populate it",
        re.compile(
            r"[Pp]reserved\s+on\s+all\s+(?P<p>\d+)\s+(?:(?:committed\s+)?cells?\s+that"
            r"\s+populate\s+(?:it|them)|populated\s+cells?)\b"
        ),
        ("p",),
        lambda r, m, f: (r.preserved,) if r.drifted == 0 < r.preserved else None,
    ),
    Shape(
        "no cell drifts",
        re.compile(
            r"[Pp]reserved\s+on\s+(?P<p>\d+)\s+of\s+(?P<n>\d+)\s+(?P<n_word>cells?);"
            r"\s+no\s+cell\s+drifts"
        ),
        ("p", "n"),
        lambda r, m, f: (r.preserved, r.cells) if r.drifted == 0 else None,
    ),
    Shape(
        "empty on the other",
        re.compile(
            r"[Pp]reserved\s+on\s+(?P<p>\d+)\s+of\s+(?P<n>\d+)\s+(?P<n_word>cells?),\s+and"
            r"\s+empty\s+on\s+both\s+sides\s+on\s+the\s+other\s+(?P<e>\d+)"
        ),
        ("p", "n", "e"),
        lambda r, m, f: (r.preserved, r.cells, r.empty) if r.drifted == 0 else None,
    ),
    Shape(
        "further cells",
        re.compile(
            r"[Pp]reserved\s+on\s+(?P<p>\d+)\s+of\s+(?P<n>\d+)\s+(?P<n_word>cells?)\.\s+On"
            r"\s+(?P<d>\d+)\s+further\s+(?P<d_word>cells?)\s+the\s+whole"
            r"\s+`(?P<list>[^`\s]+)`\s+list\s+drifted\s+at\s+once"
        ),
        ("p", "n", "d"),
        lambda r, m, f: (
            (r.preserved, r.cells, r.drifted) if _whole_list(r, m, f) else None
        ),
    ),
    Shape(
        "the other",
        re.compile(
            r"[Pp]reserved\s+on\s+(?P<p>\d+)\s+of\s+(?P<n>\d+)\s+(?P<n_word>cells?)\.\s+On"
            r"\s+the\s+other\s+(?P<d>\d+)\s+the\s+whole\s+`(?P<list>[^`\s]+)`"
            r"\s+list\s+drifted\s+at\s+once"
        ),
        ("p", "n", "d"),
        lambda r, m, f: (
            (r.preserved, r.cells, r.drifted)
            if _whole_list(r, m, f) and r.preserved + r.drifted == r.cells
            else None
        ),
    ),
    Shape(
        "preserved on P of N",
        re.compile(
            r"[Pp]reserved(?:\s+verbatim|\s+exactly)?\s+on\s+(?P<p>\d+)\s+of"
            r"\s+(?P<n>\d+)\s+(?P<n_word>cells?)\b" + _EVERY
            # Not the three above, which say more.
            + r"(?!;\s+no\s+cell\s+drifts)(?!,\s+and\s+empty\s+on\s+both\s+sides)"
            r"(?!\.\s+On\s+(?:\d+\s+further|the\s+other)\s)"
        ),
        ("p", "n"),
        lambda r, m, f: (r.preserved, r.cells) if r.preserved else None,
    ),
    Shape(
        "drifts on D of N",
        re.compile(
            r"[Dd]rift(?:s|ed)\s+on\s+(?P<d>\d+)\s+of\s+(?P<n>\d+)\s+(?P<n_word>cells?)\b"
            + _EVERY
        ),
        ("d", "n"),
        lambda r, m, f: (r.drifted, r.cells) if r.drifted else None,
    ),
    Shape(
        "drifts on D of the populated",
        re.compile(
            r"[Dd]rift(?:s|ed)\s+on\s+(?P<d>\d+)\s+of\s+(?:the\s+)?(?P<m>\d+)\s+"
            r"(?:populated\s+cells?|(?:committed\s+)?cells?\s+that\s+populate\s+it)\b"
            r"(?!,\s+preserved\s+on\s+\d)"
        ),
        ("d", "m"),
        lambda r, m, f: (r.drifted, r.drifted + r.preserved) if r.drifted else None,
    ),
    Shape(
        "drifted on D of the populated, preserved on P",
        re.compile(
            r"[Dd]rift(?:s|ed)\s+on\s+(?P<d>\d+)\s+of\s+(?:the\s+)?(?P<m>\d+)\s+"
            r"(?:committed\s+)?cells?\s+that\s+populate\s+it,\s+preserved\s+on"
            r"\s+(?P<p>\d+)"
        ),
        ("d", "m", "p"),
        lambda r, m, f: (
            (r.drifted, r.drifted + r.preserved, r.preserved) if r.drifted else None
        ),
    ),
    Shape(
        "drifted on every populated",
        re.compile(
            r"[Dd]rift(?:s|ed)\s+on\s+(?P<d>\d+)\s+committed\s+(?P<d_word>cells?)\s+that"
            r"\s+(?P<d_verb>populates?)\s+it\b"
        ),
        ("d",),
        lambda r, m, f: (r.drifted,) if r.drifted and not r.preserved else None,
    ),
    Shape(
        "preserved on all",
        re.compile(r"[Pp]reserved\s+on\s+all\s+(?P<n>\d+)\s+cells?\b" + _EVERY),
        ("n",),
        lambda r, m, f: (r.cells,) if r.preserved == r.cells else None,
    ),
    Shape(
        "drifts on all",
        re.compile(r"[Dd]rift(?:s|ed)\s+on\s+all\s+(?P<n>\d+)\s+cells?\b" + _EVERY),
        ("n",),
        lambda r, m, f: (r.cells,) if r.drifted == r.cells else None,
    ),
    # "On all 5 cells that carry IPv6": the clause is read as naming the
    # cells that populate the field (not "that populate it", above).
    Shape(
        "preserved on all that",
        re.compile(
            r"[Pp]reserved\s+on\s+all\s+(?P<p>\d+)\s+(?:committed\s+)?cells?\s+"
            r"(?!that\s+populate\s+(?:it|them)\b)"
            r"(?:that|which|whose|carrying|with|where)\b"
        ),
        ("p",),
        lambda r, m, f: (r.preserved,) if r.drifted == 0 < r.preserved else None,
    ),
    Shape(
        "drifts on all that",
        re.compile(
            r"[Dd]rift(?:s|ed)\s+on\s+all\s+(?P<d>\d+)\s+(?:committed\s+)?cells?\s+"
            r"(?:that|which|whose|carrying|with|where)\b"
        ),
        ("d",),
        lambda r, m, f: (r.drifted,) if r.preserved == 0 < r.drifted else None,
    ),
    Shape(
        "empty on all",
        re.compile(r"[Ee]mpty\s+on\s+all\s+(?P<n>\d+)\s+cells?\b" + _EVERY),
        ("n",),
        lambda r, m, f: (r.cells,) if r.drifted == r.preserved == 0 else None,
    ),
    Shape(
        "not populated on any",
        re.compile(
            r"[Nn]ot\s+populated\s+on\s+any\s+of\s+the\s+(?P<n>\d+)\s+(?P<n_word>cells?)\b"
        ),
        ("n",),
        lambda r, m, f: (r.cells,) if r.drifted == r.preserved == 0 else None,
    ),
    Shape(
        "not populated on this pair",
        re.compile(
            r"[Nn]ot\s+populated\s+on\s+this\s+pair\s+\(0\s+of\s+(?P<n>\d+)\s+"
            r"(?P<n_word>cells?)\)"
        ),
        ("n",),
        lambda r, m, f: (r.cells,) if r.drifted == r.preserved == 0 else None,
    ),
)


def _load_tool(mod_name: str, rel_path: str):
    path = _REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(mod_name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def run_cells() -> list[dict[str, Any]]:
    """Run the mesh and the reconciliation in-process; return its cells.

    The same calls the CI guard makes: nothing is written under
    ``tests/fixtures/real/``.
    """
    rfm = _load_tool("run_full_mesh_measured", "tools/run_full_mesh.py")
    recon = _load_tool(
        "run_phase4_reconciliation_measured", "tools/run_phase4_reconciliation.py"
    )
    mesh = rfm.run_full_mesh()
    with tempfile.TemporaryDirectory() as tmp:
        mesh_json = Path(tmp) / "mesh.json"
        mesh_json.write_text(json.dumps(mesh), encoding="utf-8")
        return recon.run_reconciliation(mesh_json)["cells"]


def counts(cells: list[dict[str, Any]]) -> dict[tuple[str, str, str], Counter]:
    """Count each (source, target, field)'s cells by their disposition.

    A drifted cell the reconciler files as ``STRUCTURAL_ONLY`` is counted
    under that name as well.
    """
    out: dict[tuple[str, str, str], Counter] = {}
    for cell in cells:
        for field, var in (cell.get("field_variances") or {}).items():
            key = (cell["source_codec"], cell["target_codec"], field)
            c = out.setdefault(key, Counter())
            c[var["actual"]] += 1
            if var["actual"] == "drifted" and var.get("variance") == _STRUCTURAL:
                c[_STRUCTURAL] += 1
    return out


def run_numbers(c: Counter) -> Run:
    """The :class:`Run` of one field's :func:`counts`.

    Raises:
        ValueError: a cell of the field has a disposition the sentences
            have no word for, so their numbers could not add up.
    """
    other = set(c) - set(_CLASSES) - {_STRUCTURAL}
    if other:
        raise ValueError(f"cells with no word in the sentence: {sorted(other)}")
    return Run(
        sum(c[k] for k in _CLASSES), *(c[k] for k in _CLASSES), c[_STRUCTURAL]
    )


def _in_a_comment(text: str, at: int) -> bool:
    """Whether *at* is on a comment line of the YAML *text*.

    A comment is ``#`` and a space; a line of a scalar may begin with an
    issue's number (``#461 every ...``), and is no comment.
    """
    line = text[text.rfind("\n", 0, at) + 1:at].lstrip()
    return line[:1] == "#" and line[1:2] in ("", " ", "\t")


def _sentences(text: str) -> list[tuple[Shape, re.Match[str]]]:
    found = sorted(
        (
            (shape, m)
            for shape in SHAPES
            for m in shape.pattern.finditer(text)
            if not _in_a_comment(text, m.start())
        ),
        key=lambda sm: sm[1].start(),
    )
    for (_, a), (_, b) in itertools.pairwise(found):
        if b.start() < a.end():
            raise ValueError(f"two sentences overlap: {a.group(0)!r} {b.group(0)!r}")
    return found


def unread_counts(text: str) -> list[tuple[str | None, str]]:
    """The counts of cells in *text* that no sentence of ``SHAPES`` holds.

    A note may give a count of cells in words of its own ("STRUCTURAL_ONLY
    on the 4 cells with a VLAN"), or count some of the cells ("on 2 of 5
    cells that carry data").  This script does not refresh such a count
    and the guard does not hold it to a run, so it goes stale with
    nothing to say so.  ``tests/unit/audit/test_refresh_measured_counts.py``
    holds how many the committed YAMLs give, a number that may fall and
    never rise.

    Args:
        text: an expectation YAML's text.

    Returns:
        For each such count, in the order of the text: the field key it
        stands under (``None`` above the first), and its words, white
        space made single.  A count on a comment line is not one.
    """
    keys = [(m.start(), m.group("key")) for m in _FIELD_KEY.finditer(text)]
    held = [m.span() for _, m in _sentences(text)]
    found: list[tuple[str | None, str]] = []
    k = h = 0
    field = None
    for m in _A_CELL_COUNT.finditer(text):
        at = m.start()
        while k < len(keys) and keys[k][0] <= at:
            field = keys[k][1]
            k += 1
        while h < len(held) and held[h][1] <= at:
            h += 1
        if h < len(held) and held[h][0] <= at:
            continue
        if _in_a_comment(text, at):
            continue
        found.append((field, " ".join(m.group(0).split())))
    return found


def refresh_text(
    text: str, source: str, target: str, live: dict[tuple[str, str, str], Counter]
) -> tuple[str, list[str], list[str]]:
    """Return *text* with each sentence's numbers those of *live*.

    Args:
        text: the YAML file's text, line endings as they are on disk.
        source: the pair's source codec.
        target: the pair's target codec.
        live: :func:`counts` of a run.

    Returns:
        The new text; one line for each sentence whose numbers moved; and
        one line for each sentence that the run shows to be false whatever
        its numbers, which is left as it was.

    Raises:
        ValueError: a sentence stands under no field key, or under a field
            the run has no cell of; or two sentences overlap.
    """
    keys = [(m.start(), m.group("key")) for m in _FIELD_KEY.finditer(text)]
    pieces: list[str] = []
    moved: list[str] = []
    false: list[str] = []
    last = 0
    for shape, m in _sentences(text):
        field = None
        for pos, key in keys:
            if pos > m.start():
                break
            field = key
        if field is None:
            raise ValueError(f"{source}__{target}: a sentence under no field key")
        c = live.get((source, target, field))
        if c is None:
            raise ValueError(f"{source}__{target} {field}: the run has no cell of it")
        run = run_numbers(c)
        said = tuple(int(m.group(g)) for g in shape.groups)
        new = shape.numbers(run, m, field)
        if new is None:
            false.append(
                f"{source}__{target} {field}: {shape.name!r} says {said}; the run"
                f" has {run.cells} cells, drifted on {run.drifted} ({run.structural}"
                f" of the whole list), preserved on {run.preserved}, both sides"
                f" empty on {run.empty}"
            )
            continue
        edits: dict[str, int | str] = dict(zip(shape.groups, new, strict=True))
        for g, v in list(edits.items()):
            # The noun after a number agrees with it: "1 cell", "2 cells".
            if f"{g}_word" in m.re.groupindex:
                edits[f"{g}_word"] = "cell" if v == 1 else "cells"
            # And the verb after the noun: "1 cell that populates".
            if f"{g}_verb" in m.re.groupindex:
                verb = m.group(f"{g}_verb").removesuffix("s")
                edits[f"{g}_verb"] = verb + "s" if v == 1 else verb
        if all(m.group(g) == str(v) for g, v in edits.items()):
            continue
        words = [
            f"{m.group(g)!r} -> {v!r}" for g, v in edits.items()
            if g.endswith(("_word", "_verb")) and m.group(g) != v
        ]
        moved.append(
            f"{source}__{target} {field}: {said} -> {new}"
            if said != new
            else f"{source}__{target} {field}: {', '.join(words)}"
        )
        for g in sorted(edits, key=m.start):
            pieces.append(text[last:m.start(g)])
            pieces.append(str(edits[g]))
            last = m.end(g)
    pieces.append(text[last:])
    return "".join(pieces), moved, false


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rewrite the numbers")
    parser.add_argument(
        "--archive", type=Path,
        help="a reconciliation JSON with its cells (tests/fixtures/real/_phase4_runs/<ts>.json)",
    )
    args = parser.parse_args(argv)
    if args.archive:
        cells = json.loads(args.archive.read_text(encoding="utf-8")).get("cells")
        if not cells:
            parser.error(f"{args.archive} holds no cells (latest.json is slimmed)")
    else:
        cells = run_cells()
    live = counts(cells)
    moved_all: list[str] = []
    false_all: list[str] = []
    for path in sorted(_EXPECTATIONS_DIR.glob("*.yaml")):
        source, target = path.stem.split("__")
        with path.open(encoding="utf-8", newline="") as fh:
            text = fh.read()
        new, moved, false = refresh_text(text, source, target, live)
        moved_all.extend(moved)
        false_all.extend(false)
        if new != text and args.write:
            with path.open("w", encoding="utf-8", newline="") as fh:
                fh.write(new)
    for line in moved_all:
        print(line)
    for line in false_all:
        print(f"FALSE {line}")
    verb = "rewritten" if args.write else "stale"
    print(f"{len(moved_all)} sentence(s) {verb}, {len(false_all)} false", file=sys.stderr)
    return 1 if false_all or (moved_all and not args.write) else 0


if __name__ == "__main__":
    sys.exit(main())
