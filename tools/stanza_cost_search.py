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
  variant finds nothing there;
* ``K`` -- for a block of XML: under its own name, with every number
  under it numbered as an element written alone is (below): entries
  of a list that share one element name (an OPNsense VLAN, a NETCONF
  interface), told apart by what they hold.

A text of XML is cut into elements, not by its indentation: a unit
is an element whose opening tag begins its line and whose closing
tag ends its line, wherever its children are, or a line of an
element's text; neither tag nor a comment is a unit of its own (nor
the document's own element, since a text with two is not XML).  It
is written as XML.  An element on one line keeps its name and has
its text numbered, without a cycle, as a value in a list of values.
Under ``B``, ``C`` and ``D`` a block takes a new name, numbered alike
in its opening and closing tags (a record keyed by its name), and
under it ``C`` and ``D`` number or leave out only an element on one
line whose text holds a number; ``K`` keeps the name.  Cut by
indentation, every line was a unit, a tag alone on its line among
them, and numbered as text, the last number of a line could be in an
attribute or a closing tag's name: such copies left a tag without the
other, the parser refused the text before it read a record, and the
unit was searched by nothing.  A copy that numbers a value past its range
(a prefix length at 500), or a name into another element's (``ipv6``
numbered ``ipv4``), can still be refused, and so finds nothing.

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

