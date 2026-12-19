#!/usr/bin/env python
"""
Search for parse work that grows faster than the NUMBER of a config's stanzas.

A config is whatever was pasted, and a real one is long.  A parser's
handler runs once per line; one that looks through everything the
earlier lines made (``next(r for r in intent.routes if ...)``,
``any(...)``, ``name in a_list``, a dict rebuilt from a list) costs
the square of the lines.  Nothing about one such line is slow, so no
pattern-level check sees it: it shows only when a stanza is written
many times.

What this does
--------------
For every public codec and every committed capture detection gives it,
it takes each **unit** of the capture -- a line, or a line and the
more-indented lines under it -- and rebuilds the capture with that
unit written N times in place:

* ``A`` -- identically (a block header that is repeated);
* ``B`` -- with a counter in the unit's first line (many records of
  one kind);
* ``C`` -- with a counter in the first line and in every line under
  it that holds a number;
* ``D`` -- with a counter in the first line, and every line under it
  that holds a number left out: records that lack what the captures'
  records state (a VXLAN device with no VNI), which a handler can
  gather in a list of their own.  A block whose nested block opens on
  a line with a number is then unbalanced, and refused quickly: the
  variant finds nothing there.

It reads more than the captures of a codec: every other public
codec's captures as well, each translated onto it as a job with no port
map would be (``run_plan_with_checked_names``).  That is text in the
codec's own grammar with a line for what another platform's configs
hold, which its own captures may have none of -- a VyOS VXLAN device
from an EOS capture, an OPNsense lease that does not end from an IOS-XE
one.  A unit whose shape a capture, or an earlier translation, has
given already is not grown again, so a translation costs only the
shapes it adds.  ``--no-translated`` reads the captures alone.

And it grows two KINDS of line together, since a handler that looks,
for each line of one kind, through what the lines of another made
costs the product of the two, and either kind written many times
alone is quick.  The top-level lines of a capture are read as paths
of their first words, numbers taken out (``snmp-server view V``,
``set snmp v0 usm``), and a RouterOS section (``/ip pool``) begins the
path of each line under it.  Two kinds whose paths agree and then part
(``snmp-server view`` and ``snmp-server user``; ``ip pool`` and ``ip
dhcp-server network``) are a pair: the first unit of each is written N
times in place --

* ``B+B`` -- each with a counter;
* ``A+B`` and ``B+A`` -- one identically, the other with a counter
  (a view's line that every user's group reads, written again).

It parses the result at N = ``--small`` (``--pair-small`` for a pair:
the product of two kinds overtakes the cost of reading each line only
when each kind has hundreds of lines) and at four times that.  A
unit whose time grows by more than ``--steep`` and passes ``--floor``
seconds is read again (the quicker of two readings); if it still
does, it is read at sixteen times ``--small``, and reported if the
growth went on.  (A reading of six seconds or more is not followed
by a longer one: the unit is reported on the two.)

What this is not
----------------
A proof.  It reaches the stanzas the captures hold, and those a
translation onto the codec writes, in the variants above, at the sizes
given.  A handler for a line no capture has and no translation writes
(a form only an operator types: a device's own words for what no
other platform states) is not reached; nor is a cost that needs two kinds of line to grow
together where the two are not top-level lines whose paths agree and
then part -- two kinds inside one block (a VRF and a VLAN under
``router bgp``; every statement of a config written in braces, as the
committed VyOS inputs are, so none of them gives a pair), two kinds
that share no first word, or a kind past the first twelve after one
path (NX-OS ``logging level`` has ninety: those are counted and said,
not paired) -- nor one whose constant is too small to pass the floor
at these sizes.  The fixed cases found
with it are pinned in ``tests/unit/test_untrusted_text_cost.py``; run
this when a parser's handler changes, or a codec is added.

It also does not look at what a config expands TO.  A port or VLAN
range (``1-4094``) is a few bytes that parse to thousands of entries;
that cost is the size of what was asked for, and is not reported here
unless it also grows faster than the number of lines.  So a counter
never ends a range: written as ``20-<n>``, each record would ask for
more than the one before it, and the ask would grow with the square of
the count whatever the handler does (it takes the range's place).

Operator usage
--------------

    python tools/stanza_cost_search.py
    python tools/stanza_cost_search.py --codec arista_eos --small 800
    python tools/stanza_cost_search.py --codec cisco_iosxe_cli --kinds two
    python tools/stanza_cost_search.py --codec vyos --no-translated

Prints one line per codec and one per flagged unit; exits 1 if any
unit was flagged.  It takes minutes: it parses every unit of every
capture, and every pair of kinds, several times.  A full run (every
public codec, ``--kinds both``, the default four workers) over the
committed inputs took 18 minutes on 2026-12-08, at a peak of about half a
gigabyte across its processes, and flagged nothing (before ``D`` and
the translations were added).  With them it took 75 minutes on
2026-12-19, at a peak of about 650 MB, and flagged only the four NX-OS
range ends a counter no longer takes.  ``--kinds one``
grows one unit at a time only, ``--kinds two`` pairs only.
"""

