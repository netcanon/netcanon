"""An SNMPv3 user whose group restricts it is left out, and said.

The tree holds an SNMPv3 user's group by its NAME and nothing of the
group: not its level, nor the views its users may read, write or be
sent, nor an ACL or a context it is bound to.  On IOS-XE, EOS and OS10
a group states those (``snmp-server group <g> v3 <level> read <view>
...``, ``snmp-server view <view> <subtree> included | excluded``), on
Junos and VyOS a grammar of its own does (``snmp v3 vacm access group
<g> ... read-view <view>``, ``snmp view <view> oid <oid> include``;
``service snmp v3 group <g> view <view>``, ``service snmp v3 view
<view> oid <oid>``), and each target was handed the user alone.  Up to
0.8.2 an IOS-XE user whose group read one subtree was written onto
FortiOS, RouterOS and AOS-CX able to read every object, and onto most
of the others in a group the output does not declare, in jobs that
said ``completed``.  A user whose own line names an ACL was the same
from OS10, which dropped the ACL; from IOS-XE such a line matched
nothing, and the user was lost with nothing said.

As a community restricted to a view is (``Communities``), such a user
is left out at the parse and counted in a row
(:class:`netcanon.migration.codecs._helpers.V3Groups`), and so is every
trap host sent notifications as the user: left behind, it is a host
the target is told to send as a user it does not have.  What is
checked here:

* each form, typed by hand in each of the three grammars, and in the
  grammars of Junos and VyOS in both of the forms each prints, with what
  it states written beside it: whether the user is restricted;
* the row, which counts users and names none;
* every public codec as a target: the output read as TEXT, where the
  user's name is on no line, a trap host's included;
* the same check handed the parsers with the rule taken out, which
  fails;
* the committed inputs: how many users each leaves out, compared for
  equality.

A user in a group that names no view reads its platform's default
view, which the tree has no form for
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

#: The row each source counts the users it leaves out in.
HEADS = {
    **dict.fromkeys(GRAMMARS, "snmp-server user"),
    "juniper_junos": "snmp v3 usm local-engine user",
    "vyos": "service snmp v3 user",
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
#: The root by the four numbers under it, as OS10 is written it.
_ARCS = tuple(("ALL", f"1.{number}", "included") for number in range(4))

FORMS = {
    # The group reads one subtree (the system group).
    "one subtree": Form(_ONLYSYS, "read ONLYSYS", True),
    # A view of the root, included: every object.
    "every object": Form(_ALL, "read ALL write ALL notify ALL", False),
    "every object, by number": Form((("ALL", "1", "included"),), "read ALL", False),
    "every object, by the four numbers under the root": Form(_ARCS, "read ALL", False),
    "three of the four numbers": Form(_ARCS[:3], "read ALL", True),
    "the four numbers, one of them excluded": Form(
        (*_ARCS, ("ALL", "1.3", "excluded")), "read ALL", True,
    ),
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
    rows = [row for row in tree.dropped_tier3_sections if row.startswith(f"{HEADS[codec]}:")]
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


# ---------------------------------------------------------------------------
# Junos and VyOS: grammars of their own
# ---------------------------------------------------------------------------

#: The user on Junos, in the group ``G`` (Juniper, "Creating SNMPv3
#: Users", "Assigning Security Model and Security Name to a Group").
_JUNOS_USER = [
    "set system host-name r1",
    f'set snmp v3 usm local-engine user {USER} authentication-sha '
    'authentication-password "fakeAuthWord1"',
    f'set snmp v3 usm local-engine user {USER} privacy-aes128 '
    'privacy-password "fakePrivWord1"',
    f"set snmp v3 vacm security-to-group security-model usm security-name {USER} group G",
]

#: An access entry of ``G`` for USM users at the privacy level, up to
#: its view (Juniper, "Access Privileges for an SNMP Group").
_ACCESS = (
    "set snmp v3 vacm access group G default-context-prefix "
    "security-model usm security-level privacy"
)

#: The user on VyOS, in the group ``G`` (VyOS documentation, "SNMP").
_VYOS_USER = [
    "set system host-name r1",
    f"set service snmp v3 user {USER} auth plaintext-password fakeAuthWord1",
    f"set service snmp v3 user {USER} auth type sha",
    f"set service snmp v3 user {USER} privacy plaintext-password fakePrivWord1",
    f"set service snmp v3 user {USER} privacy type aes",
    f"set service snmp v3 user {USER} group G",
]


def _junos(*lines: str, user: tuple[str, ...] = tuple(_JUNOS_USER)) -> str:
    return "\n".join([*user, *lines]) + "\n"


def _vyos(*lines: str) -> str:
    return "\n".join([*_VYOS_USER, *lines]) + "\n"


_JUNOS_ONLYSYS = "set snmp view ONLYSYS oid 1.3.6.1.2.1.1 include"
_JUNOS_ALL = "set snmp view ALL oid .1 include"

#: The user in a group of one subtree, as Junos prints it (``show
#: configuration``).
_JUNOS_BRACE = """system {
    host-name r1;
}
snmp {
    view ONLYSYS {
        oid 1.3.6.1.2.1.1 include;
    }
    v3 {
        usm {
            local-engine {
                user mon1 {
                    authentication-sha {
                        authentication-password "fakeAuthWord1";
                    }
                }
            }
        }
        vacm {
            security-to-group {
                security-model usm {
                    security-name mon1 {
                        group G;
                    }
                }
            }
            access {
                group G {
                    default-context-prefix {
                        security-model usm {
                            security-level authentication {
                                read-view ONLYSYS;
                            }
                        }
                    }
                }
            }
        }
    }
}
"""

#: The user in a group of one subtree, as VyOS prints it
#: (``config.boot``).
_VYOS_BRACE = """system {
    host-name r1
}
service {
    snmp {
        v3 {
            group G {
                mode ro
                seclevel auth
                view ONLYSYS
            }
            user mon1 {
                auth {
                    plaintext-password fakeAuthWord1
                    type sha
                }
                group G
            }
            view ONLYSYS {
                oid 1.3.6.1.2.1.1 {
                }
            }
        }
    }
}
"""

#: Each form in the grammar of Junos or VyOS, typed by hand: the source,
#: its text, and whether it restricts the user.  A Junos view names its
#: subtrees, each ``include`` or ``exclude``, and a group's access entry
#: names a view to read, to write and to be sent.  A VyOS view is its
#: ``oid`` nodes, each with the subtrees ``exclude`` takes out of it,
#: and a group reads one view, in a ``mode`` and at a ``seclevel``,
#: neither of which restricts what it reads.
OWN_FORMS: dict[str, tuple[str, str, bool]] = {
    "junos: one subtree": ("juniper_junos", _junos(
        _JUNOS_ONLYSYS, f"{_ACCESS} read-view ONLYSYS",
    ), True),
    "junos: every object": ("juniper_junos", _junos(
        _JUNOS_ALL,
        f"{_ACCESS} read-view ALL",
        f"{_ACCESS} write-view ALL",
        f"{_ACCESS} notify-view ALL",
    ), False),
    "junos: every object, written 1": ("juniper_junos", _junos(
        "set snmp view ALL oid 1 include", f"{_ACCESS} read-view ALL",
    ), False),
    "junos: every object but one subtree": ("juniper_junos", _junos(
        _JUNOS_ALL,
        "set snmp view ALL oid 1.3.6.1.6.3.15 exclude",
        f"{_ACCESS} read-view ALL",
    ), True),
    "junos: a view nobody defines": ("juniper_junos", _junos(
        f"{_ACCESS} read-view NOSUCH",
    ), True),
    "junos: a write view of one subtree": ("juniper_junos", _junos(
        _JUNOS_ALL, _JUNOS_ONLYSYS,
        f"{_ACCESS} read-view ALL", f"{_ACCESS} write-view ONLYSYS",
    ), True),
    "junos: a notify view of one subtree": ("juniper_junos", _junos(
        _JUNOS_ALL, _JUNOS_ONLYSYS,
        f"{_ACCESS} read-view ALL", f"{_ACCESS} notify-view ONLYSYS",
    ), True),
    # Juniper's pages state no default for an OID with neither word: it
    # is not read, and the view is not taken for every object.
    "junos: an OID with neither include nor exclude": ("juniper_junos", _junos(
        "set snmp view ALL oid .1", f"{_ACCESS} read-view ALL",
    ), True),
    # A routing instance's context, which the tree has no form for.
    "junos: a context": ("juniper_junos", _junos(
        _JUNOS_ALL,
        "set snmp v3 vacm access group G context-prefix ri1 "
        "security-model usm security-level privacy read-view ALL",
    ), True),
    # ``any`` takes USM.
    "junos: a model of any": ("juniper_junos", _junos(
        _JUNOS_ONLYSYS,
        "set snmp v3 vacm access group G default-context-prefix "
        "security-model any security-level privacy read-view ONLYSYS",
    ), True),
    # An entry of v2c is a community's: it names no view of a USM user.
    "junos: an entry of v2c alone": ("juniper_junos", _junos(
        _JUNOS_ONLYSYS,
        "set snmp v3 vacm access group G default-context-prefix "
        "security-model v2c security-level none read-view ONLYSYS",
    ), False),
    "junos: no access entry": ("juniper_junos", _junos(), False),
    "junos: in no group": ("juniper_junos", _junos(
        _JUNOS_ONLYSYS, f"{_ACCESS} read-view ONLYSYS", user=tuple(_JUNOS_USER[:3]),
    ), False),
    "junos: braces, one subtree": ("juniper_junos", _JUNOS_BRACE, True),
    "junos: braces, every object": (
        "juniper_junos",
        _JUNOS_BRACE.replace("1.3.6.1.2.1.1", ".1"),
        False,
    ),
    "vyos: one subtree": ("vyos", _vyos(
        "set service snmp v3 group G mode ro",
        "set service snmp v3 group G view ONLYSYS",
        "set service snmp v3 view ONLYSYS oid 1.3.6.1.2.1.1",
    ), True),
    "vyos: every object": ("vyos", _vyos(
        "set service snmp v3 group G mode rw",
        "set service snmp v3 group G seclevel priv",
        "set service snmp v3 group G view ALL",
        "set service snmp v3 view ALL oid 1",
    ), False),
    "vyos: every object but one subtree": ("vyos", _vyos(
        "set service snmp v3 group G view ALL",
        "set service snmp v3 view ALL oid 1 exclude 1.3.6.1.6.3.15",
    ), True),
    "vyos: a view nobody defines": ("vyos", _vyos(
        "set service snmp v3 group G view NOSUCH",
    ), True),
    # A mask, which this reader does not read.
    "vyos: a mask": ("vyos", _vyos(
        "set service snmp v3 group G view ALL",
        "set service snmp v3 view ALL oid 1 mask ff",
    ), True),
    "vyos: no group statement": ("vyos", _vyos(), False),
    "vyos: braces, one subtree": ("vyos", _VYOS_BRACE, True),
    "vyos: braces, every object": (
        "vyos",
        _VYOS_BRACE.replace("1.3.6.1.2.1.1", "1"),
        False,
    ),
}


@pytest.mark.parametrize("name", sorted(OWN_FORMS))
def test_each_form_in_a_grammar_of_its_own(name: str) -> None:
    codec, text, restricted = OWN_FORMS[name]
    users, rows = _users(codec, text)
    if restricted:
        assert users == []
        assert len(rows) == 1
        assert rows[0].startswith(f"{HEADS[codec]}: 1 SNMPv3 user(s) restricted")
        assert "and 0 trap host(s)" in rows[0]
        assert USER not in rows[0]
    else:
        assert (users, rows) == ([USER], [])


#: A trap host sent as the user: on Junos the four statements Junos
#: sends one through, with a notify view of every notification at the
#: host's level; on VyOS a ``v3 trap-target`` of type ``trap`` with the
#: user's keys (as ``test_a_v3_trap_host_names_its_user.py`` types them).
_JUNOS_HOST = (
    "set snmp v3 target-address nms1 address 192.0.2.10",
    "set snmp v3 target-address nms1 tag-list t1",
    "set snmp v3 target-address nms1 target-parameters p1",
    "set snmp v3 target-parameters p1 parameters message-processing-model v3",
    "set snmp v3 target-parameters p1 parameters security-model usm",
    "set snmp v3 target-parameters p1 parameters security-level privacy",
    f"set snmp v3 target-parameters p1 parameters security-name {USER}",
    "set snmp v3 notify n1 type trap",
    "set snmp v3 notify n1 tag t1",
    _JUNOS_ALL,
    f"{_ACCESS} notify-view ALL",
)
_VYOS_HOST = (
    "set service snmp v3 trap-target 192.0.2.10 auth plaintext-password fakeAuthWord1",
    "set service snmp v3 trap-target 192.0.2.10 auth type sha",
    "set service snmp v3 trap-target 192.0.2.10 privacy plaintext-password fakePrivWord1",
    "set service snmp v3 trap-target 192.0.2.10 privacy type aes",
    "set service snmp v3 trap-target 192.0.2.10 type trap",
    f"set service snmp v3 trap-target 192.0.2.10 user {USER}",
)

#: For each source of its own grammar, a user in a group of one subtree
#: and of every object, each with no host and with a host:
#: ``[restricted][trap_host]``.
OWN_TEXTS = {
    "juniper_junos": {
        True: {
            False: OWN_FORMS["junos: one subtree"][1],
            True: _junos(_JUNOS_ONLYSYS, f"{_ACCESS} read-view ONLYSYS", *_JUNOS_HOST),
        },
        False: {
            False: OWN_FORMS["junos: every object"][1],
            True: _junos(f"{_ACCESS} read-view ALL", *_JUNOS_HOST),
        },
    },
    "vyos": {
        True: {
            False: OWN_FORMS["vyos: one subtree"][1],
            True: OWN_FORMS["vyos: one subtree"][1] + "\n".join(_VYOS_HOST) + "\n",
        },
        False: {
            False: OWN_FORMS["vyos: every object"][1],
            True: OWN_FORMS["vyos: every object"][1] + "\n".join(_VYOS_HOST) + "\n",
        },
    },
}

#: Every source this module sends a user from.
SOURCES = sorted([*GRAMMARS, *OWN_TEXTS])


def _a_text(codec: str, *, restricted: bool, trap_host: bool = False) -> str:
    """A user from *codec* in a group of one subtree (*restricted*) or of
    every object, with a trap host sent as it or with none."""
    if codec in GRAMMARS:
        form = FORMS["one subtree" if restricted else "every object"]
        return _text(GRAMMARS[codec], form, trap_host=trap_host)
    return OWN_TEXTS[codec][restricted][trap_host]


@pytest.mark.parametrize("codec", sorted(OWN_TEXTS))
def test_a_trap_host_goes_with_the_user_in_a_grammar_of_its_own(codec: str) -> None:
    text = _a_text(codec, restricted=True, trap_host=True)
    users, rows = _users(codec, text)
    assert (users, _hosts(codec, text)) == ([], [])
    assert "and 1 trap host(s)" in rows[0]
    text = _a_text(codec, restricted=False, trap_host=True)
    assert (_users(codec, text), _hosts(codec, text)) == (([USER], []), [USER])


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


@pytest.mark.parametrize("codec", SOURCES)
def test_no_target_is_given_the_user(codec: str) -> None:
    assert _written(codec, _a_text(codec, restricted=True)) == {}


@pytest.mark.parametrize("codec", SOURCES)
def test_a_user_kept_is_written(codec: str) -> None:
    """A check that read no output naming the user would pass the one
    above: a user in a group of every object is written, on FortiOS
    and RouterOS among others."""
    written = _written(codec, _a_text(codec, restricted=False))
    assert {"fortigate_cli", "mikrotik_routeros", "aruba_aoscx"} <= set(written)


@pytest.mark.parametrize("codec", SOURCES)
def test_no_target_is_given_the_host(codec: str) -> None:
    """Not even on a line that asks for a check."""
    text = _a_text(codec, restricted=True, trap_host=True)
    named = [
        target for target in PUBLIC
        if _lines_naming(_plan(codec, text, target).rendered or "", USER)
    ]
    assert named == []


@pytest.mark.parametrize("codec", SOURCES)
def test_the_check_fails_with_the_rule_taken_out(
    codec: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With every user kept, as up to 0.8.2, the user is written with
    no restriction on FortiOS, RouterOS and AOS-CX."""
    monkeypatch.setattr(V3Groups, "keep", lambda self, snmp, head, restricted_by_line=(): [])

    def plan(source: str, text: str, target: str) -> MigrationJob:
        return run_plan_with_checked_names(
            get_codec(source), get_codec(target), text, port_rename_map={},
        )

    text = _a_text(codec, restricted=True)
    assert {"fortigate_cli", "mikrotik_routeros", "aruba_aoscx"} <= set(_written(codec, text, plan))