Asked (``--kinds inside``, or ``all``), it grows two kinds of line
inside ONE block as well: the lines one step in from a block's first
line -- a top-level stanza, or one inside another -- read as paths of
their first words, numbers taken out (an XML element by its name).
Inside a block two kinds need not share a first word, since they
share the block (``neighbor`` and ``vrf`` under ``router bgp``; ``set
ip`` and ``set allowaccess`` under one FortiOS ``edit``; ``ge-0/0/0``
and ``lo0`` under Junos ``interfaces``): the first unit of each is
written N times in place, each with a counter (``B+B``; the other two
ways are left out, to keep the pairs of every shape of block within
the time a hand run has), and a pair is grown once, in the first
block of its shape (the block's own first words, numbers taken out).

Asked (``--kinds apart``, or ``all``), it grows two top-level STANZAS
whose first words differ as well: they share no path and neither is
inside the other, so neither way above pairs them, and a handler that
looks, for each ``vlan`` stanza, through the ``interface`` stanzas
made costs the product of the two.  A top-level stanza is a line at
the margin with more-indented lines under it, no longer than a stanza
is; its kind is its first word, numbers taken out.  The first stanza
of each kind is written N times in place, each with a counter
(``B+B``), and a pair is grown once, by the first text that has it.
The first ten kinds of stanza a text has are paired; the rest are
counted and said.

Asked (``--kinds across``, or ``all``), it grows two RECORDS in two
sections as well.  A section is a block with blocks one step inside
it, its records: FortiOS ``config system interface`` and its ``edit``
blocks, Junos ``interfaces`` and ``ge-0/0/0``, IOS XR ``router bgp``
and its ``neighbor`` blocks.  Two records in two sections share no
block, so neither the pairs inside a block nor the stanzas apart pair
them, and the top-level pairs grow a section whole only where it is
short enough to be a stanza; a handler that looks, for each record of
one, through the records the other made costs the product of the two.
A section's kind is its own first words, numbers taken out, and the
first section of a kind is the kind's.  The first record of each is
written N times in place, each with a counter (``B+B``), and a pair is
grown once, by the first text that has it.  The ten sections of a text
that hold the most records are paired; the rest are counted and said.

Asked (``--kinds lines``, or ``all``), it grows a top-level LINE that
opens no stanza with a top-level kind of another first word, a line or
a stanza, as well.  The top-level pairs need one first word and the
stanzas apart two stanzas, so neither pairs them, and a handler that
looks, for each ``ip route`` line, through the ``interface`` stanzas
made, or for each RouterOS ``/ip address`` line through the
``/interface vlan`` lines, costs the product of the two.  A kind here
is a RouterOS section's words and then the line's own first words, up
to the first that holds a digit, ``=``, a quote or ``[``, at most two
of them (``ip route``, ``interface``, ``ip address add``); a line
continued with a backslash is one line.  The first unit of each kind
is written N times in place, each with a counter (``B+B``), and a pair
is grown once, by the first text that has it.  The ten kinds of a text
that hold the most units are paired; the rest are counted and said.

Asked (``--order turn``, or ``both`` for the two orders), it writes a
pair one of each in turn: the first unit of the earlier kind and then
of the later, each with a counter, N times over where the earlier one
was, the lines between the two after them (``B+B in turn``).  Written
in one run (the default), every line of the earlier kind is read
before a copy of the later kind is made, so a reader that looks, for
each line of the earlier kind, through what the later kind made looks
through nothing; written in turn, it looks through one more each
time.  Where a RouterOS section begins between the two, each copy is
written after its own section line, and the earlier's again after
the last, so that every line is read in the section it was read in
(RouterOS reads a section written again as it reads it once).  A
pair that is in no section, or whose section line holds a command
as well (the command would run again with every copy), is not
written in turn: such pairs are counted and said.  Two records in two
sections are written in turn with their sections: between a copy of
the one and a copy of the other, the lines that close the blocks the
one is in and the other is not, and the lines that open the blocks
the other is in and the one is not, and back, so that each copy is a
record of its own section, written again for it.  What a parser makes
of a section written again is its own: on the committed inputs the
FortiOS, VyOS and EOS parsers made as much of every pair written so
as of the pair written in one run, and the others less of some (the
XML parsers read one section of a name).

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
then part, unless the search is asked for two kinds inside one block,
two top-level stanzas apart, two records in two sections or a line
beside a kind of another first word -- with
``--kinds both``, the default, two kinds inside one block (a VRF and
a VLAN under ``router bgp``; every statement of a config written in
braces, as the committed VyOS inputs are, so none of them gives a
top-level pair), two top-level stanzas whose first words differ (an
``interface`` and a ``vlan``), two records in two sections (an
interface and a VLAN of a config in braces) and a line beside a kind
of another first word (an ``ip route`` and an ``interface``) are not
grown -- and
never two kinds in two blocks that are not the first record of each
of two sections, a section past the ten of a text
that hold the most records, a top-level kind past the ten of a text
that hold the most units where one of a pair is a line, the lines of
one such kind that differ after its first two words (the first stands
for them all), a
kind of stanza past the first ten of a text, a kind past the
first twelve after one path at the top (NX-OS ``logging level`` has
ninety: those are counted and said, not paired) or the first eight
inside a block, nor two kinds inside a block written one identically
beside the other, nor a reader that looks, for each line of the
earlier kind, through what the later kind made, unless the search is
asked for the order (``--order turn`` or ``both``; by default each
kind's copies are written in one run, the earlier kind's first) and
each has a RouterOS section line that is the section alone where a
section stands between the two, nor, for two records in two
sections, where the parser does not read a section written again
as it reads it once -- nor one whose
constant is too small to pass the floor at these sizes.  The fixed
cases found with it are pinned in ``tests/unit/test_untrusted_text_cost.py``; run
this when a parser's handler changes, or a codec is added.

And it times a RENDERER (``--stage render``): over the same texts,
each grown as above, the codec's ``render`` is timed on the tree its
``parse`` makes of the text, the parse itself untimed.  No deadline
stops a renderer (the limits count what it makes, and its loops look at
no clock), so a renderer whose work grows faster than the records it
writes holds a request for as long as that work takes.  The texts are
in the codec's own grammar, its translations from every other codec
included, so the trees hold what any platform's config gives that
parser to keep.  A tree no parser of the codec makes (one an
operator's maps or a transform changed, or one another codec's
parser made, holding what this codec's parser does not keep) is not
rendered here: a RouterOS config parses to no VLAN record, so the
walk of the VLAN list the RouterOS renderer made for each VLAN
interface of a translated tree was found by reading, not by this
search, and is pinned beside the cases it found.

And it times a TRANSLATION (``--stage plan``): the codec searched is
the SOURCE, and over its texts, each grown as above, what a job onto
each codec of ``--onto`` (every public codec unless given) does after
the parse is timed -- the transforms, the look at what became of the
names, the validation, the target's ``render`` and the read of its
output -- on the tree the source's ``parse`` makes, the parse itself
untimed (``run_plan_with_checked_names``, as a job with no port map).
That is the tree a renderer is handed in a translation: it holds what
the SOURCE's parser keeps, which ``--stage render`` cannot give it,
and the work between the parse and the render, which no stage above
times, grows with it.  A unit passed over after its process ended
is passed over onto every target of that source.

Each codec is searched in a process of its own, held to ``--memory``
megabytes (600 by default).  A unit whose reading needs more is
reported as a finding of its own -- the step it was at and the size of
its text -- and the search goes on: no limit bounds the memory a
renderer takes (the limits count what it is handed), so a unit that
needs that much is the finding, not the machine.  A process that ends
while it reads a unit is started again past that unit, which is
reported the same way.  The cap is a job object of the process's own on
Windows, and ``RLIMIT_DATA`` elsewhere.

A search can be made in parts (``--part 2/8``), for a codec whose
captures take longer than a run may.  A part goes through every reading
the whole search makes, in the same order, and makes each eighth of
them, so the parts together make each reading once.  Each run says how
many readings the whole search has, how many of them it made, and the
list they are: a digest of its settings and of every reading it went
through.  Parts that say the same list, one of each number, are the
whole search, and a change of a capture, or of a setting, between two of
them is another list.  ``--count`` makes no reading and says the same,
which takes seconds: it is the list of the whole search to hold the
parts to, and how much there is to time.  (The list does not say which
parser was timed: run the parts on one commit.)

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
    python tools/stanza_cost_search.py --codec juniper_junos --kinds inside
    python tools/stanza_cost_search.py --codec aruba_aoss --kinds apart
    python tools/stanza_cost_search.py --codec fortigate_cli --kinds across
    python tools/stanza_cost_search.py --codec mikrotik_routeros --kinds lines
    python tools/stanza_cost_search.py --codec vyos --no-translated
    python tools/stanza_cost_search.py --stage render
    python tools/stanza_cost_search.py --stage plan --codec aruba_aoss --onto juniper_junos
    python tools/stanza_cost_search.py --memory 900 --workers 2
    python tools/stanza_cost_search.py --codec fortigate_cli --kinds all --count
    python tools/stanza_cost_search.py --codec fortigate_cli --kinds all --part 1/8

Prints one line per codec and one per flagged unit (each also as
``found:`` when it is found); exits 1 if any unit was flagged.  It takes minutes: it parses every unit of every
capture, and every pair of kinds, several times.  A full run (every
public codec, ``--kinds both``, the default four workers) over the
committed inputs took 18 minutes on 2026-12-08, at a peak of about half a
gigabyte across its processes, and flagged nothing (before ``D`` and
the translations were added).  With them it took 75 minutes on
2026-12-19, at a peak of about 650 MB, and flagged only the four NX-OS
range ends a counter no longer takes.  ``--kinds one``
grows one unit at a time only, ``--kinds two`` top-level pairs only,
``--kinds inside`` pairs inside a block only, ``--kinds apart`` pairs
of top-level stanzas apart only, ``--kinds across`` pairs of records
in two sections only, ``--kinds lines`` pairs with a top-level line
only, and ``--kinds all`` all six.  No full run with pairs inside a
block, apart, across or with a line has been timed.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import logging
import multiprocessing
import multiprocessing.connection
import re
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, replace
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
#: How many kinds after one path INSIDE a block are paired with one
#: another (:func:`pairs_in_blocks`): every shape of block has kinds of
#: its own, so fewer than at the top.
_MOST_IN_BLOCK = 8
#: How two kinds inside one block are written together: each with a
#: counter, the one way of the three that keeps a hand run in minutes.
_TOGETHER_IN_BLOCK = ("BB",)
#: How many kinds of top-level stanza, each by its first word, are
#: paired with one another (:func:`pairs_apart`), in the order the text
#: first has them.  The rest are counted and said.
_MOST_APART = 10
#: How two top-level stanzas whose first words differ are written
#: together: each with a counter, as inside a block.
_TOGETHER_APART = ("BB",)
#: How many sections of a text, those that hold the most records, have
#: their records paired with one another (:func:`pairs_across`).  The
#: rest are counted and said.
_MOST_ACROSS = 10
#: How two records in two sections are written together: each with a
#: counter, as inside a block.
_TOGETHER_ACROSS = ("BB",)
#: How many top-level kinds of a text, those that hold the most units,
#: are paired where one of two is a line that opens no stanza
#: (:func:`pairs_with_a_line`).  The rest are counted and said.
_MOST_WITH_A_LINE = 10
#: How a line and a kind of another first word are written together:
#: each with a counter, as inside a block.
_TOGETHER_WITH_A_LINE = ("BB",)
#: How many of a top-level line's own words, at most, are its kind in
#: :func:`pairs_with_a_line`, after a RouterOS section's.
_LINE_KIND_WORDS = 2
#: A word that ends such a kind: one that holds a digit (a name, an
#: address, an id), ``=`` (a RouterOS value), a quote or ``[``.
_NOT_A_KIND_WORD = re.compile(r"[\d=\"'\[]")
#: How a pair written one of each in turn is named (``--order``).
_IN_TURN = "B+B in turn"
#: An XML element's name, at the start of a line.
_TAG = re.compile(r"<([A-Za-z][\w.:-]*)")
#: The name in an XML tag that opens or closes an element, at the start
#: of a line: what a copy of an XML block numbers (:func:`_copy`).
_TAG_NAME = re.compile(r"\s*</?([A-Za-z][\w.:-]*)")
#: An XML element opened and closed on one line: its opening tag, its
#: text and its closing tag, which names it again.
_XML_LEAF = re.compile(r"(\s*<([A-Za-z][\w.:-]*)(?:\s[^>]*)?>)([^<]*)(</\2>\s*)$")
#: A piece of XML markup on a line: what opens a comment or a CDATA
#: section (each may run on over lines), a declaration or an
#: instruction, or a tag -- whether it closes, its name, and what
#: follows the name.
_XML_TOKEN = re.compile(r"<!--|<!\[CDATA\[|<[?!][^>]*>|<(/?)([A-Za-z][\w.:-]*)([^>]*)>")
#: What ends a comment or a CDATA section that _XML_TOKEN opened.
_XML_ENDS = {"<!--": "-->", "<![CDATA[": "]]>"}
#: An element's opening tag at the start of a line, and its name.
_XML_OPEN = re.compile(r"\s*<([A-Za-z][\w.:-]*)")
#: An empty element alone on a line.
_XML_EMPTY = re.compile(r"\s*<[A-Za-z][^<>]*/>\s*")
#: A closing tag that ends a line, and its name.
_XML_CLOSE_AT_END = re.compile(r"</([A-Za-z][\w.:-]*)\s*>\s*$")
#: Words that close a block, read as no kind.
_CLOSING_WORDS = frozenset(word for word in _CLOSERS if word[:1].isalpha())
#: A RouterOS section: ``/`` and then a word.
_SECTION = re.compile(r"/[A-Za-z]")
#: How many times one codec's process is started again after it ended
#: in a unit, before the search gives up on the codec.
_MOST_RESTARTS = 20
#: What one codec's search is told (:func:`_one_codec`).
#: Its last is which part of the search, of how many (:class:`Share`).
_Job = tuple[str, int, int, float, float, str, bool, str, tuple[str, ...], str, tuple[int, int]]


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
    #: Where the reading ran out of memory (or its process ended),
    #: instead of how long it took.
    ran_out: str = ""

    @property
    def key(self) -> str:
        """Which unit this is, to be passed over when its codec's
        process is started again."""
        return f"{self.capture}|{self.first_line}|{self.with_line}|{self.variant}"

    def __str__(self) -> str:
        if self.ran_out:
            readings = self.ran_out
        else:
            low, high, top = self.seconds
            third = "" if top is None else f", {top:.2f}s"
            readings = f"{low:.3f}s, {high:.3f}s{third}"
        beside = f" with line {self.with_line}" if self.with_line else ""
        return (
            f"{self.codec} | {self.capture} line {self.first_line} (+{self.lines - 1}){beside} | "
            f"{self.variant} | {self.unit[:110 if beside else 70]} | {readings}"
        )


class OutOfMemory(Exception):
    """A reading needed more memory than its process may hold."""

    def __init__(self, count: int, size: int | None) -> None:
        super().__init__(count, size)
        self.count = count
        self.size = size

    def said(self) -> str:
        made = "before its text was made" if self.size is None else f"on a text of {self.size:,} characters"
        return f"ran out of memory at {self.count:,} unit(s), {made}"


#: The job object a capped process is in, kept open while it lives.
_JOBS: list[object] = []


def cap_this_process(megabytes: int) -> None:
    """Hold this process to *megabytes* of memory.

    Past it an allocation fails, and Python raises ``MemoryError``.  On
    Windows the process is put in a job object of its own (which nests
    in any job it is already in); elsewhere ``RLIMIT_DATA`` is lowered.
    """
    size = megabytes * 2**20
    if sys.platform != "win32":
        import resource

        _soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
        if hard != resource.RLIM_INFINITY:
            size = min(size, hard)
        resource.setrlimit(resource.RLIMIT_DATA, (size, hard))
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class Counts(ctypes.Structure):
        _fields_ = [(field, ctypes.c_uint64) for field in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", Basic),
            ("IoInfo", Counts),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW")  # type: ignore[attr-defined]
    limits = Extended()
    limits.BasicLimitInformation.LimitFlags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits.ProcessMemoryLimit = size
    extended_limit_information = 9
    if not kernel.SetInformationJobObject(
        job, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits),
    ):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject")  # type: ignore[attr-defined]
    if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject")  # type: ignore[attr-defined]
    _JOBS.append(job)


@dataclass(frozen=True)
class Rendered:
    """A codec's ``render``, timed on the tree its ``parse`` makes of
    a text: :func:`_seconds` calls :meth:`prepare` first, untimed."""

    codec: object

    def prepare(self, text: str) -> object:
        return self.codec.parse(text)  # type: ignore[attr-defined]

    def __call__(self, tree: object) -> object:
        return self.codec.render(tree)  # type: ignore[attr-defined]


@dataclass(frozen=True)
class Planned:
    """A job from *source* onto *target*, timed after the parse: what
    ``run_plan_with_checked_names`` does with the tree the source's
    ``parse`` makes of a text.  :func:`_seconds` calls :meth:`prepare`
    first, untimed, and the job is handed that tree for its parse."""

    source: str
    target: str

    def prepare(self, text: str) -> tuple[str, object]:
        from netcanon.migration.codecs.registry import get_codec

        return text, get_codec(self.source).parse(text)

    def __call__(self, prepared: object) -> object:
        from netcanon.migration.codecs.registry import get_codec
        from netcanon.services.migration_pipeline import run_plan_with_checked_names

        assert isinstance(prepared, tuple)
        text: str = prepared[0]
        tree: object = prepared[1]
        source = get_codec(self.source)
        # This instance's parse, not the class's: the job parses once.
        source.parse = lambda _text: tree  # type: ignore[method-assign, assignment]
        return run_plan_with_checked_names(source, get_codec(self.target), text)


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


def _extent(lines: list[str], first: int) -> int:
    """Where the unit that the line at *first* opens ends: past the
    more-indented lines under it and the line that closes them at its
    own indentation; ``first + 1`` where nothing but blank lines is under it."""
    depth = _indent(lines[first])
    end = first + 1
    while end < len(lines) and (not lines[end].strip() or _indent(lines[end]) > depth):
        end += 1
    while end > first + 1 and not lines[end - 1].strip():
        end -= 1
    if end == first + 1:
        return end
    if end < len(lines) and _indent(lines[end]) == depth and lines[end].strip().startswith(_CLOSERS):
        end += 1
    return end


def units(text: str) -> tuple[list[str], list[tuple[int, int]]]:
    """The lines of *text*, and the ``(first, end)`` span of every unit:
    each line that says something, and each such line with the
    more-indented lines under it (and the line that closes them).  One
    span per shape -- two lines that differ only in their numbers are
    one unit.  A text of XML is cut into its elements instead
    (:func:`_xml_spans`)."""
    lines = text.split("\n")
    if _is_xml(lines):
        return lines, _once_a_shape(lines, _xml_spans(lines))
    seen: set[tuple[str, str]] = set()
    spans: list[tuple[int, int]] = []
    for first, line in enumerate(lines):
        if not line.strip():
            continue
        shape = re.sub(r"\d+", "0", line)
        if ("line", shape) not in seen:
            seen.add(("line", shape))
            spans.append((first, first + 1))
        end = _extent(lines, first)
        if end == first + 1:
            # Nothing under it but blank lines: a line, not a block.
            continue
        if end - first <= _LONGEST_BLOCK:
            shape = re.sub(r"\d+", "0", "\n".join(lines[first:end]))
            if ("block", shape) not in seen:
                seen.add(("block", shape))
                spans.append((first, end))
    return lines, spans


def _is_xml(lines: list[str]) -> bool:
    """Whether *lines* are XML: the first that says something begins
    with markup."""
    for line in lines:
        if line.strip():
            return re.match(r"\s*<[A-Za-z?!]", line) is not None
    return False


def _xml_spans(lines: list[str]) -> list[tuple[int, int]]:
    """The ``(first, end)`` lines of every element of the XML *lines*
    that can be written again a line at a time -- its opening tag is
    the first markup of its line, its closing tag (or the empty element
    itself) the last, and it is not the document's own element -- and
    of every line of an element's text that holds no markup.

    The lines are cut by their tags, not their indentation: an element
    whose children are not indented under it is one unit, and neither
    of its tags is a unit of its own.  What is in a comment or a CDATA
    section is no markup, and a line of a comment is no unit.  A
    closing tag closes every element opened inside the one it names;
    one that names no open element is passed over.
    """
    opened: list[tuple[str, int, bool]] = []
    spans: list[tuple[int, int]] = []
    inside = ""
    for index, line in enumerate(lines):
        at = 0
        text = inside != "-->"
        while at < len(line):
            if inside:
                stop = line.find(inside, at)
                if stop < 0:
                    break
                at, inside, text = stop + len(inside), "", False
                continue
            token = _XML_TOKEN.search(line, at)
            if token is None:
                break
            at, text = token.end(), False
            closing, name, rest = token.groups()
            if name is None:
                inside = _XML_ENDS.get(token.group(), "")
                continue
            first = not line[: token.start()].strip()
            last = not line[token.end():].strip()
            if not closing and not rest.rstrip().endswith("/"):
                opened.append((name, index, first))
            elif not closing:
                if first and last and opened:
                    spans.append((index, index + 1))
            elif any(open_name == name for open_name, _line, _first in opened):
                open_name, began, began_its_line = opened.pop()
                while open_name != name:
                    open_name, began, began_its_line = opened.pop()
                if began_its_line and last and opened:
                    spans.append((began, index + 1))
        if text and opened and line.strip():
            spans.append((index, index + 1))
    return sorted(spans)


def _once_a_shape(lines: list[str], spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """*spans* but the first of each shape, as :func:`units` keeps
    them, and none longer than a stanza."""
    seen: set[tuple[str, str]] = set()
    kept: list[tuple[int, int]] = []
    for first, end in spans:
        if end - first > _LONGEST_BLOCK:
            continue
        shape = ("line" if end - first == 1 else "block", re.sub(r"\d+", "0", "\n".join(lines[first:end])))
        if shape not in seen:
            seen.add(shape)
            kept.append((first, end))
    return kept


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
    for number in range(1, count + 1):
        body += _copy(unit, number, variant)
    return body


def _copy(unit: list[str], number: int, variant: str) -> list[str]:
    """Copy *number* of *unit*, as *variant* (not ``A``) says.

    A copy of XML is XML: an element on one line keeps its name and
    has its text numbered (:func:`_text_numbered`), and any other
    element is copied by :func:`_xml_copy`."""
    leaf = _XML_LEAF.match(unit[0]) if len(unit) == 1 else None
    if leaf is not None:
        return [_text_numbered(leaf, number)]
    if _xml_element(unit):
        return _xml_copy(unit, number, variant)
    body = [_numbered(unit[0], number)]
    for line in unit[1:]:
        if variant == "C" and re.search(r"\d", line):
            body.append(_numbered(line, number, 250))
        elif variant == "D" and re.search(r"\d", line):
            continue
        else:
            body.append(line)
    return body


def _xml_element(unit: list[str]) -> bool:
    """Whether *unit* is one XML element: its opening tag first, and its
    own closing tag last -- or, on one line, an empty element."""
    opening = _XML_OPEN.match(unit[0])
    if opening is None:
        return False
    closing = _XML_CLOSE_AT_END.search(unit[-1])
    if closing is not None:
        return closing.group(1) == opening.group(1)
    return len(unit) == 1 and _XML_EMPTY.fullmatch(unit[0]) is not None


def _xml_copy(unit: list[str], number: int, variant: str) -> list[str]:
    """Copy *number* of the XML element *unit*, as *variant* says.

    Under ``B``, ``C`` and ``D`` the copy takes a new name, numbered
    alike in its opening and closing tags: a record keyed by its name,
    as an OPNsense interface is.  ``K`` keeps the name: entries of a
    list that share one.  Under the tags, ``C`` and ``K`` number and
    ``D`` leaves out only an element on one line whose text holds a
    number, and its text alone is numbered (``C`` in a cycle, as it
    numbers other text; ``K`` without one, since what tells entries of
    one name apart is a value no two of them share).
    So no tag is left without the other, and no copy is a text the
    parser refuses before it has read a record.  Numbered as text, the
    last number of a line could be in an attribute (a namespace) or in
    the name of a closing tag (``</ipaddrv6>``), and a word was put after
    a closing tag's name: such copies, and the texts they were written
    into, were refused, and their units were searched by none.
    """
    if variant == "K":
        first, last = unit[0], unit[-1]
    else:
        first = _name_numbered(unit[0], number)
        last = _close_numbered(first if len(unit) == 1 else unit[-1], number)
    if len(unit) == 1:
        return [last]
    body = [first]
    for line in unit[1:-1]:
        leaf = _XML_LEAF.match(line)
        if leaf is None or variant not in ("C", "D", "K") or not re.search(r"\d", leaf.group(3)):
            body.append(line)
        elif variant == "C":
            body.append(_text_numbered(leaf, number, 250))
        elif variant == "K":
            body.append(_text_numbered(leaf, number))
    body.append(last)
    return body


def _close_numbered(line: str, number: int) -> str:
    """*line* with *number* in the name of the closing tag that ends it,
    as :func:`_numbered` puts it; a line no closing tag ends, as it is."""
    closing = _XML_CLOSE_AT_END.search(line)
    if closing is None:
        return line
    return line[: closing.start(1)] + _numbered(closing.group(1), number) + line[closing.end(1):]


def _name_numbered(line: str, number: int) -> str:
    """*line*, which an XML tag begins, with *number* in that tag's name
    as :func:`_numbered` puts it; any other line as :func:`_numbered`
    numbers it."""
    tag = _TAG_NAME.match(line)
    if tag is None:
        return _numbered(line, number)
    return line[: tag.start(1)] + _numbered(tag.group(1), number) + line[tag.end(1):]


def _text_numbered(leaf: re.Match[str], number: int, cycle: int | None = None) -> str:
    """The XML element on one line that *leaf* matched, with its text
    numbered as :func:`_numbered` numbers a line: it keeps its name, a
    value in a list of values."""
    return leaf.group(1) + _numbered(leaf.group(3), number, cycle) + leaf.group(4)


def _variants(unit: list[str]) -> tuple[str, ...]:
    """The ways *unit* is written again: ``A`` and ``B`` for a line;
    ``C`` as well for a block, and ``D`` for a block a line of which,
    under its first, holds a number (for any other, ``D`` is ``B``).

    In an XML element (:func:`_xml_copy`) what is numbered under the
    tags is the text of an element on one line: an element none of
    whose such texts holds a number is written ``A`` and ``B`` only
    (``C`` and ``D`` would be ``B``, ``K`` would be ``A``), and one
    that holds one ``K`` as well.
    """
    if len(unit) == 1:
        return ("A", "B")
    if _xml_element(unit):
        if any(leaf and re.search(r"\d", leaf.group(3)) for leaf in map(_XML_LEAF.match, unit[1:-1])):
            return ("A", "B", "C", "D", "K")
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


def _path_words(line: str) -> list[str]:
    """A line's words as the path of a kind, numbers taken out; an XML
    element is its name.  Empty for a line that is no kind: a comment,
    a line that closes a block, a banner's text."""
    said = line.split()
    if not said:
        return []
    tag = _TAG.match(said[0])
    if tag:
        return [re.sub(r"\d+", "0", tag.group(1))]
    if not said[0][:1].isalpha() or said[0] in _CLOSING_WORDS:
        return []
    return [re.sub(r"\d+", "0", word) for word in said]


def pairs_in_blocks(
    text: str,
) -> tuple[list[str], list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]], list[tuple[str, ...]]]:
    """The lines of *text*; each pair of kinds of line inside ONE block
    whose paths agree and then part; and the kinds not paired, past the
    first ``_MOST_IN_BLOCK`` after one path.

    A block is a line with more-indented lines under it, at any depth;
    its kinds are the lines one step in, each a path of its first
    ``_KIND_WORDS`` words (:func:`_path_words`) and the unit it opens.
    Two kinds inside a block need not share a first word: they share
    the block.  A pair's key is the block's own path, ``|``, the path
    the two agree on and the two words they part at; a key is given
    once, by the first block that has it, and a kind longer than
    ``_LONGEST_BLOCK`` lines is a section, not a kind.
    """
    lines = text.split("\n")
    pairs: list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]] = []
    keys: set[tuple[str, ...]] = set()
    unpaired: dict[tuple[str, ...], None] = {}
    for first, line in enumerate(lines):
        header = _path_words(line)
        if not header:
            continue
        end = _extent(lines, first)
        depth = _indent(line)
        inner = [index for index in range(first + 1, end) if lines[index].strip() and _indent(lines[index]) > depth]
        if not inner:
            continue
        step = min(_indent(lines[index]) for index in inner)
        tree: dict[tuple[str, ...], dict[str, tuple[int, int]]] = {}
        for index in inner:
            if _indent(lines[index]) != step:
                continue
            path = _path_words(lines[index])[:_KIND_WORDS]
            span = (index, _extent(lines, index))
            if not path or span[1] - span[0] > _LONGEST_BLOCK:
                continue
            for at in range(len(path)):
                tree.setdefault(tuple(path[:at]), {}).setdefault(path[at], span)
        block = (*header[:_KIND_WORDS], "|")
        for trail, after in tree.items():
            words = list(after)
            for word in words[_MOST_IN_BLOCK:]:
                unpaired.setdefault((*block, *trail, word), None)
            words = words[:_MOST_IN_BLOCK]
            for position, one in enumerate(words):
                for other in words[position + 1:]:
                    key = (*block, *trail, one, other)
                    if key in keys:
                        continue
                    keys.add(key)
                    earlier, later = sorted((after[one], after[other]))
                    if earlier[1] <= later[0]:
                        pairs.append((key, earlier, later))
    return lines, pairs, list(unpaired)