from __future__ import annotations

import argparse
import logging
import multiprocessing
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

#: Lines that close a block at the indentation of its first line.
_CLOSERS = ("}", "next", "end", "!", "exit", "</", "exit-address-family", "exit-vrf", "quit")
_NOT_A_CAPTURE = {".md", ".json", ".yaml", ".yml", ".py", ".pyc"}
_LAST_NUMBER = re.compile(r"\d+(?!.*\d)")
_LAST_WORD = re.compile(r"([\w.\-]+)([^\w]*)$")
#: A block longer than this is a section of a config, not a stanza.
_LONGEST_BLOCK = 60
#: How many of a line's first words are its path (:func:`kinds`):
#: enough for ``set service snmp v0 user`` beside ``... group``.
_KIND_WORDS = 5
#: How many kinds after one path are paired with one another, in the
#: order the capture first has them.  The rest are counted and said:
#: the pairs are the square of the kinds, and NX-OS ``logging level``
#: alone has ninety.
_MOST_BRANCHES = 12
#: How two kinds are written together: each with a counter, and one
#: identically beside the other with a counter.
_TOGETHER = ("BB", "AB", "BA")
#: A RouterOS section: ``/`` and then a word.
_SECTION = re.compile(r"/[A-Za-z]")


@dataclass(frozen=True)
class Finding:
    codec: str
    capture: str
    first_line: int
    lines: int
    variant: str
    unit: str
    seconds: tuple[float, float, float | None]
    #: The first line of the second unit, for two kinds grown together.
    with_line: int = 0

    def __str__(self) -> str:
        low, high, top = self.seconds
        third = "" if top is None else f", {top:.2f}s"
        beside = f" with line {self.with_line}" if self.with_line else ""
        return (
            f"{self.codec} | {self.capture} line {self.first_line} (+{self.lines - 1}){beside} | "
            f"{self.variant} | {self.unit[:110 if beside else 70]} | {low:.3f}s, {high:.3f}s{third}"
        )


def captures() -> dict[str, list[tuple[str, str]]]:
    """Codec name to ``(path, text)`` for every committed capture
    detection gives that codec, smallest first."""
    from netcanon.services.migration_detect import detect_codec

    found: dict[str, list[tuple[str, str]]] = {}
    for path in sorted((REPO_ROOT / "tests" / "fixtures").rglob("*")):
        if not path.is_file() or path.suffix.lower() in _NOT_A_CAPTURE:
            continue
        if not 200 < path.stat().st_size < 60_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        hits = detect_codec(text)
        if hits:
            found.setdefault(hits[0].codec, []).append((path.relative_to(REPO_ROOT).as_posix(), text))
    for texts in found.values():
        texts.sort(key=lambda item: len(item[1]))
    return found


def translated(name: str, sources: dict[str, list[tuple[str, str]]]) -> list[tuple[str, str]]:
    """``(label, text)`` for each capture of every other codec in
    *sources*, translated onto *name* as a job with no port map would
    be: text in *name*'s grammar with a line for what another platform's
    configs hold.  A capture whose job fails, or renders nothing, is
    left out.

    Args:
        name: The codec the texts are written for.
        sources: Codec name to ``(path, text)``, as :func:`captures`.
    """
    from netcanon.migration.codecs.registry import get_codec
    from netcanon.services.migration_pipeline import run_plan_with_checked_names

    target = get_codec(name)
    out: list[tuple[str, str]] = []
    # A job that fails logs why, with its traceback; here that is noise.
    logging.disable(logging.CRITICAL)
    try:
        for source in sorted(sources):
            if source == name:
                continue
            for path, text in sources[source]:
                try:
                    job = run_plan_with_checked_names(get_codec(source), target, text, port_rename_map={})
                except Exception:  # a job that fails gives the search no text to grow
                    continue
                if job.rendered:
                    out.append((f"{path} onto {name}", job.rendered))
    finally:
        logging.disable(logging.NOTSET)
    return out


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def units(text: str) -> tuple[list[str], list[tuple[int, int]]]:
    """The lines of *text*, and the ``(first, end)`` span of every unit:
    each line that says something, and each such line with the
    more-indented lines under it (and the line that closes them).  One
    span per shape -- two lines that differ only in their numbers are
    one unit."""
    lines = text.split("\n")
    seen: set[tuple[str, str]] = set()
    spans: list[tuple[int, int]] = []
    for first, line in enumerate(lines):
        if not line.strip():
            continue
        shape = re.sub(r"\d+", "0", line)
        if ("line", shape) not in seen:
            seen.add(("line", shape))
            spans.append((first, first + 1))
        depth = _indent(line)
        end = first + 1
        while end < len(lines) and (not lines[end].strip() or _indent(lines[end]) > depth):
            end += 1
        while end > first + 1 and not lines[end - 1].strip():
            end -= 1
        if end == first + 1:
            # Nothing under it but blank lines: a line, not a block.
            continue
        if end < len(lines) and _indent(lines[end]) == depth and lines[end].strip().startswith(_CLOSERS):
            end += 1
        if end - first <= _LONGEST_BLOCK:
            shape = re.sub(r"\d+", "0", "\n".join(lines[first:end]))
            if ("block", shape) not in seen:
                seen.add(("block", shape))
                spans.append((first, end))
    return lines, spans