# ---------------------------------------------------------------------------
# The committed inputs
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

#: How many users each committed input of the five sources leaves out,
#: where it leaves any.  Both OS10 inputs have one user, in a group that
#: reads the internet subtree.  No Junos or VyOS input leaves one out:
#: the Junos users are in a group that reads the root view, and the
#: VyOS users in a group the config does not state.
LEFT_OUT = {
    "real/dell_os10/azlocal_tor1.txt": 1,
    "real/dell_os10/azlocal_tor2.txt": 1,
}


def test_the_committed_inputs() -> None:
    found: dict[str, int] = {}
    read = 0
    sources_read = set()
    for directory in sorted((FIXTURES / "real").iterdir()):
        codec = DIR_TO_CODEC_NAME.get(directory.name)
        if codec not in SOURCES or not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if path.suffix.lower() not in {".txt", ".cfg", ".conf", ".set"}:
                continue
            read += 1
            sources_read.add(codec)
            _users_kept, rows = _users(codec, path.read_text(encoding="utf-8"))
            for row in rows:
                count = int(re.match(r"[^:]+: (\d+) ", row).group(1))
                found[path.relative_to(FIXTURES).as_posix()] = count
    assert read > 20
    assert sources_read == set(SOURCES)
    assert found == LEFT_OUT