def pairs_apart(
    text: str,
) -> tuple[list[str], list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]], list[tuple[str, ...]]]:
    """The lines of *text*; each pair of top-level stanzas whose first
    words differ; and the kinds of stanza not paired, past the first
    ``_MOST_APART``.

    A top-level stanza is a line at the margin with more-indented lines
    under it, no longer than ``_LONGEST_BLOCK`` lines (:func:`units`);
    its kind is its first word, numbers taken out (``interface``,
    ``vlan``, ``router``).  Two stanzas of
    one first word are paired where their paths part
    (:func:`pairs_of_kinds`), so only kinds of different first words are
    paired here: they share no path and neither is inside the other,
    and a handler that looks, for each ``vlan``, through the
    ``interface`` stanzas made costs the product of the two.

    A pair's key is ``apart`` and the two words in the order of the
    alphabet, so that two texts that have the kinds the other way round
    give one key; its spans are the first stanza of each, in the order
    the text has them.
    """
    lines, spans = units(text)
    first_of: dict[str, tuple[int, int]] = {}
    for first, end in spans:
        if end - first < 2 or _indent(lines[first]):
            continue
        words = _path_words(lines[first])
        if words:
            first_of.setdefault(words[0], (first, end))
    every = list(first_of)
    paired = every[:_MOST_APART]
    pairs: list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]] = []
    for position, one in enumerate(paired):
        for other in paired[position + 1:]:
            earlier, later = sorted((first_of[one], first_of[other]))
            if earlier[1] <= later[0]:
                pairs.append((("apart", *sorted((one, other))), earlier, later))
    return lines, pairs, [("apart", word) for word in every[_MOST_APART:]]


