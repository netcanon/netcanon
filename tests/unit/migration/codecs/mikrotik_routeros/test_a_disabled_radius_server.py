"""A RADIUS server the router holds disabled is in no output, and a row says so.

``/radius`` has ``disabled`` (``no`` by default; MikroTik, RADIUS), and an
export prints ``disabled=yes`` on the entry's own line.  Read as a server
in use, the target asked a server the source did not.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

HEAD = "# 2026-01-01 00:00:00 by RouterOS 7.14\n/system identity\nset name=r1\n"
#: Logins are to be asked of RADIUS, and one account is local.
LOGINS = "/user\nadd group=full name=ops password=fakePass1\n/user aaa\nset use-radius=yes\n"
OFF = "add address=192.0.2.5 disabled=yes secret=fakeRadiusOff service=login\n"
ON = "add address=192.0.2.6 secret=fakeRadiusOn service=login\n"
ROW = (
    "disabled: radius server (a RADIUS server the source holds disabled, so "
    "it is asked nothing; not translated)"
)
TARGETS = sorted(c if isinstance(c, str) else c.name for c in list_public_codecs())


def _rows(rows: list[str]) -> list[str]:
    return [r for r in rows if "radius server" in r]


@pytest.mark.parametrize(("lines", "hosts", "rows"), [
    (OFF, [], [ROW]),
    (OFF + ON, ["192.0.2.6"], [ROW]),
    (OFF + ON + OFF, ["192.0.2.6"], [ROW[:-1] + "; 2 statements)"]),
    (ON, ["192.0.2.6"], []),
    (ON.replace(" secret", " disabled=no secret"), ["192.0.2.6"], []),
])
def test_what_is_read(lines: str, hosts: list[str], rows: list[str]) -> None:
    tree = get_codec("mikrotik_routeros").parse(HEAD + "/radius\n" + lines)
    assert [s.host for s in tree.radius_servers] == hosts
    assert _rows(tree.dropped_tier3_sections) == rows


def test_entries_of_two_sections_share_a_row() -> None:
    tree = get_codec("mikrotik_routeros").parse(HEAD + "/radius\n" + OFF + "/user\n/radius\n" + OFF)
    assert _rows(tree.dropped_tier3_sections) == [ROW[:-1] + "; 2 statements)"]


@pytest.mark.parametrize("target", TARGETS)
def test_no_output_holds_it(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target),
        HEAD + LOGINS + "/radius\n" + OFF + ON, port_rename_map={},
    )
    assert _rows(job.dropped_tier3_sections) == [ROW]
    assert "192.0.2.5" not in job.rendered
    assert "fakeRadiusOff" not in job.rendered


@pytest.mark.parametrize("target", TARGETS)
def test_logins_are_not_sent_to_a_server_that_is_not_there(target: str) -> None:
    """The disabled server is the only one, and the router's logins ask
    RADIUS: the output is the one of the same text with no server, so
    nothing in it points at RADIUS."""
    source, codec = get_codec("mikrotik_routeros"), get_codec(target)
    text = HEAD + LOGINS
    job = run_plan_with_checked_names(source, codec, text + "/radius\n" + OFF, port_rename_map={})
    without = run_plan_with_checked_names(source, codec, text, port_rename_map={})
    assert _rows(job.dropped_tier3_sections) == [ROW]
    assert "radius" not in job.rendered.lower()
    assert job.rendered == without.rendered
    assert job.status == without.status
