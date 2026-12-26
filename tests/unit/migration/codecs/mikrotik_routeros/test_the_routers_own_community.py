"""A router that answers its own SNMP community says so, where the text does not name it.

RouterOS has a community from the factory: ``public``, read-only, from
every address (MikroTik, SNMP), and an export leaves out what is at its
default.  With SNMP on and no line that gives the record's name, the
router answers a community that nobody who reads the text can see.  No
output lets it in, and a row says that the source did.  The forms are
typed by hand, in the short export and in the one that prints every
property.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

HEAD = "# 2026-01-01 00:00:00 by RouterOS 7.14\n/system identity\nset name=r1\n"
ON = "/snmp\nset enabled=yes\n"
LIST = "addresses=192.0.2.0/24"
#: The record as an export of every property prints it, after its name.
VERBOSE = (
    "addresses=::/0 authentication-protocol=MD5 disabled=no "
    "encryption-protocol=DES read-access=yes security=none write-access=no"
)


def _row(version: str = "v1/v2c", access: str = "read-only", hosts: str = "every address") -> str:
    return (
        f"/snmp community: the router's built-in record answers {version} queries, "
        f"{access}, from {hosts}, and no line of the text gives its name; not "
        "translated, so the output gives no access by it"
    )


#: Texts of a router that answers its own community, and the row.
SAID = [
    # No line for the record at all.
    (ON, _row()),
    ("/snmp\nset contact=noc enabled=yes location=hq\n", _row()),
    # Its line gives another of its settings and not its name.
    (f"/snmp community\nset [ find default=yes ] {LIST}\n" + ON, _row(hosts="the hosts of a list")),
    (ON + f"/snmp community\nset 0 {LIST}\n", _row(hosts="the hosts of a list")),
    ("/snmp community\nset [ find default=yes ] write-access=yes\n" + ON, _row(access="read-write")),
    ("/snmp community\nset [find default=yes] security=private\n" + ON, _row(version="SNMPv3")),
    # Another community is stated, and this one is not.
    (f"/snmp community\nadd name=ops {LIST}\n" + ON, _row()),
]

#: Texts that name the record, or of a router that does not answer it.
SILENT = [
    f"/snmp community\nset [ find default=yes ] name=public {VERBOSE}\n" + ON,
    f"/snmp community\nset [ find default=yes ] name=ops {VERBOSE}\n" + ON,
    "/snmp community\nset [ find default=yes ] name=ops\n" + ON,
    "/snmp community\nset public name=ops\n" + ON,
    "/snmp community\nset [ find name=public ] addresses=192.0.2.0/24\n" + ON,
    "/snmp community\nset [ find default=yes ] read-access=no\n" + ON,
    "/snmp community\nset [ find default=yes ] disabled=yes\n" + ON,
    # SNMP is off, or no line switches it on.
    "/snmp\nset enabled=no\n",
    "/snmp\nset contact=noc\n",
    f"/snmp community\nset [ find default=yes ] {LIST}\n",
    f"/snmp community\nadd name=ops {LIST}\n",
    "",
]


def _own(rows: list[str]) -> list[str]:
    return [r for r in rows if "built-in record" in r]


@pytest.mark.parametrize(("text", "row"), SAID)
def test_a_community_the_text_does_not_name_is_said(text: str, row: str) -> None:
    tree = get_codec("mikrotik_routeros").parse(HEAD + text)
    assert _own(tree.dropped_tier3_sections) == [row]
    read = tree.snmp.communities if tree.snmp else []
    assert [c.community for c in read] == (["ops"] if "name=ops" in text else [])


@pytest.mark.parametrize("text", SILENT)
def test_no_row_where_it_is_named_or_answers_no_one(text: str) -> None:
    tree = get_codec("mikrotik_routeros").parse(HEAD + text)
    assert _own(tree.dropped_tier3_sections) == []


@pytest.mark.parametrize("line", ["set enabled=no", "set contact=noc"])
def test_with_snmp_off_the_other_row_speaks(line: str) -> None:
    text = HEAD + f"/snmp community\nadd name=ops\n/snmp\n{line}\n"
    rows = get_codec("mikrotik_routeros").parse(text).dropped_tier3_sections
    assert _own(rows) == []
    assert any("switched off" in r for r in rows)


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "vyos", "mikrotik_routeros"])
@pytest.mark.parametrize(("text", "row"), SAID)
def test_the_job_says_it_and_the_output_does_not_let_it_in(
    text: str, row: str, target: str,
) -> None:
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target), HEAD + text,
        port_rename_map={},
    )
    assert _own(job.dropped_tier3_sections) == [row]
    out = get_codec(target).parse(job.rendered)
    assert "public" not in [c.community for c in (out.snmp.communities if out.snmp else [])]


def test_between_two_routers_the_output_closes_it() -> None:
    """The source answers the record and the output switches it off: the
    job has to say what the source did."""
    codec = get_codec("mikrotik_routeros")
    text = HEAD + "/snmp\nset contact=noc enabled=yes\n"
    job = run_plan_with_checked_names(codec, codec, text, port_rename_map={})
    assert "set [ find default=yes ] disabled=yes\n" in job.rendered
    assert _own(job.dropped_tier3_sections) == [_row()]
    assert _own(codec.parse(job.rendered).dropped_tier3_sections) == []
    assert job.status.value == "completed"