def pairs_across(
    text: str,
) -> tuple[list[str], list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]], list[tuple[str, ...]]]:
    """The lines of *text*; each pair of records in two sections; and
    the sections not paired, past the ``_MOST_ACROSS`` that hold the
    most records.

    A section is a block, at any depth, with blocks one step inside it:
    its records (FortiOS ``config system interface`` and its ``edit``
    blocks; Junos ``interfaces`` and ``ge-0/0/0``).  A record longer
    than ``_LONGEST_BLOCK`` lines is no record.  A section's kind is
    its own first ``_KIND_WORDS`` words, numbers taken out
    (:func:`_path_words`), and the first section of a kind that holds
    a record is the kind's.  Two records in two sections share no
    block, so neither :func:`pairs_in_blocks` nor :func:`pairs_apart`
    has them, and a handler that looks, for each record of one,
    through the records the other made costs the product of the two.

    A pair's key is ``across`` and the two sections' words, in the
    order of the alphabet; its spans are the first record of each, in
    the order the text has them.  Two records one of which is inside
    the other are not paired.
    """
    lines = text.split("\n")
    first_of: dict[tuple[str, ...], tuple[int, int]] = {}
    held: dict[tuple[str, ...], int] = {}
    for first, line in enumerate(lines):
        kind = tuple(_path_words(line)[:_KIND_WORDS])
        if not kind or kind in first_of:
            continue
        end = _extent(lines, first)
        depth = _indent(line)
        inner = [index for index in range(first + 1, end) if lines[index].strip() and _indent(lines[index]) > depth]
        if not inner:
            continue
        step = min(_indent(lines[index]) for index in inner)
        records = []
        for index in inner:
            if _indent(lines[index]) != step or not _path_words(lines[index]):
                continue
            span = (index, _extent(lines, index))
            if 1 < span[1] - span[0] <= _LONGEST_BLOCK:
                records.append(span)
        if records:
            first_of[kind] = records[0]
            held[kind] = len(records)
    # The most records first; among equals, the order of the text.
    ranked = sorted(first_of, key=lambda kind: -held[kind])
    paired = ranked[:_MOST_ACROSS]
    pairs: list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]] = []
    for position, one in enumerate(paired):
        for other in paired[position + 1:]:
            earlier, later = sorted((first_of[one], first_of[other]))
            if earlier[1] <= later[0]:
                pairs.append((("across", *sorted((" ".join(one), " ".join(other)))), earlier, later))
    return lines, pairs, [("across", " ".join(kind)) for kind in ranked[_MOST_ACROSS:]]


