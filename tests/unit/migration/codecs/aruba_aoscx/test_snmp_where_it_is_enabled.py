"""An AOS-CX SNMP agent answers only on the VRFs ``snmp-server vrf`` names.

The switch enables its SNMP agent on no VRF until a line ``snmp-server
vrf <name>`` names one (HPE, AOS-CX SNMP/MIB Guide of 10.13,
"Configuring SNMP", and the AOS-CX 10.01 command reference,
``snmp-server vrf``, as their text is indexed: the pages refuse an
automated read).  ``default`` is the global table.  The tree holds no
agent's VRF, and every output answers a community or a user, and sends
a trap, in the global table.

Up to 0.8.2 the parser passed those lines over, so a switch whose agent
answered no one came out on every target as one that answers; and the
renderer wrote no such line, so an AOS-CX output answered no one.

Each form is typed here by hand with what it states, and sent onto every
public codec; the output is read as TEXT for the community, the user and
the host.  An AOS-CX output is read by a reader that applies the
switch's rule itself, never by the codec's parser, which would agree
with its own renderer.  Each check is handed the defect it is for.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.aruba_aoscx import parse as cx_parse
from netcanon.migration.codecs.aruba_aoscx import render as cx_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

PUBLIC = sorted(list_public_codecs())

COMMUNITY = "fakeVrfCommunity"
USER = "fakeVrfUser"
HOST = "192.0.2.77"
VALUES = (COMMUNITY, USER, HOST)

BODY = (
    f"snmp-server community {COMMUNITY}\n"
    "snmp-server system-location fakeLab\n"
    f"snmpv3 user {USER} auth sha auth-pass plaintext fakeAuthPass "
    "priv aes priv-pass plaintext fakePrivPass\n"
    f"snmp-server host {HOST} trap version v2c community {COMMUNITY}\n"
)

ON = "snmp-server vrf default\n"


def _text(before: str = "", after: str = "") -> str:
    return "hostname r1\n" + before + BODY + after


#: Each form, and whether its community, its user and its host are
#: answered and sent in the global table: typed by hand.
FORMS: dict[str, tuple[str, bool]] = {
    "no line": (_text(), False),
    "the default VRF": (_text(ON), True),
    "the default VRF, last": (_text(after=ON), True),
    "another VRF": (_text("snmp-server vrf mgmt\n"), False),
    "another VRF and the default": (_text("snmp-server vrf mgmt\n" + ON), True),
}


def _named(out: str) -> set[str]:
    """Which of :data:`VALUES` *out* names anywhere, a comment included."""
    return {value for value in VALUES if value in out}


def _answered_by_hand(out: str) -> list[str]:
    """The communities an AOS-CX text answers in the global table, read
    by the switch's rule: a line ``snmp-server community <name>`` in
    column 0, where a line ``snmp-server vrf default`` enables the agent
    there; none where no such line does."""
    lines = out.splitlines()
    if "snmp-server vrf default" not in lines:
        return []
    return [
        line.split()[2] for line in lines
        if line.startswith("snmp-server community ") and len(line.split()) >= 3
    ]


#: How the rows that say an agent's community, user or host is not
#: translated begin: left out (``disabled:``), or answered in another
#: VRF (``snmp-server vrf:``).
_SAID = ("disabled: snmp", "snmp-server vrf:")


def _check_the_tree(text: str, read: bool) -> None:
    tree = get_codec("aruba_aoscx").parse(text)
    snmp = tree.snmp
    assert snmp is not None
    assert snmp.location == "fakeLab"
    got = (
        [c.community for c in snmp.communities],
        [u.name for u in snmp.v3_users],
        [h.address for h in snmp.trap_hosts],
    )
    assert got == (([COMMUNITY], [USER], [HOST]) if read else ([], [], []))
    rows = tree.dropped_tier3_sections
    for row in rows:
        assert not any(value in row for value in VALUES), row
    said = [row for row in rows if row.startswith(_SAID)]
    assert bool(said) != read, said


def _check_onto(target: str, text: str, read: bool) -> None:
    job = run_plan_with_checked_names(
        get_codec("aruba_aoscx"), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, job.error
    named = _named(job.rendered)
    if read:
        assert COMMUNITY in named, (target, named)
    else:
        assert named == set(), (target, named)
        assert any(row.startswith(_SAID) for row in job.dropped_tier3_sections), target
    if target == "aruba_aoscx":
        assert _answered_by_hand(job.rendered) == ([COMMUNITY] if read else [])


@pytest.mark.parametrize("form", sorted(FORMS))
def test_the_tree_holds_what_the_form_states(form: str) -> None:
    """The community, the user and the host are the tree's where the
    agent is enabled on the default VRF; elsewhere none is, and a row
    that names none of them says why.  The location is read in each."""
    _check_the_tree(*FORMS[form])


@pytest.mark.parametrize("target", PUBLIC)
@pytest.mark.parametrize("form", sorted(FORMS))
def test_each_form_onto_each_target(form: str, target: str) -> None:
    """What an agent enabled nowhere in the global table holds is in no
    output, and a row of the job says so; what one that is enabled there holds is
    in every output, and an AOS-CX output answers it."""
    _check_onto(target, *FORMS[form])


def test_another_vendors_community_is_answered_on_aoscx() -> None:
    """A community from another grammar comes out on AOS-CX with the line
    that enables the agent, before the community."""
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("aruba_aoscx"),
        f"hostname r1\nsnmp-server community {COMMUNITY} RO\n", port_rename_map={},
    )
    assert job.rendered, job.error
    assert _answered_by_hand(job.rendered) == [COMMUNITY]
    lines = job.rendered.splitlines()
    assert lines.index("snmp-server vrf default") < lines.index(
        f"snmp-server community {COMMUNITY}",
    )


def test_no_line_is_written_for_location_alone() -> None:
    """An agent with nothing to answer is written as it was: no VRF."""
    tree = get_codec("aruba_aoscx").parse("hostname r1\nsnmp-server system-location fakeLab\n")
    out = get_codec("aruba_aoscx").render(tree)
    assert "snmp-server system-location fakeLab" in out.splitlines()
    assert "snmp-server vrf default" not in out.splitlines()


class TestEachCheckFails:
    """Each check, handed the defect it is for."""

    def test_a_parser_that_reads_every_agent_as_enabled(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(cx_parse, "_snmp_vrfs", lambda raw: {cx_parse.DEFAULT_VRF})
        text, read = FORMS["no line"]
        with pytest.raises(AssertionError):
            _check_the_tree(text, read)
        with pytest.raises(AssertionError):
            _check_onto("cisco_iosxe_cli", text, read)

    def test_a_parser_that_reads_no_agent_as_enabled(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(cx_parse, "_snmp_vrfs", lambda raw: set())
        text, read = FORMS["the default VRF"]
        with pytest.raises(AssertionError):
            _check_the_tree(text, read)
        with pytest.raises(AssertionError):
            _check_onto("cisco_iosxe_cli", text, read)

    def test_a_renderer_that_writes_no_vrf(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = cx_render._render_snmp

        def without(*args, **kwargs):
            return [ln for ln in real(*args, **kwargs) if ln != "snmp-server vrf default"]

        monkeypatch.setattr(cx_render, "_render_snmp", without)
        text, read = FORMS["the default VRF"]
        with pytest.raises(AssertionError):
            _check_onto("aruba_aoscx", text, read)

    def test_the_reader_by_hand(self) -> None:
        assert _answered_by_hand(f"snmp-server community {COMMUNITY}\n") == []
        assert _answered_by_hand(f"{ON}snmp-server community {COMMUNITY}\n") == [COMMUNITY]
        assert _answered_by_hand(f"! {ON}snmp-server community {COMMUNITY}\n") == []
