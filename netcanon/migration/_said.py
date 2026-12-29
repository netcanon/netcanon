"""A review line the renderer writes for a loss is a warning of the job.

A renderer writes a ``review:`` comment where it leaves a record out,
or writes it otherwise than the tree holds it, for a reason of the
target's own: a VRRP group of a protocol the target does not run, a
trunk of every VLAN on a platform with no word for that, a VLAN
interface with no port to ride on, an SNMP trap host with no community
to send its traps with.  The validation report is made from the tree
before the renderer decides, so it lists none of these, and a job
whose only loss was such a line said ``completed`` (AGENTS.md: "a
warning is not a status").

Each such line is made through :func:`review` (or :func:`review_line`),
which returns the line's words and, where a job is rendering
(:func:`said_while_rendering`, which the pipeline opens around
:meth:`~netcanon.migration.codecs.base.CodecBase.render`), adds a
warning of the job that restates them: ``Review: <where> -- <why>.``.
The line and its warning come from one call, so neither is a copy of
the other.  Outside a job (the sanitiser, a bare render) nothing is
collected and the line is the same text.

The lines of a value a target does not read as one value are made
here too, by :mod:`netcanon.migration._one_value` (:func:`review_line`).
Two kinds of review line are not:

* a DOUBT -- a line that writes the value and asks for a check on the
  device, because no vendor page found says what the device does with
  it ("not established", "check it on the device", "Dell's pages
  disagree"), or says what the device's own form refuses when the
  record is edited there (an OPNsense VLAN device name).  The output
  holds what the source held; the job is not held for it;
* a line a target says another way: in
  :meth:`~netcanon.migration.codecs.base.CodecBase.render_warnings`
  (a credential it cannot carry, an account, a DHCP pool, a bond, the
  AOS-S management plane and VLAN interfaces, the RouterOS ``lo``),
  where the warning is made by the code that decides, or by the check
  of the names two source names share.

``tests/unit/migration/test_a_review_line_holds_the_job.py`` holds every
review line of an output to one of the three, and every call of
:func:`review` or :func:`review_line` in the product to an input that
reaches it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from ._comments import SYNTAX_OF, comment
from ._one_line import as_one_line

#: The warnings of the render at work, where a job is rendering
#: (:func:`said_while_rendering`); ``None`` elsewhere.
_SAID: ContextVar[list[str] | None] = ContextVar("review_lines_said", default=None)

#: The rows of the render at work (:func:`rows_while_rendering`), where a
#: job is rendering; ``None`` elsewhere.
_ROWS: ContextVar[list[str] | None] = ContextVar("rows_of_the_render", default=None)


@contextmanager
def said_while_rendering() -> Iterator[list[str]]:
    """A warning for each review line made through :func:`review` while
    the block runs.

    Read from the lines the renderer makes, as it makes them, so that a
    line and its warning are one.

    Yields:
        The list the warnings are added to, in the order the lines are
        made; each is ``Review: <where> -- <why>.`` (``Review: <why>.``
        where the line names its own place), and never a secret.
    """
    said: list[str] = []
    token = _SAID.set(said)
    try:
        yield said
    finally:
        _SAID.reset(token)


def review(why: str, where: str = "") -> str:
    """The words of a review line for a loss, said as a warning of the
    job that is rendering.

    Args:
        why: What the line says after ``review:``: what was left out or
            written otherwise, and why.  It must not hold a secret.
        where: What the line is in, where its words do not name it (the
            interface whose stanza holds it, say); the warning names it.

    Returns:
        *why*, for the renderer to write after its ``review:`` marker.
    """
    said = _SAID.get()
    if said is not None:
        said.append(f"Review: {where} -- {why}." if where else f"Review: {why}.")
    return why


@contextmanager
def rows_while_rendering() -> Iterator[list[str]]:
    """The rows (``MigrationJob.dropped_tier3_sections``) a renderer has for
    the job while the block runs (:func:`say_in_a_row`).

    For what the renderer alone decides and one row says of the whole
    output, where a review line for each place would say it many times.

    Yields:
        The list the rows are added to, in the order they are made.
    """
    rows: list[str] = []
    token = _ROWS.set(rows)
    try:
        yield rows
    finally:
        _ROWS.reset(token)


def say_in_a_row(row: str) -> None:
    """Add *row* to the job that is rendering; outside a job, nothing."""
    rows = _ROWS.get()
    if rows is not None:
        rows.append(row)


def with_what_was_left_out(
    rendered: str, left_out: list[tuple[str, str]], codec: str,
) -> str:
    """*rendered*, the output of *codec*, with a comment line at its end
    for each interface of *left_out* (``CanonicalIntent._left_out``).

    At the end, and in one place for every target
    (``CodecBase.comments_placed`` moves them where the target reads none
    there): no renderer has a stanza for an interface that is not in its
    tree.  The names were
    put there before the tree's values were written on one line each,
    so each is here.

    Raises:
        KeyError: *codec* is not in
            :data:`~netcanon.migration._comments.SYNTAX_OF`: a comment
            in another platform's syntax is a line its device reads."""
    syntax = SYNTAX_OF[codec]
    # XML allows no ``--`` in a comment.
    separator = "-" if syntax == "xml" else "--"
    lines = [
        comment(
            as_one_line(f"{place} {separator} review: {review(why, place)}"), syntax,
        )
        for place, why in left_out
    ]
    return "\n".join([rendered.rstrip("\n"), *lines]) + "\n"


def review_line(place: str, why: str) -> str:
    """``<place> -- review: <why>``, said as :func:`review` says it, with
    *place* for *where*."""
    return f"{place} -- review: {review(why, place)}"
