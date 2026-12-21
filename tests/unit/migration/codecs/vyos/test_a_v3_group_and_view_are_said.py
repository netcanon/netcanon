"""A VyOS SNMPv3 group and view, which the tree has no form for, are rows.

VyOS gives an SNMPv3 user a ``group``, and the group the ``view`` its
users read, with a ``mode`` and a ``seclevel``; a view is a list of
OIDs (VyOS documentation, "SNMP", ``service snmp v3 group`` and ``view``).
The tree holds a user's group by its name and nothing of the group or
the view.  Up to 0.8.2 the parser read neither and gave no row for
either, so a job from VyOS left them out with nothing said.  Now each
node of ``service snmp v3`` no reader takes is a row of its path, never
its name or a value under it.

The forms are typed by hand, in the ``set`` form and in braces, with the
rows each is to give.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import parse as vp
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

USER_SET = [
    "set service snmp v3 engineid 000000000000000000000001",
    "set service snmp v3 user fakeV3User auth plaintext-password fakeAuthPass",
    "set service snmp v3 user fakeV3User auth type sha",
    "set service snmp v3 user fakeV3User privacy plaintext-password fakePrivPass",
    "set service snmp v3 user fakeV3User privacy type aes",
    "set service snmp v3 user fakeV3User group fakeGroup",
]

USER_BRACE = [
    "            engineid 000000000000000000000001",
    "            user fakeV3User {",
    "                auth {",
    "                    plaintext-password fakeAuthPass",
    "                    type sha",
    "                }",
    "                group fakeGroup",
    "                privacy {",
    "                    plaintext-password fakePrivPass",
    "                    type aes",
    "                }",
    "            }",
]


def _set(*lines: str) -> str:
    return "\n".join(["set system host-name r1", *USER_SET, *lines]) + "\n"


def _brace(*lines: str) -> str:
    return "\n".join([
        "system {", "    host-name r1", "}",
        "service {", "    snmp {", "        v3 {",
        *USER_BRACE, *lines,
        "        }", "    }", "}",
    ]) + "\n"


GROUP = "service snmp v3 group"
VIEW = "service snmp v3 view"

#: Each form, and the rows it gives, typed by hand.  A view a group
#: reads here is a view of every object (``oid 1``), which keeps the
#: user: a group that reads fewer objects leaves its user out, in a row
#: of its own (``tests/unit/migration/test_a_v3_user_in_a_restricted_group.py``).
FORMS = {
    "set: a group and its view": (_set(
        "set service snmp v3 group fakeGroup mode ro",
        "set service snmp v3 group fakeGroup seclevel priv",
        "set service snmp v3 group fakeGroup view fakeView",
        "set service snmp v3 view fakeView oid 1",
    ), [GROUP, VIEW]),
    "set: a view that excludes an OID": (_set(
        "set service snmp v3 view fakeView oid 1.3.6.1 exclude 1.3.6.1.2",
    ), [VIEW]),
    "brace: a group and its view": (_brace(
        "            group fakeGroup {",
        "                mode ro",
        "                seclevel priv",
        "                view fakeView",
        "            }",
        "            view fakeView {",
        "                oid 1 {",
        "                }",
        "            }",
    ), [GROUP, VIEW]),
    "brace: a group with nothing under it, on one line": (_brace(
        "            group fakeGroup { }",
    ), [GROUP]),
    "brace: two groups": (_brace(
        "            group fakeGroup {",
        "                view fakeView",
        "            }",
        "            group fakeOther {",
        "                view fakeView",
        "            }",
        "            view fakeView {",
        "                oid 1 {",
        "                }",
        "            }",
    ), [GROUP, VIEW]),
    "set: a user, its engine id, no group and no view": (_set(), []),
    "brace: a user, its engine id, no group and no view": (_brace(), []),
}


def _v3_rows(text: str) -> list[str]:
    tree = get_codec("vyos").parse(text)
    return [r for r in tree.dropped_tier3_sections if r.startswith("service snmp v3")]


@pytest.mark.parametrize("form", sorted(FORMS))
def test_each_form_gives_its_rows(form: str) -> None:
    text, want = FORMS[form]
    assert _v3_rows(text) == want


@pytest.mark.parametrize("form", sorted(FORMS))
def test_a_row_shows_no_name_and_no_value(form: str) -> None:
    text, _ = FORMS[form]
    for row in get_codec("vyos").parse(text).dropped_tier3_sections:
        for word in ("fakeGroup", "fakeOther", "fakeView", "1.3.6.1", "ro", "priv"):
            assert word not in row.split(), (row, word)


def test_the_user_is_read_as_before() -> None:
    """The user keeps its group's name, its protocols and its keys."""
    text, _ = FORMS["set: a group and its view"]
    snmp = get_codec("vyos").parse(text).snmp
    assert snmp is not None
    assert [(u.name, u.group, u.auth_protocol, u.priv_protocol) for u in snmp.v3_users] == [
        ("fakeV3User", "fakeGroup", "sha", "aes"),
    ]


def test_a_job_from_vyos_says_them() -> None:
    """Onto VyOS itself: the user is written with its group's name and the
    output declares no group and no view, so the job says both."""
    text, _ = FORMS["brace: a group and its view"]
    job = run_plan_with_checked_names(
        get_codec("vyos"), get_codec("vyos"), text, port_rename_map={},
    )
    assert job.rendered, job.error
    assert GROUP in job.dropped_tier3_sections
    assert VIEW in job.dropped_tier3_sections
    assert "group fakeGroup" in job.rendered
    assert "fakeView" not in job.rendered


def test_the_rows_are_bounded() -> None:
    """A text of many words under ``v3`` has the rows every other node no
    reader takes has: past :data:`LEFT_OUT_ROWS_SHOWN`, one row counts
    the rest."""
    text = _set(*(f"set service snmp v3 fakeword{n} x" for n in range(LEFT_OUT_ROWS_SHOWN * 3)))
    rows = get_codec("vyos").parse(text).dropped_tier3_sections
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1, rows
    assert rows[-1].startswith(f"({LEFT_OUT_ROWS_SHOWN * 2} more ")


def test_a_reader_that_says_nothing_is_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check above, handed a parser that takes a group and a view for
    read, fails."""
    monkeypatch.setattr(vp, "_V3_READ", vp._V3_READ | {"group", "view"})
    with pytest.raises(AssertionError):
        test_each_form_gives_its_rows("set: a group and its view")
    with pytest.raises(AssertionError):
        test_each_form_gives_its_rows("brace: a group and its view")
