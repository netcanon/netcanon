"""A codec's search whose process ends in its first unit, for the test
that the cost search starts it again past that unit
(``tests/unit/tools/test_stanza_cost_search.py``).

It is a module of its own because the search starts each codec in a
process of its own: what that process runs is imported there by name.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

UNIT = {
    "codec": "fake", "capture": "a.cfg", "first_line": 3, "lines": 1, "variant": "B",
    "unit": "route 0", "seconds": [0.0, 0.0, None], "with_line": 0, "ran_out": "",
}
KEY = "a.cfg|3|0|B"


def work(job: tuple, skip: frozenset[str], megabytes: int | None, progress: str, result: str) -> None:
    """Says it reads :data:`UNIT`, and ends there unless told to pass
    it over; then says it found nothing."""
    if KEY not in skip:
        Path(progress).write_text(json.dumps(UNIT), encoding="utf-8")
        os._exit(3)
    Path(result).write_text(json.dumps({"own": 1, "found": [], "said": ", passed over"}), encoding="utf-8")


def ends_at_once(job: tuple, skip: frozenset[str], megabytes: int | None, progress: str, result: str) -> None:
    """Ends before it reads a unit."""
    os._exit(4)
