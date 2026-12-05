"""An SNMPv3 user whose group restricts it is left out, and said.

The tree holds an SNMPv3 user's group by its NAME and nothing of the
group: not its level, nor the views its users may read, write or be
sent, nor an ACL or a context it is bound to.  On IOS-XE, EOS and OS10
a group states those (``snmp-server group <g> v3 <level> read <view>
...``, ``snmp-server view <view> <subtree> included | excluded``), and
each target was handed the user alone.  Up to 0.8.1 an IOS-XE user
whose group read one subtree was written onto FortiOS, RouterOS and
AOS-CX able to read every object, and onto most of the others in a
group the output does not declare, in jobs that said ``completed``.  A
user whose own line names an ACL was the same from OS10, which dropped
the ACL; from IOS-XE such a line matched nothing, and the user was lost
with nothing said.

As a community restricted to a view is (``Communities``), such a user
is left out at the parse and counted in a row
(:class:`netcanon.migration.codecs._helpers.V3Groups`), and so is every
trap host sent notifications as the user: left behind, it is a host
the target is told to send as a user it does not have.  What is
checked here:

* each form, typed by hand in each of the three grammars, with what it
  states written beside it: whether the user is restricted;
* the row, which counts users and names none;
* every public codec as a target: the output read as TEXT, where the
  user's name is on no line, a trap host's included;
* the same check handed the parsers with the rule taken out, which
  fails;
* the committed inputs: how many users each leaves out, compared for
  equality.

Still open, and pinned (:data:`STILL_OPEN`): Junos (``vacm access``)
and VyOS (``service snmp v3 group``) state a group's views in grammars
of their own, and keep such a user.  A user in a group that names no
view reads its platform's default view, which the tree has no form for
either; such a user is kept, as is one whose group the config does not
state.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import NamedTuple

import pytest

from netcanon.migration.codecs._helpers import V3Groups
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

PUBLIC = list_public_codecs()

#: The user every form states.
USER = "mon1"


class Grammar(NamedTuple):
    """How one platform writes a view, a v3 group line and a v3 user."""

    codec: str
    #: ``snmp-server group G <this> priv ...``: the word for v3.
    v3: str
    #: The user's line, with its keys (made-up words).
    user: str
    #: What a v1 or v2c group line says in place of :attr:`v3`.
    v2c: str


GRAMMARS = {
    "cisco_iosxe_cli": Grammar(
        "cisco_iosxe_cli", "v3",
        f"snmp-server user {USER} G v3 auth sha fakeAuthWord1 priv aes 128 fakePrivWord1",
        "v2c",
    ),
    "arista_eos": Grammar(
        "arista_eos", "v3",
        f"snmp-server user {USER} G v3 auth sha fakeAuthWord1 priv aes fakePrivWord1",
        "v2c",
    ),
    "dell_os10": Grammar(
        "dell_os10", "3",
        f"snmp-server user {USER} G 3 auth sha fakeAuthWord1 priv aes fakePrivWord1",
        "2c",
    ),
}


class Form(NamedTuple):
    """One way a config states a user's group, and whether the group
    (or the user's line) restricts the user, written out by hand."""

    #: ``snmp-server view`` lines: (view, subtree, included | excluded).
    views: tuple[tuple[str, str, str], ...]
    #: The words after ``priv`` on the group's v3 line; ``None``: the
    #: config states no group line.
    group: str | None
    restricted: bool
    #: Words after the user's keys on its line.
    user_tail: str = ""
    #: A v1/v2c line of the same group, the words after its version.
    v2c_line: str = ""
    #: The grammars that have the form; empty: all three.
    only: frozenset[str] = frozenset()


_ONLYSYS = (("ONLYSYS", "1.3.6.1.2.1.1", "included"),)
_ALL = (("ALL", "iso", "included"),)

FORMS = {
    # The group reads one subtree (the system group).
    "one subtree": Form(_ONLYSYS, "read ONLYSYS", True),
    # A view of the root, included: every object.
    "every object": Form(_ALL, "read ALL write ALL notify ALL", False),
    "every object, by number": Form((("ALL", "1", "included"),), "read ALL", False),
    # The internet subtree is not every object: IEEE MIBs (LLDP-MIB,
    # 1.0.8802) are outside it.  The committed OS10 inputs read it.
    "the internet subtree": Form((("NET", "1.3.6.1", "included"),), "read NET", True),
    "every object but one subtree": Form(
        (*_ALL, ("ALL", "1.3.6.1.6.3.15", "excluded")), "read ALL", True,
    ),
    # A view the config does not define gives the user nothing to read.
    "a view nobody defines": Form((), "read NOSUCH", True),
    "a write view of one subtree": Form((*_ALL, *_ONLYSYS), "read ALL write ONLYSYS", True),
    "a notify view of one subtree": Form((*_ALL, *_ONLYSYS), "read ALL notify ONLYSYS", True),
    # No view named: the platform's default, which the tree cannot say
    # either; kept.
    "no view": Form((), "", False),
    # No group line at all; kept.
    "no group line": Form((), None, False),
    # A v2c line of the group names a view; the v3 line names none.
    "a v2c line names a view": Form(_ONLYSYS, "", False, v2c_line="read ONLYSYS"),
    # The group is bound to a context (IOS-XE, EOS).
    "a context": Form(
        _ALL, "context VRF1 read ALL", True,
        only=frozenset({"cisco_iosxe_cli", "arista_eos"}),
    ),
    # The group names an ACL (IOS-XE).
    "an ACL on the group": Form(
        _ALL, "read ALL access 10", True, only=frozenset({"cisco_iosxe_cli"}),
    ),
    # The user's own line names an ACL (IOS-XE, OS10).
    "an ACL on the user's line": Form(
        _ALL, "read ALL", True, user_tail=" access 10",
        only=frozenset({"cisco_iosxe_cli", "dell_os10"}),
    ),
}


def _text(grammar: Grammar, form: Form, trap_host: bool = False) -> str:
    """The config of *form* in *grammar*."""
    lines = ["hostname r1"]
    lines += [f"snmp-server view {view} {subtree} {how}" for view, subtree, how in form.views]
    if form.v2c_line:
        lines.append(f"snmp-server group G {grammar.v2c} {form.v2c_line}")
    if form.group is not None:
        lines.append(f"snmp-server group G {grammar.v3} priv {form.group}".rstrip())
    lines.append(grammar.user + form.user_tail)
    if trap_host:
        lines.append(f"snmp-server host 192.0.2.9 version 3 priv {USER}")
    return "\n".join(lines) + "\n"


CASES = [
    (codec, name) for codec in GRAMMARS for name, form in FORMS.items()
    if not form.only or codec in form.only
]


def _users(codec: str, text: str) -> tuple[list[str], list[str]]:
    """The users *codec* parses from *text*, and its rows of users."""
    tree = get_codec(codec).parse(text)
    users = [user.name for user in tree.snmp.v3_users] if tree.snmp else []
    rows = [row for row in tree.dropped_tier3_sections if row.startswith("snmp-server user:")]
    return users, rows


def _hosts(codec: str, text: str) -> list[str]:
    """The users the trap hosts *codec* parses from *text* are sent as."""
    tree = get_codec(codec).parse(text)
    return [host.v3_user for host in tree.snmp.trap_hosts] if tree.snmp else []


@pytest.mark.parametrize(("codec", "name"), CASES)
def test_each_form(codec: str, name: str) -> None:
    form = FORMS[name]
    users, rows = _users(codec, _text(GRAMMARS[codec], form))
    if form.restricted:
        assert users == []
        assert len(rows) == 1
        assert rows[0].startswith("snmp-server user: 1 SNMPv3 user(s) restricted")
        assert "and 0 trap host(s)" in rows[0]
        assert USER not in rows[0]
    else:
        assert (users, rows) == ([USER], [])


@pytest.mark.parametrize(("codec", "name"), CASES)
def test_a_trap_host_sent_as_the_user_goes_with_it(codec: str, name: str) -> None:
    form = FORMS[name]
    text = _text(GRAMMARS[codec], form, trap_host=True)
    users, rows = _users(codec, text)
    if form.restricted:
        assert (users, _hosts(codec, text)) == ([], [])
        assert "and 1 trap host(s)" in rows[0]
    else:
        assert (users, _hosts(codec, text), rows) == ([USER], [USER], [])


@functools.cache
def _plan(source: str, text: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _lines_naming(text: str, word: str) -> list[str]:
    """The lines of *text* in which *word* stands as a word of its own."""
    alone = re.compile(r"(?<![\w.-])" + re.escape(word) + r"(?![\w.-])")
    return [line.strip() for line in text.splitlines() if alone.search(line)]


def _written(source: str, text: str, plan=_plan) -> dict[str, list[str]]:
    """The lines of each target's output that name the user and ask for
    no check, by target."""
    found: dict[str, list[str]] = {}
    for target in PUBLIC:
        job = plan(source, text, target)
        lines = [
            line for line in _lines_naming(job.rendered or "", USER)
            if "review" not in line
        ]
        if lines:
            found[target] = lines
    return found


@pytest.mark.parametrize("codec", sorted(GRAMMARS))
def test_no_target_is_given_the_user(codec: str) -> None:
    text = _text(GRAMMARS[codec], FORMS["one subtree"])
    assert _written(codec, text) == {}


@pytest.mark.parametrize("codec", sorted(GRAMMARS))
def test_a_user_kept_is_written(codec: str) -> None:
    """A check that read no output naming the user would pass the one
    above: a user in a group of every object is written, on FortiOS
    and RouterOS among others."""
    text = _text(GRAMMARS[codec], FORMS["every object"])
    written = _written(codec, text)
    assert {"fortigate_cli", "mikrotik_routeros", "aruba_aoscx"} <= set(written)


@pytest.mark.parametrize("codec", sorted(GRAMMARS))
def test_no_target_is_given_the_host(codec: str) -> None:
    """Not even on a line that asks for a check."""
    text = _text(GRAMMARS[codec], FORMS["one subtree"], trap_host=True)
    named = [
        target for target in PUBLIC
        if _lines_naming(_plan(codec, text, target).rendered or "", USER)
    ]
    assert named == []


@pytest.mark.parametrize("codec", sorted(GRAMMARS))
def test_the_check_fails_with_the_rule_taken_out(
    codec: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With every user kept, as up to 0.8.1, the user is written with
    no restriction on FortiOS, RouterOS and AOS-CX."""
    monkeypatch.setattr(V3Groups, "keep", lambda self, snmp, head, restricted_by_line=(): [])

    def plan(source: str, text: str, target: str) -> MigrationJob:
        return run_plan_with_checked_names(
            get_codec(source), get_codec(target), text, port_rename_map={},
        )

    text = _text(GRAMMARS[codec], FORMS["one subtree"])
    assert {"fortigate_cli", "mikrotik_routeros", "aruba_aoscx"} <= set(_written(codec, text, plan))


# ---------------------------------------------------------------------------
# Still open
# ---------------------------------------------------------------------------

#: Sources that state a group's view in a grammar of their own and keep
#: a user it restricts.  Compared for equality: the change that mends
#: one takes it out.
STILL_OPEN = {"juniper_junos", "vyos"}

_OWN_GRAMMAR = {
    "juniper_junos": "\n".join([
        "set system host-name r1",
        "set snmp view ONLYSYS oid 1.3.6.1.2.1.1 include",
        f'set snmp v3 usm local-engine user {USER} authentication-sha authentication-password "fakeAuthWord1"',
        f"set snmp v3 vacm security-to-group security-model usm security-name {USER} group G",
        "set snmp v3 vacm access group G default-context-prefix security-model usm "
        "security-level authentication read-view ONLYSYS",
    ]) + "\n",
    "vyos": "\n".join([
        "set system host-name r1",
        "set service snmp v3 view ONLYSYS oid 1.3.6.1.2.1.1",
        "set service snmp v3 group G view ONLYSYS",
        "set service snmp v3 group G mode ro",
        f"set service snmp v3 user {USER} group G",
        f"set service snmp v3 user {USER} auth type sha",
        f"set service snmp v3 user {USER} auth plaintext-password fakeAuthWord1",
    ]) + "\n",
}


def test_still_open() -> None:
    kept = set()
    for codec, text in _OWN_GRAMMAR.items():
        tree = get_codec(codec).parse(text)
        if tree.snmp and USER in [user.name for user in tree.snmp.v3_users]:
            kept.add(codec)
    assert kept == STILL_OPEN


# ---------------------------------------------------------------------------
# The committed inputs
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

#: How many users each committed input of the three grammars leaves out,
#: where it leaves any.  Both OS10 inputs have one user, in a group that
#: reads the internet subtree.
LEFT_OUT = {
    "real/dell_os10/azlocal_tor1.txt": 1,
    "real/dell_os10/azlocal_tor2.txt": 1,
}


def test_the_committed_inputs() -> None:
    found: dict[str, int] = {}
    read = 0
    for directory in sorted((FIXTURES / "real").iterdir()):
        codec = DIR_TO_CODEC_NAME.get(directory.name)
        if codec not in GRAMMARS or not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if path.suffix.lower() not in {".txt", ".cfg", ".conf"}:
                continue
            read += 1
            _users_kept, rows = _users(codec, path.read_text(encoding="utf-8"))
            for row in rows:
                count = int(re.match(r"snmp-server user: (\d+) ", row).group(1))
                found[path.relative_to(FIXTURES).as_posix()] = count
    assert read > 20
    assert found == LEFT_OUT
