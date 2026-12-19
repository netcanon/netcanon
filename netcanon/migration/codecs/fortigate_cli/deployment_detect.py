"""
What device a FortiGate configuration says it came from.

A FortiGate's configuration opens with a header line that names the
model by a token, then the FortiOS version and its build::

    #config-version=FGT70G-7.6.6-FW-build3652-260127:opmode=0:vdom=0:user=admin

The token is the model as the device's firmware names it (``FGT70G``
on a 70G, ``FG100E`` on a 100E, as the committed configurations of
those models print it).  Fortinet documents the header's form -- its
best-practices guide on migrating a configuration by its file shows
``#config-version=FGT80F-7.0.6-FW-build0366-220606:...`` -- and
documents no token for any model the model families describe, so a
family lists a token only where a configuration of that model was
seen.  A token no family lists is said to be so, and nothing is
proposed.  A text with no such line names no model, and nothing is
proposed either.

This module reads the token and nothing else of the line: never what
follows the version (``user=`` is the name of the administrator who
saved the file).  It does not decide what the model IS -- that is the
model registry's job
(:func:`netcanon.migration.deployment_detect.propose_deployment`) -- so
it has no table of models to fall out of date.  FortiOS names no member
and no slot, so a detection has one member, with no member number, and
no ``fabric``.  An HA cluster's units have the same names; the header
is one unit's.

What a reader of the result must know, which the detection says in its
notes: the line is a comment.  It names the model of the device that
saved the configuration; nothing in the configuration depends on it,
and a file can be edited.

The notes also say how many header lines could not be read, and a text
whose header lines name two models is proposed as neither: it is the
configuration of more than one device.  When no model is read, the
FIRST note is the reason.

The text is whatever was pasted.  It is read a line at a time, after
the lines of every quoted value that runs over several lines are
emptied (:func:`.parse.without_quoted_values`, as the parser's other
readers read it), so that a line of a certificate or a replacement
message is not taken for a header.  The one pattern applied to a line
is matched at its start, holds no run that can take what the run after
it takes, and its token is at most 32 characters.  So the work grows
with the text and no faster.

Pure functions over text -- no I/O, no codec state.

Raises (:func:`detect_deployment`):
    ParseError: A quoted value is still open at the end of the text.
"""

from __future__ import annotations

import re

from ....models.port_inventory import DetectedDeployment, DetectedMember
from ...limits import ticked
from .parse import without_quoted_values

__all__ = ["detect_deployment"]

#: A line that sets out to state the header.  Anchored at the start of
#: a line.
_OPENS_RE = re.compile(r"^#config-version\b")

#: The header as a FortiGate prints it, up to its build: the token, a
#: hyphen, the version (three numbers) and ``-FW-build``.  Anchored as
#: :data:`_OPENS_RE` is; the token holds no hyphen, so it ends where
#: the version begins.
_HEADER_RE = re.compile(
    r"^#config-version=([A-Za-z0-9]{1,32})-(\d{1,3}\.\d{1,3}\.\d{1,4})-FW-build"
)

_NOTE_MODEL = (
    "The `#config-version` line is a comment: it names the model of the "
    "device that saved the configuration, by the token its firmware "
    "uses.  Nothing in the configuration depends on it, and a file can "
    "be edited.  Fortinet documents no token for the models the model "
    "families describe: a family lists one only where a configuration "
    "of that model was seen."
)

#: The most models one note spells out.  The text is whatever was
#: pasted: a note that listed every model it found was megabytes.
_LISTED = 8


def _listed(parts: list[str]) -> str:
    """The first few of *parts*, and how many more there are."""
    shown = ", ".join(parts[:_LISTED])
    more = len(parts) - _LISTED
    return f"{shown} and {more} more" if more > 0 else shown


def detect_deployment(raw_text: str) -> DetectedDeployment | None:
    """Read what device a FortiGate configuration says it was saved by.

    Args:
        raw_text: The configuration text.

    Returns:
        The detection, or ``None`` when no line begins
        ``#config-version``.  A detection may have NO member: no such
        line could be read as a header in the form a FortiGate prints,
        or the lines name more than one model.  Its FIRST note then
        says why.  With a member, there is one: the token as printed,
        upper-cased, with no member number; ``fabric`` is ``""``.

    Raises:
        ParseError: A quoted value is still open at the end of the text,
            so no line after it can be told from the value's text.
    """
    seen: dict[str, str] = {}
    times: dict[str, int] = {}
    unread = 0
    opened = False
    for line in ticked(without_quoted_values(raw_text).splitlines()):
        if _OPENS_RE.match(line) is None:
            continue
        opened = True
        match = _HEADER_RE.match(line)
        if match is None:
            unread += 1
            continue
        token, version = match.group(1), match.group(2)
        part = token.upper()
        # The token and the version, and nothing after them.
        seen.setdefault(part, f"#config-version={token}-{version}")
        times[part] = times.get(part, 0) + 1
    if not opened:
        return None

    notes: list[str] = []
    members: list[DetectedMember] = []
    evidence: list[str] = []
    if not seen:
        notes.append(
            "The config has lines that begin `#config-version`, but none "
            "could be read as the header a FortiGate prints "
            "(`#config-version=<model>-<version>-FW-build...`)."
        )
    elif len(seen) > 1:
        notes.append(
            f"The config's `#config-version` lines name {len(seen)} models "
            f"({_listed(sorted(seen))}): the text is from more than one "
            f"device, and no device is proposed."
        )
    else:
        ((part, line),) = seen.items()
        members.append(DetectedMember(part=part))
        evidence.append(line)
        notes.append(_NOTE_MODEL)
        if times[part] > 1:
            notes.append(
                f"The config has {times[part]} `#config-version` lines.  A "
                f"FortiGate prints one, so the text may be from more than "
                f"one device of that model."
            )
    if unread:
        notes.append(
            f"{unread} line(s) begin `#config-version` and could not be read "
            f"as the header a FortiGate prints; each was left out."
        )
    return DetectedDeployment(members=members, evidence=evidence, notes=notes)