def pairs_with_a_line(
    text: str,
) -> tuple[list[str], list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]], list[tuple[str, ...]]]:
    """The lines of *text*; each pair of top-level kinds whose first
    words differ, one of them a line that opens no stanza; and the kinds
    not paired, past the ``_MOST_WITH_A_LINE`` that hold the most units.

    A top-level unit is a line at the margin that begins with a letter
    (:func:`_path_words`), with the more-indented lines under it, no
    longer than ``_LONGEST_BLOCK`` lines; it is a line where nothing is
    under it, or where it is continued with a backslash (RouterOS), and
    a stanza otherwise.  Its kind is a RouterOS section's words, as in
    :func:`kinds`, and then its own first words, numbers taken out, up
    to the first that holds a digit, ``=``, a quote or ``[``, at most
    ``_LINE_KIND_WORDS`` of them (``ip route``, ``interface``, ``ip
    address add``).  The first unit of a kind stands for it.

    Two kinds of one first word are paired where their paths part
    (:func:`pairs_of_kinds`), and two stanzas whose first words differ
    by :func:`pairs_apart`, so only a line and a kind of another first
    word are paired here: a handler that looks, for each ``ip route``,
    through the ``interface`` stanzas made, or for each RouterOS ``/ip
    address`` line through the ``/interface vlan`` lines, costs the
    product of the two.

    A pair's key is ``with a line`` and the two kinds' words, in the
    order of the alphabet; its spans are the first unit of each, in
    the order the text has them.
    """
    lines = text.split("\n")
    section: list[str] = []
    first_of: dict[tuple[str, ...], tuple[int, int]] = {}
    held: dict[tuple[str, ...], int] = {}
    alone: set[tuple[str, ...]] = set()
    covered = 0
    for index, line in enumerate(lines):
        if index < covered or not line.strip() or _indent(line):
            continue
        said = line.split()
        if _SECTION.match(said[0]):
            section = [re.sub(r"\d+", "0", word.lstrip("/")) for word in said if "=" not in word]
            continue
        words = _path_words(line)
        if not words:
            continue
        kind = [*section, words[0]]
        for raw, word in zip(said[1:_LINE_KIND_WORDS], words[1:], strict=False):
            if _NOT_A_KIND_WORD.search(raw):
                break
            kind.append(word)
        span = (index, _extent(lines, index))
        # A line that closes the block above it (IOS XR ``end-policy``)
        # is that block's, not a unit of its own.
        covered = span[1]
        if span[1] - span[0] > _LONGEST_BLOCK:
            continue
        key = tuple(kind)
        held[key] = held.get(key, 0) + 1
        if key not in first_of:
            first_of[key] = span
            if span[1] - span[0] == 1 or line.rstrip().endswith("\\"):
                alone.add(key)
    # The most units first; among equals, the order of the text.
    ranked = sorted(first_of, key=lambda kind: -held[kind])
    paired = ranked[:_MOST_WITH_A_LINE]
    pairs: list[tuple[tuple[str, ...], tuple[int, int], tuple[int, int]]] = []
    for position, one in enumerate(paired):
        for other in paired[position + 1:]:
            if one[0] == other[0] or not ({one, other} & alone):
                continue
            earlier, later = sorted((first_of[one], first_of[other]))
            pairs.append((("with a line", *sorted((" ".join(one), " ".join(other)))), earlier, later))
    return lines, pairs, [("with a line", " ".join(kind)) for kind in ranked[_MOST_WITH_A_LINE:]]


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


def written_in_turn(
    lines: list[str], first: tuple[int, int], second: tuple[int, int], count: int, into: tuple[str, ...] = (),
) -> str:
    """The text with the units at *first* and *second* -- a span after
    it -- written *count* times one of each in turn, each with a
    counter, where *first* was; the lines between the two follow them.

    *into* is each unit's section line (:func:`_into_sections`), or
    nothing: each copy is written after its own, and the earlier's
    again after the last copy, so that the lines between the two are
    read in the section they were read in."""
    (a, b), (c, d) = first, second
    back, on = ([into[0]], [into[1]]) if into else ([], [])
    run: list[str] = []
    for number in range(1, count + 1):
        run += [*back, *_copy(lines[a:b], number, "B"), *on, *_copy(lines[c:d], number, "B")]
    return "\n".join([*lines[:a], *run, *back, *lines[b:c], *lines[d:]])


def _section_line(lines: list[str], at: int) -> int | None:
    """The index of the last RouterOS section line before *at*: the
    section the line at *at* is read in, if any."""
    for index in range(at - 1, -1, -1):
        said = lines[index].split()
        if said and not _indent(lines[index]) and _SECTION.match(said[0]):
            return index
    return None


def _into_sections(lines: list[str], first: tuple[int, int], second: tuple[int, int]) -> tuple[str, ...] | None:
    """What :func:`written_in_turn` writes before each copy: nothing
    where no RouterOS section begins between the units at *first* and
    *second*; each unit's section line where one does; ``None`` --
    the pair is not written in turn -- where the earlier is in no
    section, or a section line holds a command as well (``/ip pool add
    name=p1``), which would run again with every copy."""
    between = _section_line(lines, second[0])
    if between is None or between < first[1]:
        return ()
    own = _section_line(lines, first[0])
    if own is None:
        return None
    into = (lines[own], lines[between])
    if any("=" in line or "[" in line for line in into):
        return None
    return into