def _numbered(line: str, number: int, cycle: int | None = None) -> str:
    """*line* with *number* in place of its last number, or after its
    last word if it has none.

    Where the last number ends a range (``20-30``), *number* takes the
    whole range's place.  A counter at a range's end makes each record
    a longer range than the one before it, so what the text asks for
    grows with the square of the count however the handler reads it:
    that is the size of what was asked for, counted and limited
    (``limits.charge``), and not a handler's cost.
    """
    value = number if cycle is None else number % cycle + 1
    last = _LAST_NUMBER.search(line)
    if last:
        before = line[: last.start()]
        if before.endswith("-"):
            start = len(before) - 1
            while start and before[start - 1].isdigit():
                start -= 1
            if start < len(before) - 1:
                return line[:start] + str(value) + line[last.end():]
        return line[: last.start()] + str(value) + line[last.end():]
    word = _LAST_WORD.search(line)
    if word and word.group(1) not in ("next", "end", "exit"):
        return line[: word.start(1)] + word.group(1) + str(value) + word.group(2)
    return line


def _written(unit: list[str], count: int, variant: str) -> list[str]:
    """The lines *unit* written *count* times, as *variant* says."""
    if variant == "A":
        return unit * count
    body = []
    closes_in_xml = len(unit) > 1 and unit[-1].strip().startswith("</")
    for number in range(1, count + 1):
        body.append(_numbered(unit[0], number))
        for position, line in enumerate(unit[1:], start=1):
            if closes_in_xml and position == len(unit) - 1:
                body.append(_numbered(line, number))
            elif variant == "C" and re.search(r"\d", line):
                body.append(_numbered(line, number, 250))
            elif variant == "D" and re.search(r"\d", line):
                continue
            else:
                body.append(line)
    return body


def _variants(unit: list[str]) -> tuple[str, ...]:
    """The ways *unit* is written again: ``A`` and ``B`` for a line;
    ``C`` as well for a block, and ``D`` for a block a line of which,
    under its first, holds a number (for any other, ``D`` is ``B``)."""
    if len(unit) == 1:
        return ("A", "B")
    if any(re.search(r"\d", line) for line in unit[1:]):
        return ("A", "B", "C", "D")
    return ("A", "B", "C")


def written_again(lines: list[str], span: tuple[int, int], count: int, variant: str) -> str:
    """The text with the unit at *span* written *count* times in place."""
    first, end = span
    return "\n".join([*lines[:first], *_written(lines[first:end], count, variant), *lines[end:]])


def kinds(text: str) -> tuple[list[str], dict[tuple[str, ...], dict[str, tuple[int, int]]]]:
    """The lines of *text*, and its top-level lines as a tree of words.

    Each top-level line that begins with a letter is a path of its first
    ``_KIND_WORDS`` words, their numbers taken out (``snmp-server view
    V``, ``interface Ethernet0/0``, ``set snmp v0 usm``).  A line that
    begins with ``/`` and a word (a RouterOS section) is no path of its
    own: its words begin the path of each line after it (``ip pool``).

    Returns:
        The lines, and each path of one word or more to the words that
        follow it, in the order the capture first has them, each to the
        span of the first unit that goes that way: the line, or the
        block it opens where that is a unit (:func:`units`).
    """
    lines, spans = units(text)
    blocks = {first: (first, end) for first, end in spans if end - first > 1}
    section: list[str] = []
    tree: dict[tuple[str, ...], dict[str, tuple[int, int]]] = {}
    for index, line in enumerate(lines):
        if not line.strip() or _indent(line):
            continue
        said = line.split()
        if _SECTION.match(said[0]):
            section = [re.sub(r"\d+", "0", word.lstrip("/")) for word in said if "=" not in word]
            continue
        if not said[0][:1].isalpha():
            continue  # a comment, a line that closes a block, a banner's text
        path = [*section, *(re.sub(r"\d+", "0", word) for word in said)][:_KIND_WORDS]
        span = blocks.get(index, (index, index + 1))
        for depth in range(1, len(path)):
            tree.setdefault(tuple(path[:depth]), {}).setdefault(path[depth], span)
    return lines, tree


