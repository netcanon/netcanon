"""What the source states and the tree does not hold, where whether it is
lost depends on the target.

A parser says in a row of ``dropped_tier3_sections`` what it does not
read.  A statement that stands only in an applied configuration group is
in the output all the same where the target writes the group's body back
(``CanonicalIntent.group_content``, between two Junos configs), unless
its line was taken out on the way.  So the parser notes such a loss with
its lines (``CanonicalIntent._lost_unless_in_a_group``), and the pipeline
asks the target which lines it wrote
(:meth:`.base.CodecBase.statements_of_the_groups`).

Public surface:
    * :class:`Loss`
    * :func:`rows_of`
    * :func:`note_losses`
    * :func:`rows_of_what_is_lost`
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Any

from .._tier3_detection import row_that_holds_the_job
from ..canonical.intent import CanonicalIntent
from ..limits import ticked
from ._helpers import a_few_named

#: One statement of a config, its words.
Statement = tuple[str, ...]


@dataclass(frozen=True)
class Loss:
    """One thing the source states and the tree does not hold.

    Attributes:
        head: What the row begins with: the statement's level.
        shown: The name of this one, as a row shows it.
        says: What is not translated of it.
        lines: The statements that say it, where applied groups state all
            of them; empty where one stands outside of any group.
        holds: Whether the row holds the job ``partial``.
    """

    head: str
    shown: str
    says: str
    lines: tuple[Statement, ...] = ()
    holds: bool = True


def rows_of(losses: Iterable[Loss]) -> list[str]:
    """The rows for *losses*, one for each kind: a few are named and the
    rest counted."""
    kinds: dict[tuple[str, str, bool], list[str]] = {}
    for loss in ticked(losses):
        kinds.setdefault((loss.head, loss.says, loss.holds), []).append(loss.shown)
    rows = []
    for (head, says, holds), names in kinds.items():
        row = f"{head} {a_few_named(names)}: {says}"
        rows.append(row_that_holds_the_job(row) if holds else row)
    return rows


def note_losses(intent: CanonicalIntent, losses: Iterable[Loss]) -> list[str]:
    """The rows of those of *losses* that are lost on every target; the
    others are noted on *intent*."""
    everywhere: list[Loss] = []
    for loss in ticked(losses):
        (intent._lost_unless_in_a_group if loss.lines else everywhere).append(loss)
    return rows_of(everywhere)


def rows_of_what_is_lost(tree: Any, written: Callable[[Any], Collection[Statement]]) -> list[str]:
    """The rows for what *tree* notes and the target did not write.

    Args:
        tree: The tree to render, every map applied.
        written: The statements of the groups the target writes back, or
            says itself that it does not; asked only where there is a note.
    """
    noted: list[Loss] = getattr(tree, "_lost_unless_in_a_group", None) or []
    if not noted:
        return []
    there = written(tree)
    return rows_of(loss for loss in noted if not all(line in there for line in loss.lines))