def _enclosing(lines: list[str], at: int) -> list[int]:
    """The lines that open the blocks the line at *at* is in, the
    outermost first: walking back, each line indented less than the one
    found before it (every line between is the other's sibling or under
    one)."""
    chain: list[int] = []
    depth = _indent(lines[at])
    for index in range(at - 1, -1, -1):
        if not depth:
            break
        if lines[index].strip() and _indent(lines[index]) < depth:
            chain.append(index)
            depth = _indent(lines[index])
    return chain[::-1]


def _closing_line(lines: list[str], at: int) -> list[str]:
    """The line that closes the block the line at *at* opens, where
    :func:`_extent` gives it one; else nothing."""
    end = _extent(lines, at)
    last = lines[end - 1]
    if end - 1 > at and _indent(last) == _indent(lines[at]) and last.strip().startswith(_CLOSERS):
        return [last]
    return []


def _leave_and_enter(
    lines: list[str], first: tuple[int, int], second: tuple[int, int],
) -> tuple[list[str], list[str]]:
    """What :func:`written_across_in_turn` writes after a copy of the
    record at *first*, and after a copy of the record at *second*: the
    lines that close the blocks the one is in and the other is not, the
    innermost first, and then the lines that open the blocks the other
    is in and the one is not, the outermost first."""
    one, other = _enclosing(lines, first[0]), _enclosing(lines, second[0])
    shared = 0
    while shared < min(len(one), len(other)) and one[shared] == other[shared]:
        shared += 1
    one, other = one[shared:], other[shared:]

    def leave(chain: list[int]) -> list[str]:
        return [closing for at in reversed(chain) for closing in _closing_line(lines, at)]

    def enter(chain: list[int]) -> list[str]:
        return [lines[at] for at in chain]

    return [*leave(one), *enter(other)], [*leave(other), *enter(one)]


def written_across_in_turn(lines: list[str], first: tuple[int, int], second: tuple[int, int], count: int) -> str:
    """The text with the records at *first* and *second* -- a span after
    it, in another section -- written *count* times one of each in turn,
    each with a counter, where *first* was; the lines between the two
    follow them.

    Each copy is written in its own section: after a copy of the one,
    its sections are left and the other's entered, and after a copy of
    the other, back (:func:`_leave_and_enter`).  The sections are written
    again as many times as the records, each holding one copy, and the
    text after the last copy is in the earlier record's section, as the
    lines that follow it were.
    """
    (a, b), (c, d) = first, second
    over, back = _leave_and_enter(lines, first, second)
    run: list[str] = []
    for number in range(1, count + 1):
        run += [*_copy(lines[a:b], number, "B"), *over, *_copy(lines[c:d], number, "B"), *back]
    return "\n".join([*lines[:a], *run, *lines[b:c], *lines[d:]])


def _seconds(read: Callable[[str], object], text: str) -> float:
    prepare = getattr(read, "prepare", None)
    if prepare is not None:
        try:
            text = prepare(text)
        except MemoryError:
            raise
        except Exception:  # a text the parser refuses gives nothing to render
            return 0.0
    started = time.perf_counter()
    try:
        read(text)
    except MemoryError:
        raise
    except Exception:  # a codec may refuse the text; how long it took is the point
        pass
    return time.perf_counter() - started


def _judged(
    read: Callable[[str], object], make: Callable[[int], str], small: int,
    floor: float, steep: float, longest: float,
) -> tuple[float, float, float | None] | None:
    """The readings of ``make(small)``, ``make(4 * small)`` and, unless
    the second took *longest* seconds or more, ``make(16 * small)``,
    where the time grows faster than the count; ``None`` where not.

    Raises:
        OutOfMemory: Making or reading a text needed more memory than
            the process may hold: the count it was at, and the size of
            the text where it had been made.
    """
    step: list[int | None] = [small, None]

    def text_of(count: int) -> str:
        step[:] = [count, None]
        return make(count)

    def timed(count: int, text: str) -> float:
        step[:] = [count, len(text)]
        return _seconds(read, text)

    try:
        low_text = text_of(small)
        high_text = text_of(4 * small)
        low, high = timed(small, low_text), timed(4 * small, high_text)
        if not (high > floor and high > steep * low):
            return None
        # One slow reading is the machine; read both again.
        low, high = min(low, timed(small, low_text)), min(high, timed(4 * small, high_text))
        if not (high > floor and high > steep * low):
            return None
        # And the growth has to go on.  Small texts are noisy: a step
        # that looked steep and then levels off is not work that grows
        # with the square of the count.
        top = None
        if high < longest:
            top = timed(16 * small, text_of(16 * small))
            if top <= steep * high:
                return None
        return low, high, top
    except MemoryError:
        count, size = step
        raise OutOfMemory(count or small, size) from None


class Share:
    """Which readings one part of a codec's search makes, and what all
    of them are.

    A search goes through its readings in one order.  Part *k* of *n*
    makes the *k*-th of every *n*, so the parts of one list make each
    reading once between them; part 0 makes none (``--count``).

    Args:
        job: The codec's search; its last is ``(part, parts)``.

    Attributes:
        every: How many readings it has gone through.
        made: How many of them are this part's.
    """

    def __init__(self, job: _Job) -> None:
        self.part, self.parts = job[-1]
        self.every = 0
        self.made = 0
        self._list = hashlib.sha256(repr(job[:-1]).encode())

    def takes(self, here: Finding) -> bool:
        """Whether *here*, the next reading of the search, is this
        part's to make."""
        self._list.update(f"\n{here.codec}|{here.key}|{here.unit}".encode())
        mine = self.every % self.parts == self.part - 1
        self.every += 1
        self.made += mine
        return mine

    def said(self) -> str:
        """How many readings, and which list: the same list for every
        part of one search, whatever part it is."""
        of = f"part {self.part} of {self.parts}, " if self.parts > 1 else ""
        return f"; {of}{self.made} of {self.every} reading(s) made, list {self._list.hexdigest()[:16]}"


def _judge(
    read: Callable[[str], object], make: Callable[[int], str], here: Finding,
    small: int, floor: float, steep: float, longest: float,
    skip: frozenset[str], progress: Callable[[Finding], None] | None, share: Share | None = None,
) -> Finding | None:
    """*here* with its readings where they grow faster than the
    count, or where it ran out of memory; ``None`` where neither, or
    where it is in *skip* or not *share*'s to read.  *progress* is told
    of it first."""
    if share is not None and not share.takes(here):
        return None
    if here.key in skip:
        return None
    if progress is not None:
        progress(here)
    try:
        seconds = _judged(read, make, small, floor, steep, longest)
    except OutOfMemory as out:
        gc.collect()
        return replace(here, ran_out=out.said())
    return None if seconds is None else replace(here, seconds=seconds)