def pairs_of_kinds(
    text: str,
) -> tuple[list[str], list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]], list[tuple[str, ...]]]:
    """The lines of *text*; each pair of kinds of its top-level lines
    whose paths agree and then part (:func:`kinds`); and the kinds not
    paired, past the first ``_MOST_BRANCHES`` after one path.

    Each pair is a key -- the path they agree on and the two words they
    part at -- and the spans of the first unit of each, in the order
    the capture has them.
    """
    lines, tree = kinds(text)
    pairs = []
    unpaired = []
    for path, after in tree.items():
        words = list(after)[:_MOST_BRANCHES]
        unpaired += [(*path, word) for word in list(after)[_MOST_BRANCHES:]]
        for position, one in enumerate(words):
            for other in words[position + 1:]:
                first, second = sorted((after[one], after[other]))
                if first[1] <= second[0]:
                    pairs.append(((*path, one, other), first, second))
    return lines, pairs, unpaired


def written_together(
    lines: list[str], first: tuple[int, int], second: tuple[int, int], count: int, variants: str,
) -> str:
    """The text with the unit at *first* written *count* times in place,
    as the first letter of *variants* says, and the unit at *second* --
    a span after it -- as the second letter says."""
    (a, b), (c, d) = first, second
    return "\n".join([
        *lines[:a], *_written(lines[a:b], count, variants[0]),
        *lines[b:c], *_written(lines[c:d], count, variants[1]), *lines[d:],
    ])


def _seconds(read: Callable[[str], object], text: str) -> float:
    started = time.perf_counter()
    try:
        read(text)
    except Exception:  # a codec may refuse the text; how long it took is the point
        pass
    return time.perf_counter() - started


def _judged(
    read: Callable[[str], object], make: Callable[[int], str], small: int,
    floor: float, steep: float, longest: float,
) -> tuple[float, float, float | None] | None:
    """The readings of ``make(small)``, ``make(4 * small)`` and, unless
    the second took *longest* seconds or more, ``make(16 * small)``,
    where the time grows faster than the count; ``None`` where not."""
    low_text = make(small)
    high_text = make(4 * small)
    low, high = _seconds(read, low_text), _seconds(read, high_text)
    if not (high > floor and high > steep * low):
        return None
    # One slow reading is the machine; read both again.
    low, high = min(low, _seconds(read, low_text)), min(high, _seconds(read, high_text))
    if not (high > floor and high > steep * low):
        return None
    # And the growth has to go on.  Small texts are noisy: a step that
    # looked steep and then levels off is not work that grows with the
    # square of the count.
    top = None
    if high < longest:
        top = _seconds(read, make(16 * small))
        if top <= steep * high:
            return None
    return low, high, top


def search(
    read: Callable[[str], object],
    texts: list[tuple[str, str]],
    *,
    codec: str = "",
    small: int = 500,
    floor: float = 0.08,
    steep: float = 6.5,
    longest: float = 6.0,
) -> Iterator[Finding]:
    """Every unit of *texts* whose reading grows faster than its count.

    Args:
        read: What is timed -- a codec's ``parse``.
        texts: ``(name, text)`` captures.
        codec: Named in the findings.
        small: The smaller count; the larger is four times it.
        floor: A reading under this many seconds is not judged.
        steep: The growth, for four times the count, that is too much.
            Linear work is 4; quadratic work is 16.
        longest: A reading of this many seconds is not followed by one
            of four times the count: the unit is reported on the two.
    """
    seen: set[str] = set()
    for name, text in texts:
        lines, spans = units(text)
        for span in spans:
            shape = re.sub(r"\d+", "0", "\n".join(lines[span[0]:span[1]]))
            if shape in seen:
                continue
            seen.add(shape)
            for variant in _variants(lines[span[0]:span[1]]):
                seconds = _judged(
                    read, lambda count, lines=lines, span=span, variant=variant: written_again(
                        lines, span, count, variant,
                    ),
                    small, floor, steep, longest,
                )
                if seconds is None:
                    continue
                yield Finding(
                    codec=codec, capture=Path(name).name, first_line=span[0] + 1, lines=span[1] - span[0],
                    variant=variant, unit=" / ".join(line.strip() for line in lines[span[0]:span[1]]),
                    seconds=seconds,
                )


