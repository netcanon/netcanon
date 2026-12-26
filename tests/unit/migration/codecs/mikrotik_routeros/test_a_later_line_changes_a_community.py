"""An SNMP community or SNMPv3 user is what the last line of the text leaves of it.

A text may add a community and limit it further down (``set ops
addresses=...``, ``disable ops``).  Read by the lines that give a name
alone, the target answered it to every host, in a job that said nothing.
Each way a line selects is here by hand, with what it leaves.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

HEAD = (
    "# 2026-01-01 00:00:00 by RouterOS 7.14\n/system identity\nset name=r1\n"
    "/snmp\nset enabled=yes\n/snmp community\n"
)
SHIPPED = "set [ find default=yes ] disabled=yes\n"
OPS = "add name=opsread\n"
NOC = "add comment=noc name=nocwrite write-access=yes\n"
USER = (
    "add authentication-password=fakeAuth1 authentication-protocol=SHA1 "
    "encryption-password=fakePriv1 encryption-protocol=AES name=v3ops security=private\n"
)
LIST = "addresses=192.0.2.0/24"
TARGETS = sorted(c if isinstance(c, str) else c.name for c in list_public_codecs())


def _read(lines: str) -> tuple[dict[str, tuple], list[str]]:
    """The communities read (access, networks), and the rows for a line
    that is not tied to a record or for the router's own one."""
    tree = get_codec("mikrotik_routeros").parse(HEAD + lines)
    read = {
        c.community: ("rw" if c.read_write else "ro", list(c.clients or []))
        for c in (tree.snmp.communities if tree.snmp else [])
    }
    rows = [r for r in tree.dropped_tier3_sections if "a later " in r or "built-in record" in r]
    return read, rows


OPS_IS = ("ro", [])
NOC_IS = ("rw", [])
NET = ["192.0.2.0/24"]


@pytest.mark.parametrize(("line", "ops", "noc"), [
    # each way to select
    (f"set opsread {LIST}", ("ro", NET), NOC_IS),
    (f"set numbers=opsread {LIST}", ("ro", NET), NOC_IS),
    (f"set opsread,nocwrite {LIST}", ("ro", NET), ("rw", NET)),
    (f"set [ find name=opsread ] {LIST}", ("ro", NET), NOC_IS),
    (f"set [find where name=nocwrite] {LIST}", OPS_IS, ("rw", NET)),
    (f"set [ find comment=noc ] {LIST}", OPS_IS, ("rw", NET)),
    (f"set [ find default=no ] {LIST}", ("ro", NET), ("rw", NET)),
    (f"set [ find ] {LIST}", ("ro", NET), ("rw", NET)),
    # each thing a line can limit
    ("disable opsread", None, NOC_IS),
    ("set opsread disabled=yes", None, NOC_IS),
    ("remove opsread", None, NOC_IS),
    ("set opsread read-access=no", None, NOC_IS),
    ("set nocwrite write-access=no", OPS_IS, ("ro", [])),
    # the last line wins, whichever way it goes
    ("disable opsread\nenable opsread", OPS_IS, NOC_IS),
    (f"set opsread {LIST}\nset opsread addresses=::/0", OPS_IS, NOC_IS),
    # nothing is taken from a record the line does not tell
    ("set 1 comment=x", OPS_IS, NOC_IS),
    ("set 1 addresses=0.0.0.0/0", OPS_IS, NOC_IS),
    ("set 1 write-access=yes", OPS_IS, NOC_IS),
    ("enable 1", OPS_IS, NOC_IS),
    ("print", OPS_IS, NOC_IS),
    # as it is typed
    ("/snmp community disable opsread", None, NOC_IS),
    ("/snmp/community/disable opsread", None, NOC_IS),
    ("/snmp comm dis opsread; rem nocwrite", None, None),
    ("set opsread addr=192.0.2.0/24", ("ro", NET), NOC_IS),
    ("/ip address\n/snmp community set opsread read=no", None, NOC_IS),
    # 0 is the router's own record, which is off here already
    (f"set 0 {LIST}", OPS_IS, NOC_IS),
])
def test_what_a_later_line_leaves(line: str, ops: tuple | None, noc: tuple | None) -> None:
    read, rows = _read(SHIPPED + OPS + NOC + line + "\n")
    assert read == {k: v for k, v in (("opsread", ops), ("nocwrite", noc)) if v is not None}
    assert rows == []


def test_a_rename_changes_what_later_lines_select() -> None:
    lines = f"set [ find default=yes ] name=newread\nset newread {LIST}\nset public write-access=yes\n"
    assert _read(lines) == ({"newread": ("ro", NET)}, [])