def search(
    read: Callable[[str], object],
    texts: list[tuple[str, str]],
    *,
    codec: str = "",
    small: int = 500,
    floor: float = 0.08,
    steep: float = 6.5,
    longest: float = 6.0,
    skip: frozenset[str] = frozenset(),
    progress: Callable[[Finding], None] | None = None,
    share: Share | None = None,
) -> Iterator[Finding]:
    """Every unit of *texts* whose reading grows faster than its count,
    or needs more memory than the process may hold.

    Args:
        read: What is timed -- a codec's ``parse``, a
            :class:`Rendered` (its ``render``, on the parsed tree), or
            a :class:`Planned` (a job onto another codec, after the
            parse).
        texts: ``(name, text)`` captures.
        codec: Named in the findings.
        small: The smaller count; the larger is four times it.
        floor: A reading under this many seconds is not judged.
        steep: The growth, for four times the count, that is too much.
            Linear work is 4; quadratic work is 16.
        longest: A reading of this many seconds is not followed by one
            of four times the count: the unit is reported on the two.
        skip: The keys (:attr:`Finding.key`) of units not to read.
        progress: Told of each unit before it is read.
        share: Which of the units to read, when a part of them is
            asked for.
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
                here = Finding(
                    codec=codec, capture=Path(name).name, first_line=span[0] + 1, lines=span[1] - span[0],
                    variant=variant, unit=" / ".join(line.strip() for line in lines[span[0]:span[1]]),
                    seconds=(0.0, 0.0, None),
                )
                found = _judge(
                    read, lambda count, lines=lines, span=span, variant=variant: written_again(
                        lines, span, count, variant,
                    ),
                    here, small, floor, steep, longest, skip, progress, share,
                )
                if found is not None:
                    yield found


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
    skip: frozenset[str] = frozenset(),
    progress: Callable[[Finding], None] | None = None,
    inside: bool = False,
    order: str = "run",
    apart: bool = False,
    across: bool = False,
    with_a_line: bool = False,
    share: Share | None = None,
) -> Iterator[Finding]:
    """Every pair of kinds of line of *texts* whose reading, written
    together, grows faster than their count (:func:`pairs_of_kinds`).

    Args are those of :func:`search`, and:
        tally: Where to count the pairs grown (``pairs``) and the kinds
            not paired (``unpaired``), when given.
        inside: The pairs of kinds inside one block instead
            (:func:`pairs_in_blocks`), each written with a counter.
        apart: The pairs of top-level stanzas whose first words differ
            instead (:func:`pairs_apart`), each written with a counter.
        across: The pairs of records in two sections instead
            (:func:`pairs_across`), each written with a counter.
        with_a_line: The pairs of a top-level line and a top-level kind
            of another first word instead (:func:`pairs_with_a_line`),
            each written with a counter.  At most one of *inside*,
            *apart*, *across* and *with_a_line* is given.
        order: ``run`` -- each kind's copies in one run, the ways
            ``_TOGETHER`` says (inside a block, ``_TOGETHER_IN_BLOCK``;
            apart, ``_TOGETHER_APART``; across, ``_TOGETHER_ACROSS``;
            with a line, ``_TOGETHER_WITH_A_LINE``);
            ``turn`` -- one of each in turn (:func:`written_in_turn`;
            across, :func:`written_across_in_turn`) instead; ``both`` --
            the two.  A pair :func:`_into_sections` cannot put back in
            its sections is not written in turn, and is counted (``not
            in turn``) in *tally*.

    Raises:
        ValueError: More than one of *inside*, *apart*, *across* and
            *with_a_line* given.
    """
    if inside + apart + across + with_a_line > 1:
        raise ValueError("pairs are searched inside a block, apart, across or with a line, one at a time")
    find_pairs, together = (
        (pairs_with_a_line, _TOGETHER_WITH_A_LINE) if with_a_line
        else (pairs_across, _TOGETHER_ACROSS) if across
        else (pairs_apart, _TOGETHER_APART) if apart
        else (pairs_in_blocks, _TOGETHER_IN_BLOCK) if inside
        else (pairs_of_kinds, _TOGETHER)
    )
    ways = () if order == "turn" else together
    in_turn = order in ("turn", "both")
    seen: set[tuple[str, ...]] = set()
    left: set[tuple[str, ...]] = set()
    counts = tally if tally is not None else {}
    for name, text in texts:
        lines, pairs, unpaired = find_pairs(text)
        left.update(unpaired)
        counts["unpaired"] = len(left)
        for key, first, second in pairs:
            if key in seen:
                continue
            seen.add(key)
            counts["pairs"] = counts.get("pairs", 0) + 1
            writes: list[tuple[str, Callable[[int], str]]] = [
                (
                    "+".join(variants),
                    lambda count, lines=lines, first=first, second=second, variants=variants: written_together(
                        lines, first, second, count, variants,
                    ),
                )
                for variants in ways
            ]
            if in_turn and across:
                writes.append((
                    _IN_TURN,
                    lambda count, lines=lines, first=first, second=second: written_across_in_turn(
                        lines, first, second, count,
                    ),
                ))
            elif in_turn:
                into = _into_sections(lines, first, second)
                if into is None:
                    counts["not in turn"] = counts.get("not in turn", 0) + 1
                else:
                    writes.append((
                        _IN_TURN,
                        lambda count, lines=lines, first=first, second=second, into=into: written_in_turn(
                            lines, first, second, count, into,
                        ),
                    ))
            for variant, make in writes:
                here = Finding(
                    codec=codec, capture=Path(name).name, first_line=first[0] + 1, lines=first[1] - first[0],
                    variant=variant,
                    unit=" + ".join(
                        " / ".join(line.strip() for line in lines[span[0]:span[1]]) for span in (first, second)
                    ),
                    seconds=(0.0, 0.0, None), with_line=second[0] + 1,
                )
                found = _judge(read, make, here, small, floor, steep, longest, skip, progress, share)
                if found is not None:
                    yield found


def _one_codec(
    job: _Job,
    skip: frozenset[str] = frozenset(),
    progress: Callable[[Finding], None] | None = None,
    told: Callable[[Finding], None] | None = None,
) -> tuple[str, int, list[Finding], str]:
    name, small, pair_small, floor, steep, which, with_translations, stage, onto, order, _part = job
    from netcanon.migration.codecs.registry import get_codec

    codec = get_codec(name)
    share = Share(job)
    reads: list[tuple[str, Callable[[str], object]]]
    if stage == "plan":
        reads = [(f"{name} onto {target}", Planned(name, target)) for target in onto]
    elif stage == "render":
        reads = [(name, Rendered(codec))]
    else:
        reads = [(name, codec.parse)]
    every = captures()
    texts = every.get(name, [])
    own = len(texts)
    if with_translations:
        texts = texts + translated(name, every)
    found: list[Finding] = []
    said = f", {len(texts) - own} translation(s) onto it" if with_translations else ""
    if stage == "render":
        said = ", its renderer timed" + said
    if stage == "plan":
        said = f", a job onto {len(onto)} codec(s) timed after the parse" + said
    if which in ("one", "both", "all"):
        for label, read in reads:
            for finding in search(
                read, texts, codec=label, small=small, floor=floor, steep=steep, skip=skip,
                progress=progress, share=share,
            ):
                found.append(finding)
                if told is not None:
                    told(finding)
    def pairs(
        *, inside: bool = False, apart: bool = False, across: bool = False, with_a_line: bool = False,
    ) -> dict[str, int]:
        return _pairs_grown(
            reads, texts, found, told, small=pair_small, floor=floor, steep=steep, skip=skip, progress=progress,
            inside=inside, apart=apart, across=across, with_a_line=with_a_line, order=order, share=share,
        )

    if which in ("two", "both", "all"):
        tally = pairs()
        said += (
            f"; {tally.get('pairs', 0)} pair(s) of kinds grown together, "
            f"{tally.get('unpaired', 0)} kind(s) past the first {_MOST_BRANCHES} after a path not paired"
        )
        said += _not_in_turn(tally)
    if which in ("inside", "all"):
        inside = pairs(inside=True)
        said += (
            f"; {inside.get('pairs', 0)} pair(s) of kinds inside a block grown together, "
            f"{inside.get('unpaired', 0)} kind(s) past the first {_MOST_IN_BLOCK} inside a block not paired"
        )
        said += _not_in_turn(inside)
    if which in ("apart", "all"):
        apart = pairs(apart=True)
        said += (
            f"; {apart.get('pairs', 0)} pair(s) of top-level stanzas apart grown together, "
            f"{apart.get('unpaired', 0)} kind(s) of stanza past the first {_MOST_APART} not paired"
        )
        said += _not_in_turn(apart)
    if which in ("across", "all"):
        across = pairs(across=True)
        said += (
            f"; {across.get('pairs', 0)} pair(s) of records in two sections grown together, "
            f"{across.get('unpaired', 0)} section(s) past the {_MOST_ACROSS} that hold the most records not paired"
        )
        said += _not_in_turn(across)
    if which in ("lines", "all"):
        beside = pairs(with_a_line=True)
        said += (
            f"; {beside.get('pairs', 0)} pair(s) with a top-level line grown together, "
            f"{beside.get('unpaired', 0)} kind(s) past the {_MOST_WITH_A_LINE} that hold the most units not paired"
        )
        said += _not_in_turn(beside)
    return name, own, found, said + share.said()


def _pairs_grown(
    reads: list[tuple[str, Callable[[str], object]]],
    texts: list[tuple[str, str]],
    found: list[Finding],
    told: Callable[[Finding], None] | None,
    *,
    small: int,
    floor: float,
    steep: float,
    skip: frozenset[str],
    progress: Callable[[Finding], None] | None,
    inside: bool,
    apart: bool,
    across: bool,
    with_a_line: bool,
    order: str,
    share: Share,
) -> dict[str, int]:
    """One way of pairing kinds (:func:`search_pairs`) searched with
    each of *reads*: what it finds is added to *found* and *told*.

    Returns:
        The tally of the last read.  Each target pairs the same kinds:
        the tally is one source's.
    """
    tally: dict[str, int] = {}
    for label, read in reads:
        tally = {}
        for finding in search_pairs(
            read, texts, codec=label, small=small, floor=floor, steep=steep, tally=tally,
            skip=skip, progress=progress, inside=inside, apart=apart, across=across,
            with_a_line=with_a_line, order=order, share=share,
        ):
            found.append(finding)
            if told is not None:
                told(finding)
    return tally


def _not_in_turn(tally: dict[str, int]) -> str:
    """What a search asked for the order says of the pairs it did not
    write in turn."""
    count = tally.get("not in turn", 0)
    return f", {count} not written in turn (a RouterOS section line with a command, or none)" if count else ""


def _finding_of(data: dict[str, object]) -> Finding:
    seconds = data["seconds"]
    assert isinstance(seconds, list)
    return Finding(**{**data, "seconds": tuple(seconds)})  # type: ignore[arg-type]


def _work(
    job: _Job,
    skip: frozenset[str], megabytes: int | None, progress: str, result: str,
) -> None:
    """One codec's search, in a process of its own: held to
    *megabytes*, writing each unit to *progress* before reading it, and
    what it found to *result* at the end."""
    if megabytes:
        cap_this_process(megabytes)

    def said(here: Finding) -> None:
        Path(progress).write_text(json.dumps(asdict(here)), encoding="utf-8")

    def found_now(finding: Finding) -> None:
        print(f"found: {finding}", flush=True)

    name, own, found, line = _one_codec(job, skip, said, found_now)
    Path(result).write_text(
        json.dumps({"own": own, "found": [asdict(f) for f in found], "said": line}), encoding="utf-8",
    )


def _run(
    jobs: list[_Job],
    workers: int, megabytes: int | None, work: Callable[..., None] = _work,
) -> Iterator[tuple[str, int, list[Finding], str]]:
    """Each job's ``(codec, captures, findings, line)``, from at most
    *workers* processes at once, each held to *megabytes*.

    A process that ends with no result is started again past the unit
    it was reading, which is reported as a finding of its own.

    Raises:
        RuntimeError: A process ended before it read a unit, in a unit
            it had been started again past, or more than
            ``_MOST_RESTARTS`` times.
    """
    context = multiprocessing.get_context("spawn")
    with tempfile.TemporaryDirectory() as folder:
        waiting: list[tuple[_Job, frozenset[str]]] = [(job, frozenset()) for job in jobs]
        running: dict[object, tuple[_Job, frozenset[str], Path, Path]] = {}
        lost: dict[str, list[Finding]] = {}
        while waiting or running:
            while waiting and len(running) < max(1, workers):
                job, skip = waiting.pop(0)
                progress = Path(folder) / f"{job[0]}.unit"
                result = Path(folder) / f"{job[0]}.json"
                progress.unlink(missing_ok=True)
                result.unlink(missing_ok=True)
                process = context.Process(target=work, args=(job, skip, megabytes, str(progress), str(result)))
                process.start()
                running[process] = (job, skip, progress, result)
            multiprocessing.connection.wait([process.sentinel for process in running])  # type: ignore[attr-defined]
            for process in [process for process in running if not process.is_alive()]:  # type: ignore[attr-defined]
                job, skip, progress, result = running.pop(process)
                process.join()  # type: ignore[attr-defined]
                name = job[0]
                if result.exists():
                    data = json.loads(result.read_text(encoding="utf-8"))
                    found = lost.pop(name, []) + [_finding_of(f) for f in data["found"]]
                    yield name, data["own"], found, data["said"]
                    continue
                code = process.exitcode  # type: ignore[attr-defined]
                if not progress.exists():
                    raise RuntimeError(f"{name}: its process ended (exit code {code}) before it read a unit")
                here = _finding_of(json.loads(progress.read_text(encoding="utf-8")))
                if here.key in skip or len(skip) >= _MOST_RESTARTS:
                    raise RuntimeError(f"{name}: its process ended (exit code {code}) again, in {here.key}")
                ended = replace(here, ran_out=f"its process ended (exit code {code}) reading it")
                print(f"found: {ended}", flush=True)
                lost.setdefault(name, []).append(ended)
                waiting.append((job, skip | {here.key}))


def _part(text: str) -> tuple[int, int]:
    """``2/8`` as ``(2, 8)``.

    Raises:
        argparse.ArgumentTypeError: It is not a part of that many.
    """
    stated = re.fullmatch(r"([0-9]{1,4})/([0-9]{1,4})", text)
    if stated is None or not 1 <= int(stated[1]) <= int(stated[2]):
        raise argparse.ArgumentTypeError(f"{text!r} is no part: write 1/8 to 8/8 for the parts of eight")
    return int(stated[1]), int(stated[2])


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
        "--kinds", choices=("one", "two", "both", "inside", "apart", "across", "lines", "all"), default="both",
        help=(
            "grow one unit at a time, two kinds of top-level line together, or both (default); "
            "inside: two kinds of line inside one block; "
            "apart: two top-level stanzas whose first words differ; "
            "across: two records in two sections; "
            "lines: a top-level line and a top-level kind of another first word; all: the six"
        ),
    )
    parser.add_argument(
        "--order", choices=("run", "turn", "both"), default="run",
        help=(
            "how two kinds are written together: each kind's copies in one run (default); "
            "turn: one of each in turn (two records in two sections each in its own section); both: the two"
        ),
    )
    parser.add_argument(
        "--translated", action=argparse.BooleanOptionalAction, default=True,
        help="read every other codec's captures translated onto each codec as well (default)",
    )
    parser.add_argument(
        "--stage", choices=("parse", "render", "plan"), default="parse",
        help=(
            "time the codec's parse (default), its render of the tree the parse makes, "
            "or a job from it onto each --onto codec, after the parse"
        ),
    )
    parser.add_argument(
        "--onto", action="append",
        help="with --stage plan, a codec the jobs are onto (default: every public codec)",
    )
    some = parser.add_mutually_exclusive_group()
    some.add_argument(
        "--part", type=_part, default=(1, 1), metavar="K/N",
        help="make every Nth reading of each codec's search, from the Kth (default: every reading)",
    )
    some.add_argument(
        "--count", dest="part", action="store_const", const=(0, 1),
        help="make no reading: say how many each codec's search has, and which list they are",
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument(
        "--memory", type=int, default=600,
        help="megabytes each codec's process may hold; a unit that needs more is a finding (default 600, 0: no cap)",
    )
    args = parser.parse_args(argv)

    names = args.codec or list_public_codecs()
    if args.onto and args.stage != "plan":
        parser.error("--onto is for --stage plan")
    onto = tuple(args.onto or list_public_codecs())
    # A target no codec answers to would make every job fail at once,
    # which reads as quick: a search that finds nothing.
    unknown = sorted(set(onto) - set(list_public_codecs()))
    if unknown:
        parser.error(f"--onto: not a public codec: {', '.join(unknown)}")
    jobs: list[_Job] = [
        (
            name, args.small, args.pair_small, args.floor, args.steep, args.kinds, args.translated,
            args.stage, onto, args.order, args.part,
        )
        for name in names
    ]
    flagged: list[Finding] = []
    print(f"searching {len(jobs)} codec(s), {args.workers} at once, each held to {args.memory or 'any'} MB", flush=True)
    for name, count, found, said in _run(jobs, args.workers, args.memory or None):
        print(f"{name}: {count} capture(s), {len(found)} unit(s) flagged{said}", flush=True)
        flagged += found
    for finding in flagged:
        print(finding)
    print(f"flagged: {len(flagged)}")
    return 1 if flagged else 0


if __name__ == "__main__":
    sys.exit(main())
