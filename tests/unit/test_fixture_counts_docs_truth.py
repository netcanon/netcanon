"""Every capture count a fixture document prints is the directory's.

``tests/fixtures/real/<vendor>/`` holds the committed captures, and two
documents print how many each vendor has: the "Current corpus
snapshot" table in ``WANTED.md`` (what a contributor reads to see what
is still wanted) and the Summary table in ``RESULTS.md`` (the source of
truth for each codec's certification).  A capture committed without
both rows moving is a document that understates the corpus, and both
had fallen behind for several vendors before this test.

So the counts are read from the tables and compared, vendor by vendor,
with the files: equality, not a lower bound, so a capture removed is
caught as well as one added.  The Summary's TOTAL row is the sum.  And
``NOTICE.md`` has a provenance row for every capture, named as the
file is.

A capture is a file in a vendor's directory with one of the suffixes
``tests/unit/migration/test_real_captures.py`` reads; any other file
there must be a note (``.md``), so that a capture with a new suffix is
not left out of both counts at once.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REAL = ROOT / "tests" / "fixtures" / "real"

#: The suffixes ``test_real_captures._discover_fixtures`` reads.
CAPTURE_SUFFIXES = {".txt", ".cfg", ".xml", ".conf", ".rsc", ".set"}

#: RESULTS.md's Summary names a codec; a directory is named for a
#: vendor.  None: a codec with no directory, whose row says 0 real.
SUMMARY_ROW_DIRECTORY: dict[str, str | None] = {
    "cisco_iosxe_cli": "cisco_iosxe",
    "cisco_iosxe (NETCONF)": None,
    "opnsense": "opnsense",
    "mikrotik_routeros": "mikrotik",
    "fortigate_cli": "fortigate",
    "aruba_aoss": "aruba_aoss",
    "arista_eos": "arista_eos",
    "juniper_junos": "junos",
    "cisco_nxos": "cisco_nxos",
    "cisco_iosxr": "cisco_iosxr",
    "aruba_aoscx": "aruba_aoscx",
    "vyos": "vyos",
    "dell_os10": "dell_os10",
}

# ``| **name** (qualifier) | **13** in ...`` -- the name in bold, an
# optional qualifier outside it, then the count leading the next cell,
# bold or not.
_ROW = re.compile(
    r"^\|[ \t]*\*\*([A-Za-z0-9_]+)\*\*([^|]*)\|[ \t]*(?:\*\*)?(\d+)\b"
)


def _vendor_dirs() -> list[Path]:
    return [
        d for d in sorted(REAL.iterdir())
        if d.is_dir() and not d.name.startswith((".", "_"))
    ]


def _captures(directory: Path) -> list[Path]:
    return [
        p for p in sorted(directory.iterdir())
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() in CAPTURE_SUFFIXES
    ]


def _counts() -> dict[str, int]:
    return {d.name: len(_captures(d)) for d in _vendor_dirs()}


def _section(document: str, heading: str) -> list[str]:
    """The lines under ``## heading``, up to the next ``## ``."""
    lines = (REAL / document).read_text(encoding="utf-8").splitlines()
    start = lines.index(f"## {heading}")
    rest = lines[start + 1:]
    end = next(
        (i for i, line in enumerate(rest) if line.startswith("## ")),
        len(rest),
    )
    return rest[:end]


def _rows(lines: list[str]) -> dict[str, int]:
    """``{name: count}`` for each table row of *lines* that has one.

    A qualifier written after the bold name is kept with it, trimmed
    (``cisco_iosxe (NETCONF)``); a name met twice is refused, since the
    second row would hide the first.
    """
    rows: dict[str, int] = {}
    for line in lines:
        match = _ROW.match(line)
        if match is None:
            continue
        name = f"{match.group(1)} {match.group(2).strip()}".strip()
        assert name not in rows, f"two rows for {name!r}"
        rows[name] = int(match.group(3))
    return rows


def test_every_file_of_a_vendor_directory_is_a_capture_or_a_note() -> None:
    others = [
        str(p.relative_to(REAL))
        for d in _vendor_dirs()
        for p in sorted(d.iterdir())
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() not in CAPTURE_SUFFIXES | {".md"}
    ]
    assert not others, (
        f"files that are neither a capture nor a note: {others}.  A "
        "capture with a new suffix is read by no test and counted in no "
        "document: add the suffix to CAPTURE_SUFFIXES here and to "
        "_discover_fixtures in tests/unit/migration/test_real_captures.py."
    )


def test_the_corpus_snapshot_in_wanted_counts_each_directory() -> None:
    stated = _rows(_section("WANTED.md", "Current corpus snapshot"))
    assert stated == _counts(), (
        "WANTED.md's 'Current corpus snapshot' table and the directories "
        f"of tests/fixtures/real/ disagree.\n  table: {stated}\n"
        f"  files: {_counts()}"
    )


def test_the_summary_in_results_counts_each_directory() -> None:
    stated = _rows(_section("RESULTS.md", "Summary"))
    total = stated.pop("TOTAL", None)
    assert set(stated) == set(SUMMARY_ROW_DIRECTORY), (
        "RESULTS.md's Summary has rows this test does not map to a "
        "directory, or lacks one it does: "
        f"{sorted(set(stated) ^ set(SUMMARY_ROW_DIRECTORY))}.  "
        "Map a new codec in SUMMARY_ROW_DIRECTORY."
    )
    counts = _counts()
    mapped = {d for d in SUMMARY_ROW_DIRECTORY.values() if d is not None}
    assert mapped == set(counts), (
        f"directories with no Summary row: {sorted(set(counts) - mapped)}"
    )
    files = {
        name: counts[d] if d is not None else 0
        for name, d in SUMMARY_ROW_DIRECTORY.items()
    }
    assert stated == files, (
        "RESULTS.md's Summary and the directories disagree.\n"
        f"  table: {stated}\n  files: {files}"
    )
    assert total == sum(counts.values()), (
        f"RESULTS.md's Summary TOTAL is {total}; the directories hold "
        f"{sum(counts.values())} captures."
    )


def test_notice_has_a_row_for_each_capture() -> None:
    notice = (REAL / "NOTICE.md").read_text(encoding="utf-8")
    missing = [
        str(p.relative_to(REAL))
        for d in _vendor_dirs()
        for p in _captures(d)
        if f"`{p.name}`" not in notice
    ]
    assert not missing, (
        f"captures with no provenance row in NOTICE.md: {missing}"
    )


def test_a_row_is_read_whichever_way_it_is_written() -> None:
    """The reader is held to each shape the two tables use, and to a
    row it must not take, so that a table it silently stopped reading
    is not an empty match that a count compared against nothing."""
    assert _rows([
        "| **cisco_iosxe** | 13 (one is refused) | 16.9 |",
        "| **dell_os10** | **9** | none |",
        "| **cisco_iosxe_cli** | **13** in `real/` | x |",
        "| **cisco_iosxe** (NETCONF) | 0 real (1 synthetic) | - |",
        "| **TOTAL** | **100** | - |",
        "| Codec | Fixtures | OS versions |",
        "|---|---:|---:|",
        "| **vyos** | VyOS 1.3 | none |",
    ]) == {
        "cisco_iosxe": 13,
        "dell_os10": 9,
        "cisco_iosxe_cli": 13,
        "cisco_iosxe (NETCONF)": 0,
        "TOTAL": 100,
    }