@pytest.mark.parametrize(("line", "how"), [
    ("disable 1", "`disable` selects its record by number"),
    ("remove 2", "`remove` selects its record by number"),
    (f"set 1 {LIST}", "`set` selects its record by number"),
    ("set 1 read-access=no", "`set` selects its record by number"),
    # a community's name is its secret, so a new one gives the old one up
    ("set 1 name=other", "`set` selects its record by number"),
    ("disable OpsRead", "`disable` selects its record by a name in another letter case"),
    ('disable [ find name~"ops" ]', "`disable` selects its record by a search that is not read"),
])
def test_a_limit_that_cannot_be_tied_to_a_record_closes(line: str, how: str) -> None:
    tree = get_codec("mikrotik_routeros").parse(HEAD + SHIPPED + OPS + USER + line + "\n")
    assert tree.snmp.communities == []
    assert tree.snmp.v3_users == []
    assert [r for r in tree.dropped_tier3_sections if "a later `" in r] == [
        f"/snmp community: a later {how}, so the text does not say which record it "
        "limits; not translated: the 2 community or SNMPv3 user record(s) added before it"
    ]


@pytest.mark.parametrize("line", [":do { disable opsread }", "e opsread",
                                  "set opsread read-access no", "Disable opsread",
                                  "/ip address print; disable opsread"])
def test_a_form_that_is_not_read_closes(line: str) -> None:
    read, rows = _read(SHIPPED + OPS + line + "\n")
    assert read == {}
    assert len(rows) == 1 and "a later line is in a form that is not read" in rows[0]


@pytest.mark.parametrize("path", ["/snmp se", "/snmp s", "/snmp Set"])
def test_a_line_that_may_switch_snmp_off_keeps_its_row(path: str) -> None:
    """Read as a line of ``/snmp``, it was in no output and no row."""
    tree = get_codec("mikrotik_routeros").parse(HEAD + SHIPPED + OPS + f"{path} enabled=no\n")
    assert path in tree.dropped_tier3_sections


def test_a_community_added_after_such_a_line_stays() -> None:
    read, rows = _read(SHIPPED + OPS + "disable 1\n" + NOC)
    assert read == {"nocwrite": NOC_IS}
    assert len(rows) == 1 and "the 1 community or SNMPv3 user record(s) added before it" in rows[0]


@pytest.mark.parametrize(("line", "left"), [
    ("disable v3ops", 0), ("remove [ find name=v3ops ]", 0), ("enable v3ops", 1),
])
def test_an_snmpv3_user_of_a_later_line(line: str, left: int) -> None:
    tree = get_codec("mikrotik_routeros").parse(HEAD + SHIPPED + USER + line + "\n")
    assert len(tree.snmp.v3_users) == left


@pytest.mark.parametrize(("line", "read"), [
    # Its name on the line, and no new one: a community with a list.
    (f"set public {LIST}", {"public": ("ro", NET)}),
    (f"set [ find name=public ] {LIST}", {"public": ("ro", NET)}),
    # It answers no one.
    ("disable [ find default=yes ]", {}),
    ("disable 0", {}),
    ("disable public", {}),
    ("set 0 disabled=yes", {}),
    ("remove [ find default=yes ]", {}),
    ("remove 0", {}),
])
def test_the_routers_own_record(line: str, read: dict[str, tuple]) -> None:
    assert _read(line + "\n") == (read, [])


def test_the_routers_own_record_switched_on_again_is_said() -> None:
    read, rows = _read("disable 0\nenable 0\n")
    assert read == {}
    assert len(rows) == 1 and "built-in record answers v1/v2c queries, read-only" in rows[0]


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("line", [
    "disable opsread", "remove opsread", "disable 1", "set opsread name=newread", f"set 1 {LIST}",
])
def test_no_output_answers_the_first_name(target: str, line: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target), HEAD + SHIPPED + OPS + line + "\n",
        port_rename_map={},
    )
    assert "opsread" not in job.rendered
    assert not any("opsread" in row for row in job.dropped_tier3_sections)


@pytest.mark.parametrize("target", TARGETS)
def test_a_list_of_a_later_line_is_the_one_written(target: str) -> None:
    """The output is the one of the text that adds the community so."""
    def job(lines: str) -> str:
        return run_plan_with_checked_names(
            get_codec("mikrotik_routeros"), get_codec(target), HEAD + SHIPPED + lines,
            port_rename_map={},
        ).rendered

    assert job(OPS + f"set opsread {LIST}\n") == job(OPS.replace("name", f"{LIST} name"))