def search_pairs(
    read: Callable[[str], object],
    texts: list[tuple[str, str]],
    *,
    codec: str = "",
    small: int = 1000,
    floor: float = 0.08,
    steep: float = 6.5,
    longest: float = 6.0,
    tally: dict[str, int] | None = None,
) -> Iterator[Finding]:
    """Every pair of kinds of line of *texts* whose reading, written
    together, grows faster than their count (:func:`pairs_of_kinds`).

    Args are those of :func:`search`, and:
        tally: Where to count the pairs grown (``pairs``) and the kinds
            not paired (``unpaired``), when given.
    """
    seen: set[tuple[str, ...]] = set()
    left: set[tuple[str, ...]] = set()
    counts = tally if tally is not None else {}
    for name, text in texts:
        lines, pairs, unpaired = pairs_of_kinds(text)
        left.update(unpaired)
        counts["unpaired"] = len(left)
        for key, first, second in pairs:
            if key in seen:
                continue
            seen.add(key)
            counts["pairs"] = counts.get("pairs", 0) + 1
            for variants in _TOGETHER:
                seconds = _judged(
                    read,
                    lambda count, lines=lines, first=first, second=second, variants=variants: written_together(
                        lines, first, second, count, variants,
                    ),
                    small, floor, steep, longest,
                )
                if seconds is None:
                    continue
                yield Finding(
                    codec=codec, capture=Path(name).name, first_line=first[0] + 1, lines=first[1] - first[0],
                    variant="+".join(variants),
                    unit=" + ".join(
                        " / ".join(line.strip() for line in lines[span[0]:span[1]]) for span in (first, second)
                    ),
                    seconds=seconds, with_line=second[0] + 1,
                )


def _one_codec(
    job: tuple[str, int, int, float, float, str, bool],
) -> tuple[str, int, list[Finding], str]:
    name, small, pair_small, floor, steep, which, with_translations = job
    from netcanon.migration.codecs.registry import get_codec

    read = get_codec(name).parse
    every = captures()
    texts = every.get(name, [])
    own = len(texts)
    if with_translations:
        texts = texts + translated(name, every)
    found: list[Finding] = []
    said = f", {len(texts) - own} translation(s) onto it" if with_translations else ""
    if which in ("one", "both"):
        found += search(read, texts, codec=name, small=small, floor=floor, steep=steep)
    if which in ("two", "both"):
        tally: dict[str, int] = {}
        found += search_pairs(read, texts, codec=name, small=pair_small, floor=floor, steep=steep, tally=tally)
        said += (
            f"; {tally.get('pairs', 0)} pair(s) of kinds grown together, "
            f"{tally.get('unpaired', 0)} kind(s) past the first {_MOST_BRANCHES} after a path not paired"
        )
    return name, own, found, said


def main(argv: list[str] | None = None) -> int:
    from netcanon.migration.codecs.registry import list_public_codecs

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--codec", action="append", help="a codec to search (default: every public codec)")
    parser.add_argument("--small", type=int, default=500, help="the smaller count (default 500)")
    parser.add_argument(
        "--pair-small", type=int, default=1000, help="the smaller count for two kinds together (default 1000)",
    )
    parser.add_argument("--floor", type=float, default=0.08, help="seconds a reading must take to be judged")
    parser.add_argument("--steep", type=float, default=6.5, help="growth for four times the count that is too much")
    parser.add_argument(
        "--kinds", choices=("one", "two", "both"), default="both",
        help="grow one unit at a time, two kinds of line together, or both (default)",
    )
    parser.add_argument(
        "--translated", action=argparse.BooleanOptionalAction, default=True,
        help="read every other codec's captures translated onto each codec as well (default)",
    )
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)

    names = args.codec or list_public_codecs()
    jobs = [
        (name, args.small, args.pair_small, args.floor, args.steep, args.kinds, args.translated)
        for name in names
    ]
    flagged: list[Finding] = []
    with multiprocessing.Pool(min(args.workers, len(jobs))) as pool:
        for name, count, found, said in pool.imap_unordered(_one_codec, jobs):
            print(f"{name}: {count} capture(s), {len(found)} unit(s) flagged{said}", flush=True)
            flagged += found
    for finding in flagged:
        print(finding)
    print(f"flagged: {len(flagged)}")
    return 1 if flagged else 0


if __name__ == "__main__":
    sys.exit(main())
