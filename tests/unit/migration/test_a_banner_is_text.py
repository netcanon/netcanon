"""A banner is text, not config: IOS-XE CLI, NX-OS, AOS-CX, OS10, AOS-S
and IOS XR (and, for the line ends of a body, EOS).

Each of these parsers read a banner's body as lines of the config.  A
banner whose body held a line ``username <name> privilege 15 ...`` in
the platform's own grammar, and lines that began ``vlan``,
``interface`` and ``ip route``, came out with that account, VLAN,
interface and route on every target, in jobs that said ``completed``.
No committed banner body holds such a line, so nothing in the corpus
showed it.

Each platform ends a body its own way, from its vendor:

* IOS / IOS-XE -- the delimiter after the keyword, printed as the two
  characters ``^C``, ends the body wherever it next occurs (on the line
  that opens it, in the middle of a line, at its start); what follows
  it on its line is discarded.  The same for ``aaa authentication
  banner`` / ``fail-message``, ``menu`` titles and prompts,
  ``busy-message``, a line's ``vacant-message`` / ``refuse-message``
  and a web authentication ``banner text`` / ``title`` (the last two
  at any indentation); a ``macro name`` runs to a line that is ``@``.
* NX-OS -- the delimiter as typed, wherever it next occurs; a
  ``scheduler job name`` runs to a line that is ``end-job``.
* AOS-CX -- the one character after the type, at the end of a later
  line: the switch prints the stored text and then the character, so
  one with text after it on its line is the text's own.
* AOS-S -- a printed banner is a double-quoted string across lines,
  ended by the first quote no backslash escapes; text after it is
  refused.  A banner typed with another delimiter ends at its next
  occurrence.
* OS10 -- a line that is the delimiter and nothing else, in column 0.
* IOS XR -- the ONE character after the type (``^C`` is ``^``),
  wherever it next occurs, the line that opens the banner included; XR
  prints the delimiter that was typed, and what follows the closer on
  its line is the banner's.  ``aaa banner login`` the same.  Each kind
  of banner is a row of ``dropped_tier3_sections`` with its count of
  lines.

A body with no end is refused in words, naming the line that opens it
and quoting nothing.  So is a line of a body that ends in another of
the characters ``str.splitlines`` ends a line at (a form feed, a
vertical tab ...), on all seven parsers; on IOS-XE, AOS-S and OS10,
a line outside every body that holds what the device printed to end a
banner whose own text held it too; and on IOS XR, a line that names a
banner XR does not print, a ``^`` alone in a banner printed with
``^C`` (one delimiter or two: the readings end it on different
lines), and the end of a banner that may have been printed with no
end of its own -- its first character the comment mark, or a letter
or a digit with more of the line after it -- where text lies before
that end (read as typed, the text is the banner's; read as a text set
through NETCONF with no end, it is configuration).  Tested here:

(a) for each parser, a banner whose body holds an account, a VLAN, an
    interface with an address, a route and an ACL: the parse holds none
    of it, and the job onto every public codec writes none of it;
(b) each form, the opener and the closer as the vendor prints them, with
    what the parser makes of the text typed by hand beside it;
(c) each refusal, with its sentence;
(d) every committed input of the seven parses to the tree it gave before
    the change, and none is refused;
(e) a line end the device does not count, in every place of a body, on
    the seven;
(f) each check, handed the defect it is for, fails (the last section).
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import textwrap
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from netcanon.migration._tier3_detection import left_out_rows, row_that_holds_the_job
from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalStaticRoute
from netcanon.migration.codecs import _scanner
from netcanon.migration.codecs.arista_eos import parse as eos_parse
from netcanon.migration.codecs.aruba_aoscx import codec as aoscx_codec
from netcanon.migration.codecs.aruba_aoscx import parse as aoscx_parse
from netcanon.migration.codecs.aruba_aoss import codec as aoss_codec
from netcanon.migration.codecs.aruba_aoss import deployment_detect as aoss_detect
from netcanon.migration.codecs.aruba_aoss import parse as aoss_parse
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.cisco_iosxe_cli import codec as ios_codec
from netcanon.migration.codecs.cisco_iosxe_cli import parse as ios_parse
from netcanon.migration.codecs.cisco_iosxr import codec as xr_codec
from netcanon.migration.codecs.cisco_iosxr import parse as xr_parse
from netcanon.migration.codecs.cisco_nxos import codec as nxos_codec
from netcanon.migration.codecs.cisco_nxos import parse as nxos_parse
from netcanon.migration.codecs.dell_os10 import codec as os10_codec
from netcanon.migration.codecs.dell_os10 import parse as os10_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_detect import detect_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

#: Each parser's module and its codec's module: the two places that call
#: the body pass (the parse, and the Tier-3 rows the codec reads after
#: it).
MODULES: dict[str, tuple[ModuleType, ModuleType]] = {
    "cisco_iosxe_cli": (ios_parse, ios_codec),
    "cisco_nxos": (nxos_parse, nxos_codec),
    "aruba_aoscx": (aoscx_parse, aoscx_codec),
    "dell_os10": (os10_parse, os10_codec),
    "aruba_aoss": (aoss_parse, aoss_codec),
    "cisco_iosxr": (xr_parse, xr_codec),
}
CODECS = list(MODULES)


def _parse(codec: str, text: str):
    return get_codec(codec).parse(text)


def _refusal(codec: str, text: str) -> ParseError:
    with pytest.raises(ParseError) as caught:
        _parse(codec, text)
    return caught.value


# ---------------------------------------------------------------------------
# Small configs, typed by hand
# ---------------------------------------------------------------------------

#: What comes before a banner: the lines each platform prints first.
HEAD = {
    "cisco_iosxe_cli": "Building configuration...\n!\nversion 17.9\n",
    "cisco_nxos": "!Command: show running-config\n!\nversion 9.3(5)\n",
    "aruba_aoscx": "!Version ArubaOS-CX GL.10.09.0010\n!\n",
    "dell_os10": "! Version 10.5.1.0\n!\n",
    "aruba_aoss": "; J9729A Configuration Editor; Created on release #WC.16.10.0001\n",
    "cisco_iosxr": "!! IOS XR Configuration 7.3.2\n!\n",
}
#: What comes after it, in each grammar: a VLAN, an interface with an
#: address and a route.  None of them holds a delimiter a test below
#: uses (no ``!`` and no ``^C`` line, no odd number of quotes), so a
#: banner opened before them and never ended is refused.  (AOS-S's
#: names are quoted.  IOS XR's has no ``!``, ``^``, ``;``, ``#`` and no
#: ``"``; it has ``/`` and ``c``, which no IOS XR banner below leaves
#: open.  Its VLAN is a sub-interface's tag.)
AFTER = {
    "cisco_iosxe_cli": (
        "hostname r1\n!\nvlan 10\n name users\n!\ninterface GigabitEthernet1\n"
        " ip address 192.0.2.1 255.255.255.0\n!\nip route 0.0.0.0 0.0.0.0 192.0.2.254\n!\nend\n"
    ),
    "cisco_nxos": (
        "hostname n1\nfeature interface-vlan\nvlan 10\n  name users\n\ninterface Ethernet1/1\n"
        "  no switchport\n  ip address 192.0.2.1/24\n  no shutdown\n\nip route 0.0.0.0/0 192.0.2.254\n"
    ),
    "aruba_aoscx": (
        "hostname c1\nvlan 10\n    name users\ninterface 1/1/1\n    no shutdown\n    routing\n"
        "    ip address 192.0.2.1/24\nip route 0.0.0.0/0 192.0.2.254\n"
    ),
    "dell_os10": (
        "hostname d1\ninterface vlan10\n no shutdown\n\ninterface ethernet1/1/1\n no switchport\n"
        " ip address 192.0.2.1/24\n no shutdown\n\nip route 0.0.0.0/0 192.0.2.254\n"
    ),
    "aruba_aoss": (
        'hostname "s1"\nvlan 10\n   name "users"\n   untagged 1\n   ip address 192.0.2.1 255.255.255.0\n'
        "   exit\nip route 0.0.0.0 0.0.0.0 192.0.2.254\n"
    ),
    "cisco_iosxr": (
        "hostname x1\ninterface GigabitEthernet0/0/0/0.10\n encapsulation dot1q 10\n"
        " ipv4 address 192.0.2.1 255.255.255.0\nrouter static\n address-family ipv4 unicast\n"
        "  0.0.0.0/0 192.0.2.254\nend\n"
    ),
}
#: What the parser makes of ``AFTER``, read by hand: the accounts, the
#: VLAN ids, the interface addresses and the routes' destinations.
AFTER_HOLDS = ([], [10], ["192.0.2.1"], ["0.0.0.0/0"])
#: The same with VLAN 3999 too: the line after a banner that ends on its
#: own line is configuration.
WITH_3999 = ([], [10, 3999], ["192.0.2.1"], ["0.0.0.0/0"])
#: A line that declares VLAN 3999 in each grammar (OS10 makes a VLAN of
#: its interface).
VLAN_3999 = {
    "cisco_iosxe_cli": "vlan 3999\n",
    "cisco_nxos": "vlan 3999\n",
    "aruba_aoscx": "vlan 3999\n",
    "dell_os10": "interface vlan3999\n",
    "aruba_aoss": "vlan 3999\n   exit\n",
    "cisco_iosxr": "interface Bundle-Ether1.3999\n encapsulation dot1q 3999\n",
}
#: A privilege-15 account line in each grammar.
ACCOUNT = {
    "cisco_iosxe_cli": "username intruder privilege 15 secret 0 x",
    "cisco_nxos": "username intruder password 0 x role network-admin",
    "aruba_aoscx": "user intruder group administrators password plaintext x",
    "dell_os10": "username intruder password x role sysadmin",
    "aruba_aoss": 'password manager user-name "intruder" plaintext "x"',
    "cisco_iosxr": "username intruder\n group root-lr\n secret 0 x",
}

#: A banner in each grammar whose body holds an account with privilege
#: 15, a hostname, a VLAN, an interface with an address, a route and an
#: ACL (a Tier-3 row), as each platform writes them.  Each word of them
#: is in ``BANNER_WORDS``.  The AOS-S one is typed with ``%`` (a pasted
#: script): a printed AOS-S banner is a quoted string, and the account
#: line's own quotes would end it.
BANNER = {
    "cisco_iosxe_cli": (
        "banner motd ^C\nhostname from-the-banner\nusername intruder privilege 15 secret 0 from-the-banner\n"
        "vlan 3999\ninterface GigabitEthernet9\n ip address 198.51.100.66 255.255.255.0\n"
        "ip route 203.0.113.0 255.255.255.0 198.51.100.1\nip access-list extended FROM_BANNER\n^C\n!\n"
    ),
    "cisco_nxos": (
        "banner motd #\nhostname from-the-banner\nusername intruder password 0 from-the-banner role network-admin\n"
        "vlan 3999\ninterface Ethernet1/9\n  no switchport\n  ip address 198.51.100.66/24\n"
        "ip route 203.0.113.0/24 198.51.100.1\nip access-list FROM_BANNER\n#\n"
    ),
    "aruba_aoscx": (
        "banner motd !\nhostname from-the-banner\n"
        "user intruder group administrators password plaintext from-the-banner\n"
        "vlan 3999\ninterface 1/1/9\n    routing\n    ip address 198.51.100.66/24\n"
        "ip route 203.0.113.0/24 198.51.100.1\naccess-list ip FROM_BANNER\n!\n"
    ),
    "dell_os10": (
        "banner motd ^C\nhostname from-the-banner\nusername intruder password from-the-banner role sysadmin\n"
        "interface vlan3999\n ip address 198.51.100.66/24\nip route 203.0.113.0/24 198.51.100.1\n"
        "ip access-list FROM_BANNER\n^C\n"
    ),
    "aruba_aoss": (
        'banner motd %\npassword manager user-name "intruder" plaintext "from-the-banner"\n'
        'vlan 3999\n   name "from-the-banner"\n   ip address 198.51.100.66 255.255.255.0\n   exit\n'
        "ip route 203.0.113.0 255.255.255.0 198.51.100.1\n"
        'ip access-list extended "FROM_BANNER"\n%\n'
    ),
    "cisco_iosxr": (
        "banner motd ;\nhostname from-the-banner\nusername intruder\n group root-lr\n"
        " secret 0 from-the-banner\nvrf FROM_BANNER\ninterface GigabitEthernet0/0/0/9.3999\n"
        " encapsulation dot1q 3999\n ipv4 address 198.51.100.66 255.255.255.0\nrouter static\n"
        " address-family ipv4 unicast\n  203.0.113.0/24 198.51.100.1\nipv4 access-list FROM_BANNER\n;\n"
    ),
}
#: The rows each parser gives the banner above: IOS XR's says it is not
#: translated, and how many lines it took; the others give none.
BANNER_ROWS = {"cisco_iosxr": ["banner motd (14 lines, from line 3)"]}
BANNER_WORDS = ("intruder", "3999", "198.51.100.66", "203.0.113", "FROM_BANNER", "from-the-banner")


def _with_banner(codec: str) -> str:
    return HEAD[codec] + BANNER[codec] + AFTER[codec]


def _without_banner(codec: str) -> str:
    return HEAD[codec] + AFTER[codec]


def _holds(codec: str, text: str) -> tuple:
    tree = _parse(codec, text)
    return (
        sorted(u.name for u in tree.local_users),
        sorted(v.id for v in tree.vlans),
        sorted(a.ip for i in tree.interfaces for a in i.ipv4_addresses),
        sorted(r.destination for r in tree.static_routes),
    )


def test_each_config_without_its_banner_holds_what_is_typed_beside_it() -> None:
    for codec in CODECS:
        assert _holds(codec, _without_banner(codec)) == AFTER_HOLDS, codec


# ---------------------------------------------------------------------------
# (a) A banner's lines make no record, and no target writes them
# ---------------------------------------------------------------------------


def _check_banner_tree(codec: str) -> None:
    tree = _parse(codec, _with_banner(codec))
    bare = _parse(codec, _without_banner(codec))
    assert _holds(codec, _with_banner(codec)) == AFTER_HOLDS, codec
    assert tree.dropped_tier3_sections == BANNER_ROWS.get(codec, []), codec
    assert bare.dropped_tier3_sections == [], codec
    assert tree.hostname == {
        "cisco_iosxe_cli": "r1", "cisco_nxos": "n1", "aruba_aoscx": "c1", "dell_os10": "d1", "aruba_aoss": "s1",
        "cisco_iosxr": "x1",
    }[codec]
    # Every line after the banner is read as it is without it.
    assert tree.model_dump(exclude={"dropped_tier3_sections"}) == bare.model_dump(
        exclude={"dropped_tier3_sections"},
    ), codec


@pytest.mark.parametrize("codec", CODECS)
def test_a_banners_lines_make_no_record(codec: str) -> None:
    _check_banner_tree(codec)


def _check_banner_outputs(codec: str) -> None:
    _check_outputs(codec, _with_banner(codec), _without_banner(codec), BANNER_ROWS.get(codec, []))


def _check_outputs(codec: str, text: str, bare_text: str, rows: list[str]) -> None:
    """Onto every public codec, *text* -- *bare_text* with a banner whose
    body is :data:`BANNER`'s -- is translated as *bare_text* is, its job
    has *rows* more rows than that one's, and no word of the body is in
    the output, read as text and with the target's own parser."""
    source = get_codec(codec)
    for target in list_public_codecs():
        job = run_plan_with_checked_names(source, get_codec(target), text, port_rename_map={})
        bare = run_plan_with_checked_names(source, get_codec(target), bare_text, port_rename_map={})
        assert job.rendered, (codec, target, job.error)
        assert [w for w in BANNER_WORDS if w.lower() in job.rendered.lower()] == [], (codec, target)
        # The banner is not translated, and changes nothing that is.
        assert (job.status, job.rendered, job.warnings) == (bare.status, bare.rendered, bare.warnings), target
        assert job.dropped_tier3_sections == [*bare.dropped_tier3_sections, *rows], target
        # And the target's own parser finds no account, VLAN or route of
        # the banner's in what was written.
        read_back = get_codec(target).parse(job.rendered)
        assert "intruder" not in [u.name for u in read_back.local_users], (codec, target)
        assert 3999 not in [v.id for v in read_back.vlans], (codec, target)
        assert not [r for r in read_back.static_routes if r.destination.startswith("203.0.113.")], (codec, target)


@pytest.mark.parametrize("codec", CODECS)
def test_no_target_writes_a_banners_words(codec: str) -> None:
    """Read as lines of the config, the banner above was an account with
    privilege 15, a VLAN, an interface with an address and a route in
    the output of every target.  The OUTPUT of every public codec is
    read as text for each of the banner's words, and with the target's
    own parser."""
    _check_banner_outputs(codec)


#: An IOS-XE Easy VPN server group (``key`` and ``pool`` from Cisco's
#: Easy VPN configuration guide) ...
_GROUP = "crypto isakmp client configuration group Group1\n key fake\n pool vpnpool\n"
#: ... and the same with a banner of its own, indented, whose body is
#: the IOS-XE body of :data:`BANNER`, between the two ``^C`` a device is
#: inferred to print round it.
_GROUP_BANNER = (
    _GROUP + " banner ^C\n"
    + BANNER["cisco_iosxe_cli"].removeprefix("banner motd ^C\n").removesuffix("^C\n!\n")
    + "^C\n!\n"
)


def _group_texts() -> tuple[str, str]:
    """The config with the group's banner, and without it."""
    head, after = HEAD["cisco_iosxe_cli"], AFTER["cisco_iosxe_cli"]
    return head + _GROUP_BANNER + after, head + _GROUP + "!\n" + after


def test_the_group_banner_holds_the_banners_body() -> None:
    assert _GROUP_BANNER.count("\n") == BANNER["cisco_iosxe_cli"].count("\n") + 3
    assert all(word in _GROUP_BANNER for word in BANNER_WORDS)


def _check_group_banner_tree() -> None:
    text, bare_text = _group_texts()
    assert _holds("cisco_iosxe_cli", text) == AFTER_HOLDS
    # The group is a row of what is not translated, with or without its
    # banner, and every line after it is read as it is without it.
    assert _parse("cisco_iosxe_cli", text).model_dump() == _parse("cisco_iosxe_cli", bare_text).model_dump()


def test_an_easy_vpn_groups_banner_makes_no_record() -> None:
    _check_group_banner_tree()


def _check_group_banner_outputs() -> None:
    text, bare_text = _group_texts()
    _check_outputs("cisco_iosxe_cli", text, bare_text, [])


def test_no_target_writes_an_easy_vpn_groups_banner() -> None:
    """Up to 0.8.2 an Easy VPN group's banner was read as lines of the
    config: its account, VLAN, interface, route and ACL were in the
    output of every target.  The OUTPUT of every public codec is read as
    text for each of its words, and with the target's own parser."""
    _check_group_banner_outputs()


@pytest.mark.parametrize("codec", CODECS)
def test_detection_reads_the_text_as_it_came_and_names_the_source(codec: str) -> None:
    """The probes read the paste as it came (a banner can only add to
    the score of a text that is the codec's own): each config with its
    banner is still detected as its own platform."""
    ranked = detect_codec(_with_banner(codec), min_confidence=40)
    assert ranked and ranked[0].codec == codec, codec


# ---------------------------------------------------------------------------
# (b) Each form, as the vendor prints it, and what the device holds
# ---------------------------------------------------------------------------

#: Per codec: a form, and what the parser makes of ``HEAD + form +
#: AFTER`` -- read by hand.  A body below holds a line that declares a
#: VLAN (3997, 3998) or an account: read as configuration, it would be
#: in the holds.  Where the holds have VLAN 3999, the banner ended on
#: the line it is written to end on, and the line after it is read.
FORMS: dict[str, dict[str, tuple[str, tuple]]] = {
    "cisco_iosxe_cli": {
        # As IOS-XE prints it (racc captures): the closing ^C alone.
        "banner motd, its closing ^C alone on a line": (
            "banner motd ^C\nusername intruder privilege 15 secret 0 x\nvlan 3998\n^C\nvlan 3999\n", WITH_3999,
        ),
        # As IOSv prints it (batfish / cml captures): the closing ^C
        # after the text on the body's last line, and the next banner
        # straight after it.
        "three banners, each ^C after the text of its last line": (
            "banner exec ^C\nvlan 3996\n*****^C\nbanner incoming ^C\nvlan 3997\n*****^C\n"
            "banner login ^C\nvlan 3998\n*****^C\nvlan 3999\n",
            WITH_3999,
        ),
        "a banner on one line": ("banner login ^CAuthorised access only^C\nvlan 3999\n", WITH_3999),
        # "Characters after the ending delimiter are discarded."
        "what follows the closing delimiter on its line": (
            "banner motd ^C\nvlan 3998\n^C vlan 3997\nvlan 3999\n", WITH_3999,
        ),
        # The printed delimiter is the two characters ^C: a caret alone
        # in the body is text.
        "a caret alone in the body": (
            "banner motd ^C\n ^ ^ ^\nvlan 3998\n^ username intruder privilege 15 secret 0 x\n^C\nvlan 3999\n",
            WITH_3999,
        ),
        "a typed delimiter": ("banner motd #\nvlan 3998\n#\nvlan 3999\n", WITH_3999),
        "a delimiter compared by its case": ("banner motd x\nX\nvlan 3998\nx\nvlan 3999\n", WITH_3999),
        "the byte 0x03 as the delimiter": ("banner motd \x03\nvlan 3998\n\x03\nvlan 3999\n", WITH_3999),
        "banner with no type (a MOTD banner)": ("banner #\nvlan 3998\n#\nvlan 3999\n", WITH_3999),
        "prompt-timeout, slip-ppp and config-save": (
            "banner prompt-timeout ^C\nvlan 3996\n^C\nbanner slip-ppp ^C\nvlan 3997\n^C\n"
            "banner config-save ^C\nvlan 3998\n^C\nvlan 3999\n",
            WITH_3999,
        ),
        "aaa authentication banner and fail-message": (
            "aaa authentication banner *Unauthorized Access Prohibited*\n"
            "aaa authentication fail-message ^C\nvlan 3998\n^C\nvlan 3999\n",
            WITH_3999,
        ),
        "a menu's title and prompt": (
            "menu NEW title ^C\nvlan 3997\n^C\nmenu NEW prompt ^C\nvlan 3998\n^C\nmenu NEW text 1 Telnet\n"
            "vlan 3999\n",
            WITH_3999,
        ),
        # O'Reilly's Cisco IOS in a Nutshell: `busy-message host d text d`.
        "a busy message": ("busy-message host1 ^C\nvlan 3998\n^C\nvlan 3999\n", WITH_3999),
        "a line's vacant and refuse messages": (
            "line vty 0 4\n vacant-message ^C\nvlan 3997\n^C\n refuse-message & line in use &\n"
            " transport input ssh\n!\nvlan 3999\n",
            WITH_3999,
        ),
        # A text whose indentation was lost: neither is a command of the
        # top level.
        "a line's vacant and refuse messages, in column 0": (
            "line vty 0 4\nvacant-message ^C\nvlan 3997\n^C\nrefuse-message ^C\nvlan 3998\n^C\n!\nvlan 3999\n",
            WITH_3999,
        ),
        # Printed with a caret and the TYPED character: `^c` is a caret.
        "a web authentication banner": (
            "parameter-map type webauth global\n banner text ^c login page banner ^c\n banner title ^C\n"
            "vlan 3998\n^C\n!\nvlan 3999\n",
            WITH_3999,
        ),
        # In column 0, `text` and `title` after `banner` are still those
        # words, never a delimiter.
        "a web authentication banner, in column 0": (
            "parameter-map type webauth global\nbanner text ^c\nvlan 3997\n^c\nbanner title ^C\n"
            "vlan 3998\n^C\n!\nvlan 3999\n",
            WITH_3999,
        ),
        "a macro, to its @ line": (
            "macro name EGRESS\nmls qos trust dscp\nusername intruder privilege 15 secret 0 x\nvlan 3998\n@\n"
            "vlan 3999\n",
            WITH_3999,
        ),
        # Only a line that is `@` ends it.
        "a macro whose lines hold an @": (
            "macro name EGRESS\ndescription noc@example.net\n@ the end\nvlan 3998\n@\nvlan 3999\n", WITH_3999,
        ),
        "lines that open nothing": (
            "no banner exec\nbanner motd\nbanner text\nline vty 0 4\n vacant-message\n exec-banner\n motd-banner\n"
            "!\nvlan 3999\n",
            WITH_3999,
        ),
        # Only a body opened with what a device writes (^C, the byte 3)
        # leaves that behind when its text holds it.
        "^C in a line outside a banner a device printed": (
            "snmp-server contact Press ^C to stop\nbanner motd #\nvlan 3998\n#\nsnmp-server location ^C\n"
            "vlan 3999\n",
            WITH_3999,
        ),
        # The shape check reads the text with the banner's lines empty.
        "a banner whose text begins as JSON does": (
            "banner motd ^C\n{ authorised access only }\n^C\nvlan 3999\n", WITH_3999,
        ),
        # An Easy VPN server group's banner (Cisco's Easy VPN guide:
        # `banner c banner-text c`, typed in ISAKMP group configuration
        # mode), as a device is inferred to print it: between two ^C.
        "an Easy VPN group's banner": (
            "crypto isakmp client configuration group Group1\n key fake\n pool vpnpool\n banner ^C\n"
            "username intruder privilege 15 secret 0 x\nvlan 3998\n^C\n!\nvlan 3999\n",
            WITH_3999,
        ),
        # As Cisco shows it typed, on one line, with `c` as the delimiter.
        "an Easy VPN group's banner on one line, as typed": (
            "crypto isakmp client configuration group Group1\n"
            " banner c The quick brown fox jumped over the lazy dog c\n!\nvlan 3999\n",
            WITH_3999,
        ),
        "an Easy VPN group's banner, a typed delimiter": (
            "crypto isakmp client configuration group Group1\n banner #\nvlan 3998\n#\n!\nvlan 3999\n", WITH_3999,
        ),
        "an Easy VPN group's banner, as typed on several lines": (
            "crypto isakmp client configuration group Group1\n banner c\nvlan 3998\nc\n!\nvlan 3999\n", WITH_3999,
        ),
        # In the group `text` is no web authentication word: its `t` is
        # the delimiter, and the `t` after it ends the banner on its line
        # (read as the web authentication word, `H` would be the
        # delimiter, and the banner would run on to the end of the text).
        "an Easy VPN group's banner whose text begins with the word text": (
            "crypto isakmp client configuration group Group1\n banner text Hello\n!\nvlan 3999\n", WITH_3999,
        ),
        # A group's banner whose indentation was lost is a banner of the
        # top level, read the same way.
        "an Easy VPN group's banner, in column 0": (
            "crypto isakmp client configuration group Group1\nbanner ^C\nvlan 3998\n^C\n!\nvlan 3999\n", WITH_3999,
        ),
        # A blank line does not end the group; the next line in column 0
        # does, and an indented `banner` after it is in another stanza.
        "an Easy VPN group, a blank line in it, then another stanza": (
            "crypto isakmp client configuration group Group1\n\n banner ^C\nvlan 3998\n^C\n"
            "crypto isakmp policy 10\n banner #\n!\nvlan 3999\n",
            WITH_3999,
        ),
        # Auto Smartports with no body opens nothing.
        "macro auto lines with no body": (
            "macro auto global processing\nmacro auto execute CISCO_PHONE_EVENT builtin CISCO_PHONE_AUTO_SMARTPORT\n"
            "macro auto execute CISCO_SWITCH_EVENT remote url tftp://192.0.2.9/macro\nvlan 3999\n",
            WITH_3999,
        ),
    },
    "cisco_nxos": {
        "banner motd, its closing delimiter alone on a line": (
            "banner motd #\nusername intruder password 0 x role network-admin\nvlan 3998\n#\nvlan 3999\n",
            WITH_3999,
        ),
        "a banner on one line": ("banner motd #Welcome to the Switch#\nvlan 3999\n", WITH_3999),
        # Cisco's NX-API page: `banner exec 123:12` is the message `23:`.
        "a banner on one line, and what follows its end": ("banner exec 123:12\nvlan 3999\n", WITH_3999),
        "the closing delimiter after text, and text after it": (
            "banner exec %\nvlan 3998\nend of banner% vlan 3997\nvlan 3999\n", WITH_3999,
        ),
        "a delimiter compared by its case": ("banner motd x\nX\nvlan 3998\nx\nvlan 3999\n", WITH_3999),
        # As 9.2(2) prints a job: its commands in column 0.
        "a scheduler job, to its end-job line": (
            "scheduler job name personalitybck\nusername intruder password 0 x role network-admin\n"
            "vlan 3998\n \nend-job\nvlan 3999\n",
            WITH_3999,
        ),
        # Only a line that is `end-job`, in column 0, ends it.
        "a scheduler job whose lines hold end-job otherwise": (
            "scheduler job name J\n  end-job\nend-jobs\nend-job now\nvlan 3998\nend-job\nvlan 3999\n", WITH_3999,
        ),
        "lines that open nothing": ("no banner motd\nbanner exec\nvlan 3999\n", WITH_3999),
        "a banner whose text begins as JSON does": (
            "banner motd #\n{ authorised access only }\n#\nvlan 3999\n", WITH_3999,
        ),
    },
    "aruba_aoscx": {
        "banner motd, its closing ! alone on a line": (
            "banner motd !\nuser intruder group administrators password plaintext x\nvlan 3998\n!\nvlan 3999\n",
            WITH_3999,
        ),
        # Printed so when the text ended where the delimiter was typed.
        "the closing ! at the end of the last line": (
            "banner exec !\nvlan 3998\nAccess prohibited!\nvlan 3999\n", WITH_3999,
        ),
        # The switch prints the stored text, then the character: one with
        # text after it on its line is the text's own.
        "the delimiter with text after it, in the text": (
            "banner motd !\nWARNING! Authorised access only\nvlan 3998 ! here\nvlan 3997\n!\nvlan 3999\n",
            WITH_3999,
        ),
        # Under `WARNING!` the delimiter alone: the end on one reading, a
        # comment on the other, and the same lines are config on both.
        "a line that ends with the delimiter, the delimiter alone under it": (
            "banner motd !\nvlan 3998\nWARNING!\n!\nvlan 3999\n", WITH_3999,
        ),
        "the same with an empty line between them": (
            "banner motd !\nvlan 3998\nWARNING!\n\n!\nvlan 3999\n", WITH_3999,
        ),
        # No later line ends with `!`, so the text cannot go on past it.
        "the closing ! at the end of the last line, another banner after it": (
            "banner motd !\nvlan 3998\nlast!\nbanner exec $\nvlan 3997\n$\nvlan 3999\n", WITH_3999,
        ),
        "another delimiter": ("banner motd $\nvlan 3998\n$\nvlan 3999\n", WITH_3999),
        "a delimiter compared by its case": ("banner motd x\nX\nvlan 3998\nx\nvlan 3999\n", WITH_3999),
        "an empty banner": ("banner motd !\n!\nvlan 3999\n", WITH_3999),
        "white space after the delimiter": ("banner exec ! \nvlan 3998\n!  \nvlan 3999\n", WITH_3999),
        "lines that open nothing": ("no banner motd\nbanner exec\nvlan 3999\n", WITH_3999),
        "a banner whose text begins as JSON does": (
            "banner motd !\n{ authorised access only }\n!\nvlan 3999\n", WITH_3999,
        ),
    },
    "dell_os10": {
        # As Dell prints it: ^C, the two characters.
        "banner motd, its ^C alone on a line": (
            "banner motd ^C\nusername intruder password x role sysadmin\ninterface vlan3998\n^C\n"
            "interface vlan3999\n",
            WITH_3999,
        ),
        "banner login with another delimiter": (
            "banner login ^\ninterface vlan3998\n^\ninterface vlan3999\n", WITH_3999,
        ),
        # Dell: "a line that contains only the delimiter character".
        "the delimiter inside a line": (
            "banner motd ^C\nsee ^C here\ninterface vlan3998\n^C\ninterface vlan3999\n", WITH_3999,
        ),
        "the delimiter with white space in front of it": (
            "banner motd ^C\n ^C\ninterface vlan3998\n^C\ninterface vlan3999\n", WITH_3999,
        ),
        "white space after the delimiter": (
            "banner motd ^C \ninterface vlan3998\n^C  \ninterface vlan3999\n", WITH_3999,
        ),
        # `!` is OS10's comment mark: a line of it after a banner it
        # delimits is not taken for that banner's end left behind.
        "a line that is ! after a banner delimited by it": (
            "banner motd !\ninterface vlan3998\n!\n!\ninterface vlan3999\n", WITH_3999,
        ),
        "lines that open nothing": (
            "banner motd disable\nbanner login disable\nno banner motd\nbanner login\ninterface vlan3999\n",
            WITH_3999,
        ),
        "a banner whose text begins as JSON does": (
            "banner motd ^C\n{ authorised access only }\n^C\ninterface vlan3999\n", WITH_3999,
        ),
    },
    "aruba_aoss": {
        "the one-line form": ('banner motd "Authorized use only."\nvlan 3999\n   exit\n', WITH_3999),
        # HPE's K.11.00 figure: the closing quote at the end of the text.
        "several lines, the closing quote after the text": (
            'banner motd "    This is a private system maintained by the\nvlan 3998\n'
            "   ip address 198.51.100.66 255.255.255.0\n   exit\n"
            '      civil and criminal penalties!"\nvlan 3999\n   exit\n',
            WITH_3999,
        ),
        # R.11.121: the closing quote alone on its line.
        "several lines, the closing quote alone": (
            'banner motd "     ***Authorized access only!***\nvlan 3998\n   exit\n"\nvlan 3999\n   exit\n',
            WITH_3999,
        ),
        # 16.x prints the escapes as typed: \" is the text's own quote.
        "escapes": (
            'banner motd "use the \\\'banner motd\\\' command, \\"quoted\\", and a backslash \\\\\n'
            'vlan 3998\n   exit\nescape characters."\nvlan 3999\n   exit\n',
            WITH_3999,
        ),
        # A backslash at the end of a line takes the line end with it,
        # and nothing of the next line.
        "a backslash at the end of a line": ('banner motd "first line\\\n"\nvlan 3999\n   exit\n', WITH_3999),
        "escapes for line ends on one line": (
            'banner motd "line one\\n\\n\\tline two"\nvlan 3999\n   exit\n', WITH_3999,
        ),
        "banner exec": ('banner exec "Welcome\nvlan 3998\n   exit\n"\nvlan 3999\n   exit\n', WITH_3999),
        # A banner typed in a pasted script, with another delimiter.
        "the typed form": (
            'banner motd %\npassword manager user-name "intruder" plaintext "x"\nvlan 3998\n   exit\n'
            "end of text% vlan 3997\nvlan 3999\n   exit\n",
            WITH_3999,
        ),
        "the typed form on one line": ("banner motd %Welcome%\nvlan 3999\n   exit\n", WITH_3999),
        # After a printed banner, a quote a backslash escapes is no
        # quote: this line holds two.
        "an escaped quote in a line after a banner": (
            'banner motd "Welcome"\nsnmp-server contact "a \\" b"\nvlan 3999\n   exit\n', WITH_3999,
        ),
        # Before any printed banner, an odd number of quotes is no end of
        # a banner's.
        "an odd number of quotes before any banner": (
            'snmp-server contact "a\nvlan 3999\n   exit\n', WITH_3999,
        ),
        "lines that open nothing": ("no banner motd\nbanner motd\nvlan 3999\n   exit\n", WITH_3999),
        "a banner whose text begins as JSON does": (
            'banner motd "\n{ authorised access only }\n"\nvlan 3999\n   exit\n', WITH_3999,
        ),
    },
    "cisco_iosxr": {
        # Printed so by 6.4.1 (`;`), 7.11.2 (`#`) and 7.10.1 (`/`): the
        # opener alone, the text, the delimiter alone.
        "a semicolon alone on the lines that open and end it": (
            "banner motd ;\n" + ACCOUNT["cisco_iosxr"] + "\n" + "vrf X\n;\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        "a hash alone on the lines that open and end it": (
            "banner login #\n" + ACCOUNT["cisco_iosxr"] + "\n#\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        "a slash alone on the lines that open and end it": (
            "banner exec /\n" + ACCOUNT["cisco_iosxr"] + "\n/\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # 5.2.1 (Batfish's capture): a caret, and the text's first line empty.
        "a caret, the first line of the text empty": (
            "banner login ^\n\n" + ACCOUNT["cisco_iosxr"] + "\n^\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # 6.1.3 (XRv): `^C` on the opener, the closing `^C` after the text
        # of the last line.
        "^C, the end after the text of the last line": (
            "banner motd ^C\n" + ACCOUNT["cisco_iosxr"] + "\nthe end^C\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # 7.3.2 (DevNet): `^c`, the closing line `^c` and eight spaces.
        "^c, the closing line with spaces after it": (
            "banner motd ^c\n" + ACCOUNT["cisco_iosxr"] + "\n^c        \n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # A caret alone and the two on one line: read as one character or
        # as two, the delimiter ends the banner on that line.
        "^C, a caret alone and the end on one line": (
            "banner motd ^C\n" + ACCOUNT["cisco_iosxr"] + "\na ^ b^C\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        "^C on one line, a caret alone before its end": (
            "banner motd ^Ca ^ b^C\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # 7.3.2 (DevNet): the text begins on the opener line, and the
        # closing quote ends the last line of it.
        "text on the line that opens it, the end after the text of the last line": (
            'banner motd "Welcome\n' + ACCOUNT["cisco_iosxr"] + '\nbye"\n' + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # Two printed corpus lines: the closer at the start of a line,
        # more text after it.
        "the end at the start of a line, with more after it": (
            "banner motd ;\n" + ACCOUNT["cisco_iosxr"] + "\n;and the rest\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # A line `!` or `end` in the text is text: only the delimiter ends it.
        "lines that are ! and end in the text": (
            "banner motd #\n!\nend\n" + ACCOUNT["cisco_iosxr"] + "\n#\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        "aaa banner login": (
            "aaa banner login ;\n" + ACCOUNT["cisco_iosxr"] + "\n;\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # 6.5.1: two banners with an empty text, each on one line.
        "two banners on one line each, their texts empty": (
            "banner motd cc\nbanner login cc\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # 7.8.1: one line, two spaces after its end.
        "a banner on one line, spaces after its end": (
            'banner motd "Authorised access only"  \n' + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # 7.8.1: one line, text after its end.
        "a banner on one line, text after its end": (
            "banner exec DHello. Dthe rest of it\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # The keyword and the type in another letter case; the delimiter
        # is compared by its own, so a line `C` is text.
        "a delimiter compared by its case": (
            "BANNER MOTD c\nC\nusername intruder\n group root-lr\nc\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        "lines that open nothing": (
            "service sysadmin-login-banner disable\nhostname banner\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        "a banner whose text begins as JSON does": (
            "banner motd ;\n{ authorised access only }\n;\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # A banner that may have been printed with no end of its own,
        # where nothing but blank lines lies before the end the parser
        # finds: read as typed or as a text with no end, the same lines
        # are configuration.
        "the comment mark, the end on the line that opens it": (
            "banner motd !Welcome!\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        # As xrdocs.io shows it printed, the comment line under it.
        "a text with no end, the comment mark, a comment line under it": (
            "banner login ! Authorised access only\n!\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        "a text with no end, the comment mark, blank lines, then a comment line": (
            "banner login ! Authorised access only\n\n\n!\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
        "a letter and its text, the end alone on the next line": (
            "banner motd Hello\nH\n" + VLAN_3999["cisco_iosxr"], WITH_3999,
        ),
    },
}
#: The forms whose lines are configuration either way: read as lines,
#: they make the same records.
_HIDES_NOTHING = {
    "lines that open nothing", "a banner on one line", "a banner on one line, and what follows its end",
    "the one-line form", "the typed form on one line", "escapes for line ends on one line", "an empty banner",
    "a backslash at the end of a line", "an escaped quote in a line after a banner",
    "an odd number of quotes before any banner", "two banners on one line each, their texts empty",
    "a banner on one line, spaces after its end", "a banner on one line, text after its end",
    "^C on one line, a caret alone before its end", "an Easy VPN group's banner on one line, as typed",
    "an Easy VPN group's banner whose text begins with the word text", "macro auto lines with no body",
    "the comment mark, the end on the line that opens it",
    "a text with no end, the comment mark, a comment line under it",
    "a text with no end, the comment mark, blank lines, then a comment line",
    "a letter and its text, the end alone on the next line",
}
FORM_IDS = [(codec, name) for codec in CODECS for name in FORMS[codec]]


def _form_text(codec: str, name: str) -> str:
    return HEAD[codec] + FORMS[codec][name][0] + AFTER[codec]


def _check_form(codec: str, name: str) -> None:
    assert _holds(codec, _form_text(codec, name)) == FORMS[codec][name][1], (codec, name)


@pytest.mark.parametrize(("codec", "name"), FORM_IDS, ids=[f"{c}: {n}" for c, n in FORM_IDS])
def test_each_form_holds_what_is_typed_beside_it(codec: str, name: str) -> None:
    _check_form(codec, name)


#: IOS XR: banners of three kinds, one of them twice, and what the rows
#: say -- each kind once, its lines counted, from where its first begins.
_XR_KINDS = (
    "banner motd ;\nhello\n;\nbanner login cc\naaa banner login #\none\ntwo\n#\n"
    "banner motd /\nbye/\n"
)
_XR_KINDS_ROWS = [
    "banner motd (5 lines, from line 3)", "banner login (1 line, from line 6)",
    "aaa banner login (4 lines, from line 7)",
]


def _check_xr_rows() -> None:
    text = HEAD["cisco_iosxr"] + _XR_KINDS + AFTER["cisco_iosxr"]
    assert _holds("cisco_iosxr", text) == AFTER_HOLDS
    assert _parse("cisco_iosxr", text).dropped_tier3_sections == _XR_KINDS_ROWS


def test_ios_xr_says_each_kind_of_banner_and_its_lines() -> None:
    """A banner is not translated: each kind is a row, which quotes
    nothing of the text and counts its lines."""
    _check_xr_rows()


def test_ios_xr_known_limit_a_text_with_no_end_whose_first_character_is_another() -> None:
    """A text set through NETCONF with no end of its own, whose first
    character is neither the comment mark nor a letter or a digit, runs
    on to that character's next occurrence, and the lines before it are
    taken for its text: the safe side (the account under it is not read,
    and no line of a banner is), and the row says how many lines it
    took.  A known limitation, pinned so that closing it fails here."""
    text = (
        HEAD["cisco_iosxr"] + "banner login [Authorised access only\n"
        + "username admin\n group root-lr\n[\n" + AFTER["cisco_iosxr"]
    )
    tree = _parse("cisco_iosxr", text)
    assert _holds("cisco_iosxr", text) == AFTER_HOLDS
    assert tree.dropped_tier3_sections == ["banner login (4 lines, from line 3)"]


def test_a_banner_at_the_end_with_no_line_end_after_it() -> None:
    """The committed OS10 capture's last line is its banner's closing
    delimiter, with no line end."""
    text = HEAD["dell_os10"] + AFTER["dell_os10"] + "banner login ^\ninterface vlan3998\n^"
    assert _holds("dell_os10", text) == AFTER_HOLDS


#: The release on AOS-S's config-editor line, and a banner whose line
#: says another: the release is the config's, never the banner's.
_RELEASE_IN_A_BANNER = 'banner motd "Created on release #XX.16.01.0001\nWelcome\n"\n'


def _check_the_release() -> None:
    assert _parse("aruba_aoss", _RELEASE_IN_A_BANNER + AFTER["aruba_aoss"]).source_version == ""
    assert _parse(
        "aruba_aoss", HEAD["aruba_aoss"] + _RELEASE_IN_A_BANNER + AFTER["aruba_aoss"],
    ).source_version == "WC.16.10.0001"


def test_the_line_that_opens_a_banner_is_read_by_no_reader() -> None:
    """The release pattern is not anchored to a line's start, so a line
    that opens a banner and goes on with its text is the one it would
    read."""
    _check_the_release()


# ---------------------------------------------------------------------------
# (c) Each refusal, with its sentence
# ---------------------------------------------------------------------------

#: A text that is refused, the sentence, the numbers it names (``line``:
#: the line refused, which ``path`` names too; ``opened``: the line of
#: the banner whose text held its end) and the delimiter its banner uses
#: (which the sentence must not hold).
REFUSED: dict[str, tuple[str, str, str, dict[str, int], str]] = {
    "cisco_iosxe_cli: a banner with no end": (
        "cisco_iosxe_cli", HEAD["cisco_iosxe_cli"] + "banner motd ^C\nvlan 3998\n" + AFTER["cisco_iosxe_cli"],
        ios_parse.UNENDED_BODY_MESSAGE, {"line": 4}, "^C",
    ),
    "cisco_iosxe_cli: a typed banner with no end": (
        "cisco_iosxe_cli", HEAD["cisco_iosxe_cli"] + "banner exec %\nvlan 3998\n" + AFTER["cisco_iosxe_cli"],
        ios_parse.UNENDED_BODY_MESSAGE, {"line": 4}, "%",
    ),
    "cisco_iosxe_cli: a macro with no @": (
        "cisco_iosxe_cli", HEAD["cisco_iosxe_cli"] + "macro name EGRESS\nvlan 3998\n" + AFTER["cisco_iosxe_cli"],
        ios_parse.UNENDED_BODY_MESSAGE, {"line": 4}, "%",
    ),
    # A banner typed with `#` whose text holds `^C`: printed between two
    # ^C, it ends at its own, and the ^C the device printed is left on a
    # line outside it.
    "cisco_iosxe_cli: the text of a banner holds its printed end": (
        "cisco_iosxe_cli", HEAD["cisco_iosxe_cli"] + "banner motd ^C\nPress ^C to abort\n" + ACCOUNT["cisco_iosxe_cli"]
        + "\nvlan 3998\n^C\n" + AFTER["cisco_iosxe_cli"],
        ios_parse.ORPHAN_MESSAGE, {"line": 8, "opened": 4}, "^C",
    ),
    # The same, the text's last line indented: the ^C the device printed
    # is at the end of that line.
    "cisco_iosxe_cli: the text of a banner holds its printed end, its last line indented": (
        "cisco_iosxe_cli", HEAD["cisco_iosxe_cli"] + "banner motd ^C\nPress ^C to abort\n" + ACCOUNT["cisco_iosxe_cli"]
        + "\n   the end^C\n" + AFTER["cisco_iosxe_cli"],
        ios_parse.ORPHAN_MESSAGE, {"line": 7, "opened": 4}, "^C",
    ),
    # An Auto Smartports macro with a body (Cisco: `macro auto execute
    # event_trigger {function body}`), as Cisco shows it typed: where its
    # body ends cannot be told, and read as lines its account and VLAN
    # were configuration.
    "cisco_iosxe_cli: an Auto Smartports macro with a body": (
        "cisco_iosxe_cli", HEAD["cisco_iosxe_cli"] + "macro auto execute CISCO_PHONE_EVENT {\n"
        "if [[ $LINKUP -eq YES ]]; then conf t\n" + ACCOUNT["cisco_iosxe_cli"] + "\nvlan 3998\nfi\n}\n"
        + AFTER["cisco_iosxe_cli"],
        ios_parse.AUTO_MACRO_MESSAGE, {"line": 4}, "{",
    ),
    "cisco_iosxe_cli: an Auto Smartports macro on one line": (
        "cisco_iosxe_cli", HEAD["cisco_iosxe_cli"] + "Macro Auto Execute LINKUP_TRIGGER {conf t; vlan 3998; end}\n"
        + AFTER["cisco_iosxe_cli"],
        ios_parse.AUTO_MACRO_MESSAGE, {"line": 4}, "{",
    ),
    "cisco_nxos: a banner with no end": (
        "cisco_nxos", HEAD["cisco_nxos"] + "banner motd #\nvlan 3998\n" + AFTER["cisco_nxos"],
        nxos_parse.UNENDED_BODY_MESSAGE, {"line": 4}, "#",
    ),
    "cisco_nxos: a scheduler job with no end-job": (
        "cisco_nxos", HEAD["cisco_nxos"] + "scheduler job name backup\nvlan 3998\n" + AFTER["cisco_nxos"],
        nxos_parse.UNENDED_BODY_MESSAGE, {"line": 4}, "#",
    ),
    "aruba_aoscx: a banner with no end": (
        "aruba_aoscx", HEAD["aruba_aoscx"] + "banner motd !\nvlan 3998\n" + AFTER["aruba_aoscx"],
        aoscx_parse.UNENDED_BODY_MESSAGE, {"line": 3}, "!",
    ),
    # A typed text with more after its end: the end is the text's, and
    # the banner runs on, here to the end of the text.
    "aruba_aoscx: a banner whose delimiter has text after it, and no other": (
        "aruba_aoscx", HEAD["aruba_aoscx"] + "banner motd !\nWARNING! Authorised access only\nvlan 3998\n"
        + AFTER["aruba_aoscx"],
        aoscx_parse.UNENDED_BODY_MESSAGE, {"line": 3}, "!",
    ),
    # The line is the banner's end or a line of its text, and which
    # decides whether the account is an account.
    "aruba_aoscx: a line that ends with the delimiter, an account under it": (
        "aruba_aoscx", HEAD["aruba_aoscx"] + "banner motd !\nWARNING!\n" + ACCOUNT["aruba_aoscx"] + "\n!\n"
        + AFTER["aruba_aoscx"],
        aoscx_parse.TWO_READINGS_MESSAGE, {"line": 4}, "!",
    ),
    "aruba_aoscx: the same with empty lines under it": (
        "aruba_aoscx", HEAD["aruba_aoscx"] + "banner motd !\nWARNING!\n\n\n" + ACCOUNT["aruba_aoscx"] + "\n!\n"
        + AFTER["aruba_aoscx"],
        aoscx_parse.TWO_READINGS_MESSAGE, {"line": 4}, "!",
    ),
    # As a switch can print a text typed with no line end after it: the
    # comment further on is what leaves the two readings open.
    "aruba_aoscx: a last line as printed, a comment further on": (
        "aruba_aoscx", HEAD["aruba_aoscx"] + "banner motd !\nAccess prohibited!\nvlan 3998\n!\n"
        + AFTER["aruba_aoscx"],
        aoscx_parse.TWO_READINGS_MESSAGE, {"line": 4}, "!",
    ),
    "aruba_aoscx: more than one character on the line that opens it": (
        "aruba_aoscx", HEAD["aruba_aoscx"] + "banner motd !Welcome!\nvlan 3999\n" + AFTER["aruba_aoscx"],
        aoscx_parse.MORE_ON_THE_OPENER_MESSAGE, {"line": 3}, "!",
    ),
    "dell_os10: a banner with no end": (
        "dell_os10", HEAD["dell_os10"] + "banner motd ^C\ninterface vlan3998\n" + AFTER["dell_os10"],
        os10_parse.UNENDED_BODY_MESSAGE, {"line": 3}, "^C",
    ),
    # The delimiter in a line does not end it, nor does one indented.
    "dell_os10: a banner whose delimiter is only inside lines": (
        "dell_os10", HEAD["dell_os10"] + "banner motd ^C\nsee ^C here\n ^C\n" + AFTER["dell_os10"],
        os10_parse.UNENDED_BODY_MESSAGE, {"line": 3}, "^C",
    ),
    "dell_os10: more than the delimiter on the line that opens it": (
        "dell_os10", HEAD["dell_os10"] + "banner motd ^CWelcome^C\ninterface vlan3999\n" + AFTER["dell_os10"],
        os10_parse.MORE_ON_THE_OPENER_MESSAGE, {"line": 3}, "^C",
    ),
    # A banner typed with `%` whose text holds a line `^C`: printed with
    # ^C, it ends there, and the ^C line Dell printed is left behind.
    "dell_os10: a line of the text is the delimiter alone": (
        "dell_os10", HEAD["dell_os10"] + "banner motd ^C\nHello\n^C\n" + ACCOUNT["dell_os10"]
        + "\ninterface vlan3998\n^C\n" + AFTER["dell_os10"],
        os10_parse.ORPHAN_MESSAGE, {"line": 8, "opened": 3}, "^C",
    ),
    "aruba_aoss: a banner with no closing quote": (
        "aruba_aoss", HEAD["aruba_aoss"] + 'banner motd "good morning\nvlan 3998\n   exit\n',
        aoss_parse.UNENDED_BODY_MESSAGE, {"line": 2}, '"',
    ),
    "aruba_aoss: a typed banner with no end": (
        "aruba_aoss", HEAD["aruba_aoss"] + "banner motd %\nvlan 3998\n   exit\n",
        aoss_parse.UNENDED_BODY_MESSAGE, {"line": 2}, "%",
    ),
    # HPE's own listing whose banner never closes: the next quote is in
    # the line after it, with text after it.
    "aruba_aoss: text after the quote that ends it": (
        "aruba_aoss", HEAD["aruba_aoss"] + 'banner motd "good morning\ntacacs-server host 192.0.2.9 key "fake"\n'
        + AFTER["aruba_aoss"],
        aoss_parse.TEXT_AFTER_THE_END_MESSAGE, {"line": 3}, '"',
    ),
    "aruba_aoss: text after the quote on the line that opens it": (
        "aruba_aoss", HEAD["aruba_aoss"] + 'banner motd "Welcome" vlan 3999\n' + AFTER["aruba_aoss"],
        aoss_parse.TEXT_AFTER_THE_END_MESSAGE, {"line": 2}, '"',
    ),
    # A text with a line that is a quote: printed, the banner ends at
    # it, and the quote the switch printed after the text is left behind.
    "aruba_aoss: a line of the text is a double quote alone": (
        "aruba_aoss", HEAD["aruba_aoss"] + 'banner motd "Hello\n"\n' + ACCOUNT["aruba_aoss"]
        + '\nvlan 3998\n   exit\n"\n' + AFTER["aruba_aoss"],
        aoss_parse.ORPHAN_MESSAGE, {"line": 7, "opened": 2}, '"',
    ),
    # The same with a line of the text that ends in a quote.
    "aruba_aoss: a line of the text ends in a double quote": (
        "aruba_aoss", HEAD["aruba_aoss"] + 'banner motd "Welcome"\n' + ACCOUNT["aruba_aoss"]
        + '\nbye"\n' + AFTER["aruba_aoss"],
        aoss_parse.ORPHAN_MESSAGE, {"line": 4, "opened": 2}, '"',
    ),
    "cisco_iosxr: a banner with no end": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner motd ;\n" + ACCOUNT["cisco_iosxr"] + "\n" + AFTER["cisco_iosxr"],
        xr_parse.UNENDED_BODY_MESSAGE, {"line": 3}, ";",
    ),
    # Its text on the line that opens it, and no other `#`.
    "cisco_iosxr: a banner with no end, its text on the line that opens it": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner login # Welcome\nvrf X\n" + AFTER["cisco_iosxr"],
        xr_parse.UNENDED_BODY_MESSAGE, {"line": 3}, "#",
    ),
    # IOS's form: `banner` and a delimiter, with no type.
    "cisco_iosxr: a banner with no type": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner ^C\n" + ACCOUNT["cisco_iosxr"] + "\n^C\n" + AFTER["cisco_iosxr"],
        xr_parse.UNKNOWN_BANNER_MESSAGE, {"line": 3}, "^",
    ),
    "cisco_iosxr: a type IOS XR does not list": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner config-save ;\nvrf X\n;\n" + AFTER["cisco_iosxr"],
        xr_parse.UNKNOWN_BANNER_MESSAGE, {"line": 3}, ";",
    ),
    "cisco_iosxr: a banner with no text after its type": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner motd\nvrf X\n" + AFTER["cisco_iosxr"],
        xr_parse.UNKNOWN_BANNER_MESSAGE, {"line": 3}, ";",
    ),
    "cisco_iosxr: an aaa banner IOS XR does not list": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "aaa banner fail-message ;\nvrf X\n;\n" + AFTER["cisco_iosxr"],
        xr_parse.UNKNOWN_BANNER_MESSAGE, {"line": 3}, ";",
    ),
    # Printed with `^C`, a caret alone: read as one character the banner
    # ends there and the account after it is configuration; read as two
    # it runs on.
    "cisco_iosxr: a caret alone in a banner printed with ^C": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner motd ^C\nbye^\n" + ACCOUNT["cisco_iosxr"] + "\n^C\n"
        + AFTER["cisco_iosxr"],
        xr_parse.CARET_MESSAGE, {"line": 4}, "^",
    ),
    "cisco_iosxr: a caret alone on the line that opens a banner printed with ^c": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner motd ^cWelcome^\n" + ACCOUNT["cisco_iosxr"] + "\n^c\n"
        + AFTER["cisco_iosxr"],
        xr_parse.CARET_MESSAGE, {"line": 3}, "^",
    ),
    # As Cisco's xrdocs.io shows `show running-config` print a banner set
    # through NETCONF: no second `!`, and the next one the comment line
    # under the user's stanza.  Read as typed, the account is the
    # banner's text; read as a text with no end, it is configuration.
    "cisco_iosxr: a banner printed with no end, its first character the comment mark": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner login ! Unauthorised access to this device is restricted.\n"
        + ACCOUNT["cisco_iosxr"] + "\n!\n" + AFTER["cisco_iosxr"],
        xr_parse.NO_END_OF_ITS_OWN_MESSAGE, {"line": 7, "opened": 3}, "!",
    ),
    # The comment mark alone on the line that opens it: typed, a banner
    # whose end is a line the router prints between stanzas too.
    "cisco_iosxr: a banner opened with the comment mark alone, text under it": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner motd !\nWelcome\n" + ACCOUNT["cisco_iosxr"] + "\n!\n"
        + AFTER["cisco_iosxr"],
        xr_parse.NO_END_OF_ITS_OWN_MESSAGE, {"line": 8, "opened": 3}, "!",
    ),
    # The end the parser finds after text on its own line.
    "cisco_iosxr: a banner opened with the comment mark, its end after text": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner motd !\nWARNING!\n" + ACCOUNT["cisco_iosxr"] + "\n!\n"
        + AFTER["cisco_iosxr"],
        xr_parse.NO_END_OF_ITS_OWN_MESSAGE, {"line": 4, "opened": 3}, "!",
    ),
    # As xrdocs.io shows `show configuration commit changes` print it:
    # the text's first letter taken for a delimiter, which comes again
    # only in a word further on.
    "cisco_iosxr: a banner printed with no end, its first character a letter": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner login Unauthorised access to this device is restricted.\n"
        + ACCOUNT["cisco_iosxr"] + "\ninterface Bundle-Ether1\n description Uplink\n!\n" + AFTER["cisco_iosxr"],
        xr_parse.NO_END_OF_ITS_OWN_MESSAGE, {"line": 8, "opened": 3}, "U",
    ),
    "cisco_iosxr: a banner printed with no end, its first character a digit": (
        "cisco_iosxr", HEAD["cisco_iosxr"] + "banner motd 24 hours a day\n" + ACCOUNT["cisco_iosxr"]
        + "\nvrf X\n rd 65000:2\n!\n" + AFTER["cisco_iosxr"],
        xr_parse.NO_END_OF_ITS_OWN_MESSAGE, {"line": 8, "opened": 3}, "2",
    ),
}
#: The refusals of a body with no end, and of a text that holds its end.
UNENDED = [name for name, (codec, _, sentence, _, _) in REFUSED.items()
           if sentence is MODULES[codec][0].UNENDED_BODY_MESSAGE]
ORPHANS = {codec: [name for name, (c, _, sentence, _, _) in REFUSED.items()
                   if c == codec and sentence is getattr(MODULES[codec][0], "ORPHAN_MESSAGE", None)]
           for codec in ("cisco_iosxe_cli", "dell_os10", "aruba_aoss")}
#: Each word of the texts above that is the config's, not a sentence's.
_TEXT_WORDS = ("3998", "3999", "morning", "Welcome", "WARNING", "fake", "tacacs", "EGRESS", "backup",
               "intruder", "Press", "Hello", "bye", "PHONE", "LINKUP", "YES", "Unauthorised", "Uplink",
               "hours", "65000")
_WORD = re.compile(r"[^\s`'\"()]+")


def _quotes_nothing(error: ParseError, sentence: str, delimiter: str) -> None:
    """*error* says *sentence* with numbers in it, and nothing else."""
    fixed = set(_WORD.findall(re.sub(r"\{\w+\}", "", sentence)))
    extra = set(_WORD.findall(str(error))) - fixed
    assert error.path.split()[-1] in extra and all(word.isdigit() for word in extra), extra
    assert error.snippet == ""
    assert delimiter not in str(error)
    assert [w for w in _TEXT_WORDS if w in str(error)] == []


def _check_refused(name: str) -> None:
    codec, text, sentence, numbers, delimiter = REFUSED[name]
    error = _refusal(codec, text)
    assert str(error) == sentence.format(**numbers), name
    assert error.path == f"line {numbers['line']}", name
    _quotes_nothing(error, sentence, delimiter)
    job = run_plan_with_checked_names(get_codec(codec), get_codec("juniper_junos"), text, port_rename_map={})
    assert (job.status.value, job.error) == ("failed", "parse failed: " + str(error)), name


@pytest.mark.parametrize("name", list(REFUSED))
def test_a_banner_that_cannot_be_told_from_the_config_is_refused(name: str) -> None:
    """Read as it stands, the rest of the config would be the banner's
    text, or where the banner ends cannot be told: refused in words,
    naming the line, quoting nothing of the text and no delimiter (the
    delimiter is the operator's), and the job says ``parse failed:``."""
    _check_refused(name)


def _line_end_sentence(codec: str) -> str:
    command = "show running-configuration" if codec == "dell_os10" else "show running-config"
    return _scanner.LINE_END_MESSAGE.format(codec=codec, command=command, line="{line}")


def test_the_sentences_name_no_delimiter_and_say_what_to_paste() -> None:
    sentences = [
        ios_parse.UNENDED_BODY_MESSAGE, ios_parse.ORPHAN_MESSAGE, ios_parse.AUTO_MACRO_MESSAGE,
        nxos_parse.UNENDED_BODY_MESSAGE,
        aoscx_parse.UNENDED_BODY_MESSAGE, aoscx_parse.MORE_ON_THE_OPENER_MESSAGE,
        aoscx_parse.TWO_READINGS_MESSAGE,
        os10_parse.UNENDED_BODY_MESSAGE, os10_parse.MORE_ON_THE_OPENER_MESSAGE, os10_parse.ORPHAN_MESSAGE,
        aoss_parse.UNENDED_BODY_MESSAGE, aoss_parse.TEXT_AFTER_THE_END_MESSAGE, aoss_parse.ORPHAN_MESSAGE,
        xr_parse.UNENDED_BODY_MESSAGE, xr_parse.UNKNOWN_BANNER_MESSAGE, xr_parse.CARET_MESSAGE,
        xr_parse.NO_END_OF_ITS_OWN_MESSAGE,
        *(_line_end_sentence(codec) for codec in (*CODECS, "arista_eos")),
    ]
    for sentence in sentences:
        assert sentence.count("{line}") >= 1, sentence
        assert "show running-config" in sentence or "remove the banner's lines" in sentence, sentence
        for mark in ("^", '"', "!", "#", "%", "$"):
            assert mark not in sentence, (mark, sentence)
    # IOS XR prints the delimiter that was typed: `;` and `/` among the
    # commonest.
    for sentence in (
        xr_parse.UNENDED_BODY_MESSAGE, xr_parse.UNKNOWN_BANNER_MESSAGE, xr_parse.CARET_MESSAGE,
        xr_parse.NO_END_OF_ITS_OWN_MESSAGE,
    ):
        assert ";" not in sentence and "/" not in sentence, sentence
    # Each sentence for a text that holds its end names the banner's line,
    # and so does the one for a banner that may have no end.
    for sentence in (
        ios_parse.ORPHAN_MESSAGE, os10_parse.ORPHAN_MESSAGE, aoss_parse.ORPHAN_MESSAGE,
        xr_parse.NO_END_OF_ITS_OWN_MESSAGE,
    ):
        assert "{opened}" in sentence, sentence
    # Its delimiter can be a capital letter or a digit: the sentence
    # holds neither.
    assert not re.search(r"[A-Z0-9]", re.sub(r"\{\w+\}|IOS XR|NETCONF|CLI|Cisco's|A banner|Read|This", "",
                                             xr_parse.NO_END_OF_ITS_OWN_MESSAGE))


# ---------------------------------------------------------------------------
# (d) Every committed input of the seven, as it was
# ---------------------------------------------------------------------------

#: The committed inputs of each parser.
_DIRS = {
    "aruba_aoscx": ("real/aruba_aoscx", "synthetic/aruba_aoscx"),
    "aruba_aoss": ("real/aruba_aoss", "synthetic/aruba_aoss", "aruba_aoss"),
    "cisco_iosxe_cli": ("real/cisco_iosxe", "synthetic/cisco_iosxe_cli", "iosxe"),
    "cisco_nxos": ("real/cisco_nxos", "synthetic/cisco_nxos"),
    "dell_os10": ("real/dell_os10", "synthetic/dell_os10"),
    "arista_eos": ("real/arista_eos", "synthetic/arista_eos"),
    "cisco_iosxr": ("real/cisco_iosxr", "synthetic/cisco_iosxr"),
}
_NOT_A_CAPTURE = {".md", ".py", ".pyc", ".xml", ".json", ".yaml", ".yml"}


def _committed() -> list[tuple[str, str]]:
    """``(codec, path under tests/fixtures)`` for every committed input."""
    found = []
    for codec, dirs in _DIRS.items():
        for name in dirs:
            for path in sorted((FIXTURES / name).iterdir()):
                if path.is_file() and path.suffix.lower() not in _NOT_A_CAPTURE:
                    found.append((codec, path.relative_to(FIXTURES).as_posix()))
    return found


COMMITTED = _committed()


def _read(path: str) -> str:
    return (FIXTURES / path).read_text(encoding="utf-8", errors="replace")


def _digest(codec: str, path: str) -> str:
    """The tree of *path*, as a digest (its fields at their defaults left
    out, so that a new canonical field moves nothing here)."""
    tree = _parse(codec, _read(path)).model_dump(mode="json", exclude_defaults=True)
    return hashlib.sha256(json.dumps(tree, sort_keys=True).encode("utf-8")).hexdigest()[:12]


#: What :func:`_digest` gave for each committed input on the code as it
#: was before a banner was read as text (``8210c697``; IOS XR's on
#: ``efda1659``, before its parser read one).  A value changes
#: only when a parser's reading of that input is changed on purpose; the
#: failing assertion prints the new one.  Changed since: the carrier
#: capture, whose ``second-dot1q`` units hold their inner tag; and,
#: on purpose, every IOS XR and OS10 input that states an ``mtu``,
#: when the tree's MTU became the payload (``MTU_BEYOND_THE_PAYLOAD``
#: in ``codecs/_helpers.py``); every input that states an IP MTU apart
#: from its MTU, and every AOS-CX input that raises the MTU of an IPv4
#: interface and leaves its IP MTU at 1500, when the tree gained an IP
#: MTU of its own (``CanonicalInterface.ip_mtu``); and every AOS-CX
#: input with a VLAN interface, which is up unless it says ``shutdown``
#: (``test_an_aoscx_vlan_interface_is_up.py``); and the AOS-S kitchen
#: sink, which holds one manager and one operator account as a switch
#: does (``codecs/aruba_aoss/test_one_account_per_role.py``); and every
#: IOS-XE input with a local account, when the parser stopped making
#: up a role from the privilege level (``netcanon/migration/_roles.py``);
#: and every IOS-XE input with an ``ip address dhcp`` interface, when the
#: parser read the line back (``test_what_is_written_is_read_back.py``);
#: and every OS10 input with an ``interface range`` stanza, when each
#: became a row (``test_a_header_names_one_interface.py``), and again
#: when each range of Ethernet ports became a record for each port and
#: no row, the rest of its tree as it was
#: (``codecs/dell_os10/test_interface_range.py``); and every
#: OS10 input with a line in column 0 that no reader takes, when each
#: kind became a row, the rest of its tree as it was
#: (``codecs/dell_os10/test_what_no_reader_takes.py``); and every
#: OS10 input with a bare ``ip name-server``, ``ntp server`` or
#: ``logging server`` line, when the management plane was read, its
#: rows for those lines gone and the rest of its tree as it was
#: (``codecs/dell_os10/test_management_plane.py``); and every AOS-S
#: input with an ``ip dns``, ``sntp``, ``ntp`` or ``logging`` line,
#: when its management plane was read by priority and by what the
#: switch polls, its rows for those lines changed and the rest of its
#: tree as it was (``codecs/aruba_aoss/test_management_plane.py``); and
#: every EOS input with a line in column 0 that no reader takes, when
#: each kind became a row, the rest of its tree as it was
#: (``codecs/arista_eos/test_what_no_reader_takes.py``); and every
#: NX-OS input, each of which has a line in column 0 that no reader
#: takes, when each kind became a row, the rest of its tree as it was
#: (``codecs/cisco_nxos/test_what_no_reader_takes.py``); and every
#: AOS-CX input with a line in column 0 that no reader takes, when
#: each kind became a row, the rest of its tree as it was
#: (``codecs/aruba_aoscx/test_what_no_reader_takes.py``); and every
#: IOS XR input with a line in column 0 that no reader takes, when each
#: kind became a row, the rest of its tree as it was
#: (``codecs/cisco_iosxr/test_what_no_reader_takes.py``); and every
#: AOS-S input with a line in column 0 that no reader takes, when each
#: kind became a row, the rest of its tree as it was
#: (``codecs/aruba_aoss/test_what_no_reader_takes.py``); and every
#: IOS-XE input with a line in column 0 that no reader takes, when each
#: kind became a row, the rest of its tree as it was
#: (``codecs/cisco_iosxe_cli/test_what_no_reader_takes.py``); and
#: every input with a DNS, NTP or syslog server reached in a VRF
#: other than the global table, when such a server was left out and
#: counted in a row, the rest of its tree as it was
#: (``test_a_server_in_another_vrf.py``); and every AOS-CX input with an
#: ``ntp`` or ``ip dns`` line, when its domain, resolvers and time
#: servers were read, its rows for those lines changed and the rest of
#: its tree as it was (``codecs/aruba_aoscx/test_management_plane.py``);
#: and the user-contributed Catalyst 9300 capture, when its certificate
#: bodies, its trustpoint's number and two interface descriptions were
#: made synthetic (``tests/unit/test_fixture_key_material.py``); and every
#: OS10 input with a host line that sends SNMPv3 notifications, when
#: such a line became a row and no trap host, the rest of its tree as
#: it was (``test_a_trap_host_has_no_invented_community.py``); and every
#: input with a VTEP, when a VTEP's address got a field of its own
#: (``CanonicalVxlan.source_address``) and the source interface became
#: the interface that holds it, the rest of each tree as it was
#: (``test_a_word_is_not_a_name.py``); and the IOS-XE input with routes
#: whose next hop is learned from DHCP, when such a route was left out
#: and counted in a row, the rest of its tree as it was (the same); and
#: every input with an SNMP community, when the tree held each community
#: with its access and a restricted one was left out and counted in a
#: row, the rest of its tree as it was (``test_snmp_communities.py``);
#: and every input with an SNMP trap host, when a host became a record
#: that holds the community its traps are sent with, the rest of each
#: tree as it was -- the IOS-XE kitchen sink with the community line
#: IOS inserts for a host line's community as well
#: (``test_a_trap_host_keeps_its_community.py``); and the synthetic AOS-S
#: kitchen sink, when its two SNMPv3 users were put in a group the switch
#: has (``managerpriv``), the rest of its tree as it was
#: (``codecs/aruba_aoss/test_a_v3_users_group.py``); and the IOS-XE
#: input with host lines that name a VRF or a UDP port, when such a
#: line became a row and no trap host, the rest of its tree as it was
#: (``test_a_trap_host_in_another_vrf.py``); and the IOS XR input with
#: SNMP communities, when IOS XR's SNMP was read, its row for those
#: lines gone and the rest of its tree as it was
#: (``codecs/cisco_iosxr/test_snmp.py``); and every NX-OS input with an
#: SNMPv3 user in a role NX-OS has built in, and the IOS-XE kitchen sink,
#: whose users' group reads every object, when the tree said what a
#: user's group grants it, the rest of each tree as it was
#: (``test_a_v3_users_group_is_declared.py``); and the three AOS-CX
#: inputs with the management port's ``ip static`` or an IPv6 active
#: gateway, when what an interface states and no reader takes became a
#: row, the rest of each tree as it was
#: (``codecs/aruba_aoscx/test_what_an_interface_states_unread.py``);
#: and the two of them with the management port's ``ip static``, when
#: that address was read as the port's and its gateway kept a row of
#: its own, the rest of each tree as it was
#: (``codecs/aruba_aoscx/test_the_management_address.py``); and the
#: four with the management port's ``ip dhcp``, when it was read as
#: the port's DHCP client, the rest of each tree as it was (the same
#: module); and the AOS-CX input with an IPv6 active gateway, when
#: that gateway was read and its row went, the rest of its tree as it
#: was (``codecs/aruba_aoscx/test_an_ipv6_active_gateway.py``); and
#: the AOS-S input with ``ip address dhcp-bootp`` in three VLANs and
#: the OS10 input with ``ip address dhcp`` on its management port,
#: when that line was read as the interface's DHCP client (on AOS-S
#: the VLAN's ``Vlan<N>`` interface is made for it), the rest of each
#: tree as it was (``test_a_dhcp_client_is_read.py``); and the EOS
#: kitchen sink, which was given a ``clock timezone`` line when the
#: parser read the zone (``test_time_zones.py``); and the two OS10
#: inputs whose ``clock timezone`` line was a row until the parser read
#: it as a fixed offset, the rest of each tree as it was; and the IOS-XE
#: kitchen sink, whose ``clock timezone UTC 0 0`` was a row until the
#: parser read an offset with no summer time beside it; and the two
#: AOS-S inputs whose ``time timezone 60`` beside a daylight-time rule
#: was a row of the management plane, and is the time zone's own row;
#: and the IOS-XE kitchen sink, whose ``ip default-gateway`` beside a
#: route to the default, with neither ``ip routing`` line, is left out
#: and said, the rest of its tree as it was
#: (:func:`test_the_kitchen_sink_moved_by_its_gateway_alone`); and the
#: AOS-S input with ``ip authorized-managers`` lines, when their row said
#: that they may limit who may ask SNMP too, and again when its one
#: community, answered only to those hosts, was left out with a row of
#: its own, the rest of its tree as it was
#: (``codecs/aruba_aoss/test_what_no_reader_takes.py``); and the two
#: IOS-XE inputs and the NX-OS one whose lines name the list of an SNMP
#: community, an SNMPv3 group or the NTP server, when a row named that
#: list, the rest of each tree as it was
#: (``test_a_filter_in_use_is_named.py``).
BEFORE: dict[str, str] = {
    # Moved on purpose, by its management port's VRF and gateway and nothing
    # else (codecs/aruba_aoscx/test_the_management_vrf.py): was
    # "23e2e2282c7e".
    "real/aruba_aoscx/aoscx_dcn_arch3_ebgp_leaf1a.cfg": "9407eff81029",
    # Moved on purpose, by its management port's VRF and gateway and nothing
    # else (codecs/aruba_aoscx/test_the_management_vrf.py): was
    # "9157d50dcde4".
    "real/aruba_aoscx/aoscx_dcn_arch3_ibgp_leaf1a.cfg": "108a38e432a2",
    # Moved on purpose, by its management port's VRF and gateway and nothing
    # else (codecs/aruba_aoscx/test_the_management_vrf.py): was
    # "e36df4fc80e6".
    "real/aruba_aoscx/aoscx_dcn_arch4_core1_1.cfg": "d15cddf12b7e",
    # Moved on purpose, by its management port's VRF and gateway and nothing
    # else (codecs/aruba_aoscx/test_the_management_vrf.py): was
    # "83a3592c2bbd".
    "real/aruba_aoscx/aoscx_dcn_arch4_core1_2.cfg": "df01167041ed",
    # And again, by its rows for the filters in use and nothing else
    # (test_a_filter_in_use_is_named.py): was "c6c0276349ce".
    # And again, by its management port's VRF and gateway and nothing
    # else (codecs/aruba_aoscx/test_the_management_vrf.py): was
    # "f6725d7b622c".
    "real/aruba_aoscx/canu_csm17_spine001_ipv6_vrf.cfg": "2eeb30c2c895",
    # Its `admin` secret is read by its `ciphertext` keyword, not by its
    # shape (test_a_typed_password_is_not_a_hash.py): was "48321a06dd41".
    # And again, by one row and nothing else: its `snmp-server vrf
    # default` is read as enabling the SNMP agent, and the row that named
    # the line went (codecs/aruba_aoscx/test_snmp_where_it_is_enabled.py):
    # was "40f4fe449bdd".
    # And again, by its rows for the filters in use and nothing else
    # (test_a_filter_in_use_is_named.py): was "371c26e1121e".
    # And again, by its management port's VRF and gateway and nothing
    # else (codecs/aruba_aoscx/test_the_management_vrf.py): was
    # "e00a103a5d4f".
    "real/aruba_aoscx/netutils_aoscx_snmpv3_glcx1009.cfg": "734373a4e3c5",
    "synthetic/aruba_aoscx/kitchen_sink.cfg": "788b562a1a59",
    "real/aruba_aoss/aruba_central_5memberstack_rendered.cfg": "b4aba345d4cb",
    # Moved on purpose: `snmp-server contact "IT" location "1OG"` is read
    # as a contact and a location (test_snmp_contact_and_location.py).
    # And again, by its local users and nothing else: its bare
    # `password manager` and `password operator` are each an account
    # that holds no secret (codecs/aruba_aoss/test_every_account_form.py):
    # was "fffcddd76bc4".
    "real/aruba_aoss/hpe_community_2920_wb1608_dhcp_snooping.cfg": "4a635bc8e697",
    # Moved on purpose, by its local users and nothing else: its bare
    # `password manager` is an account that holds no secret
    # (test_every_account_form.py): was "06c7aeab8a24".
    "real/aruba_aoss/hpe_community_2930f_wc1607_intervlan.cfg": "90ffe23dbec3",
    # Moved on purpose, by its DHCP pools and nothing else: the switch's
    # server is enabled, and its three `dhcp-server pool` stanzas are
    # read (test_dhcp_server_pools.py): was "dd1030133a7a".
    "real/aruba_aoss/hpe_community_2930f_wc1610_dhcp_server.cfg": "1b2e918b6cb1",
    # Moved on purpose, by a row each and nothing else: the `oobm` and
    # `stacking` stanzas are listed among the sections not translated
    # (TestArubaAOSSStack): were "a4e275c2c670" and "fa27e0f87457".
    "real/aruba_aoss/hpe_community_5406rzl2_kb1515.cfg": "d7586dbd6f65",
    # And again, by the DHCPv6 client of its VLAN 1 and nothing else
    # (test_an_ipv6_client_is_read.py): was "518a294b351d".
    "real/aruba_aoss/user_contrib_2930m_wc1611.cfg": "c7564d47ad82",
    "synthetic/aruba_aoss/kitchen_sink.cfg": "ff31e3d3fd46",
    "aruba_aoss/show_run_simple.txt": "3f86d912a75c",
    # Moved on purpose, by one row and nothing else: its TACACS+ groups
    # and the servers they name (codecs/_server_groups.py): was
    # "efa50219e6d1".
    "real/cisco_iosxe/batfish_cisco_aaa.txt": "4ecf0c513f74",
    # Moved on purpose, by its tunnels' ends and a row and nothing
    # else: `tunnel source` and `tunnel destination` are read, and its
    # `tunnel source dynamic` is listed among the sections not
    # translated (codecs/cisco_iosxe_cli/test_a_tunnels_two_ends.py):
    # was "ac89fc3d7159".  And again, by its empty `interface Null0`
    # stanza and nothing else: the null interface is no record of the
    # tree, and an empty stanza is no row
    # (test_the_null_interface_is_not_a_port.py): was "ea32b3609fe4".
    # And again, by a tunnel's kind and four rows and nothing else:
    # `tunnel0`'s `gre multipoint` is a mode the tree does not hold,
    # said with its `key`, `bandwidth` and `path-mtu-discovery`, and
    # `tunnel-ip6`, a name IOS has no tunnel interface for, is given
    # no kind (codecs/cisco_iosxe_cli/test_a_tunnels_mode_is_read.py):
    # was "5c31657f5445".
    # And again, by its rows for the filters in use and nothing else
    # (test_a_filter_in_use_is_named.py): was "0003eada8c7b".
    # And again, by its rows for a port's `service instance` and
    # `xconnect` and nothing else
    # (test_a_port_in_a_layer_two_service.py): was "97d039ae4f78".
    # And again, by its row for a port in a security zone and nothing
    # else (test_a_filter_in_force_holds_the_job.py): was "135cb8b1eae9".
    "real/cisco_iosxe/batfish_cisco_interface.txt": "28535b6edfcd",
    # Moved on purpose, by its two VRF routes and a row and nothing
    # else: the next hop of each is in the global table (`global`), so
    # it is left out and counted (test_a_next_hop_in_another_vrf.py):
    # was "ab1f0cce8811".  And again, by its rows for routes and nothing
    # else (test_a_static_route_left_out_holds_the_job.py): the route line
    # with no next hop is counted, not shown as `ip route`, and both rows
    # hold the job: was "8c473f531317".
    "real/cisco_iosxe/batfish_cisco_ip_route.txt": "c83001347365",
    "real/cisco_iosxe/batfish_cisco_logging.txt": "98513693bd56",
    "real/cisco_iosxe/batfish_cisco_snmp.txt": "9caf2a1088da",
    # Moved on purpose, by its one VRRP group's version and nothing
    # else: a group of the classic form, in a config with no `fhrp
    # version vrrp v3`, is IOS-XE's version 2
    # (test_vrrp_version_not_stated.py): was "a815181890bd".
    "real/cisco_iosxe/batfish_iosxe_basic_vrrp.txt": "19ce0d2f60bb",
    # Moved on purpose, by the kind of one port and nothing else: a front
    # port in a management VRF is not the management port
    # (test_a_front_port_in_a_management_vrf.py): was "ad597c60a42b".
    "real/cisco_iosxe/ciscolive_brkops1104_evpn_leaf_iosxe1715.txt": "d1112f19adc8",
    # The IOSv capture whose every line is at column 0 was here: the
    # IOS-XE CLI parser refuses it, and it is kept under ``refused/``
    # (``test_a_flat_text_is_refused.py``).
    "real/cisco_iosxe/cml_saumur_iosxe1712_pvrstp.txt": "33de03286694",
    # And again, by its rows for the filters in use and nothing else
    # (test_a_filter_in_use_is_named.py): was "806b463dfba1".
    "real/cisco_iosxe/ntc_carrier_interfaces.txt": "9fc2dd261636",
    "real/cisco_iosxe/racc_cat8000v_iosxe179_netconf.txt": "6a7bb5d63800",
    "real/cisco_iosxe/racc_csr1000v_iosxe169_bgp_ospf.txt": "4342112a3c23",
    # Moved on purpose, by its tunnels' ends and nothing else
    # (codecs/cisco_iosxe_cli/test_a_tunnels_two_ends.py): was
    # "a4c84dfdfed7".  And again, by its twenty routes whose next hop
    # is learned from DHCP and a row and nothing else: each is left out
    # and counted (test_a_word_is_not_a_name.py): was "25f529f54c46".
    # And again, by a tunnel's kind and a row and nothing else:
    # `Tunnel1`, which states no mode line, is GRE, and `Tunnel100`'s
    # `tunnel protection` is said
    # (codecs/cisco_iosxe_cli/test_a_tunnels_mode_is_read.py): was
    # "0052ea1b1707".
    # And again, by its rows for the filters in use and nothing else
    # (test_a_filter_in_use_is_named.py): was "0ba06243e652".
    # And again, by the end of one row and nothing else: its routes
    # learned from DHCP hold the job
    # (test_a_static_route_left_out_holds_the_job.py): was "01422cca7726".
    "real/cisco_iosxe/racc_csr1_iosxe173_umbrella_sig.txt": "9dd71f170017",
    # Moved on purpose, by a row and nothing else: `switch 1 provision
    # c9300-24ux` is listed among the sections not translated
    # (TestCatalystStack): was "7192fbc5fd5e".
    "real/cisco_iosxe/user_contrib_cat9300_iosxe1712.txt": "2073c0b93baf",
    # Moved on purpose: its RADIUS ``key 7`` is held behind ``iosxe:``.
    # And again, by its two DHCP pools and nothing else: each is read as
    # the server hands it out, with a range and the interface whose
    # subnet is its network (test_a_pool_as_the_server_hands_it_out.py):
    # was "70caca86d542".  And again, by a row and nothing else: the
    # view its SNMPv3 group reads is stated (every object), a line
    # listed among the sections not translated
    # (test_a_v3_user_in_a_restricted_group.py): was "019999069776".
    # And again, by its default gateway and a row and nothing else:
    # it states a route to the default beside the gateway and neither
    # `ip routing` line, so the gateway is left out and said
    # (codecs/cisco_iosxe_cli/test_a_gateway_a_router_does_not_use.py):
    # was KITCHEN_SINK_BEFORE_ITS_GATEWAY, below.
    # Moved on purpose, by the kind of one port and nothing else: its
    # ``GigabitEthernet0`` in ``Mgmt-vrf`` is the management port
    # (test_a_front_port_in_a_management_vrf.py): was "acb1bb71346b".
    "synthetic/cisco_iosxe_cli/kitchen_sink.txt": "f2940e347868",
    "iosxe/show_run_simple.txt": "b7afff98990f",
    # Moved on purpose, by two rows and nothing else: two of its VLAN
    # interfaces state `ipv6 address use-link-local-only`
    # (test_an_address_the_device_makes.py): was "fd0b0e4243d9".
    "real/cisco_nxos/akarneliuk_evpn_vxlan_mcast_leaf_c1l1_nxos939.txt": "5009bfbc3020",
    "real/cisco_nxos/batfish_nxos_bgp_redist_d1.txt": "a7b021880d64",
    "real/cisco_nxos/batfish_nxos_evpn_l2vni_nx1.txt": "8828fd1669be",
    "real/cisco_nxos/batfish_nxos_evpn_l3vni_nx1.txt": "9178de9b8ab2",
    "real/cisco_nxos/batfish_nxos_evpn_l3vni_nx2.txt": "62097bebdb0c",
    "real/cisco_nxos/batfish_nxos_hsrp_nxos1.txt": "453349b09d8b",
    "real/cisco_nxos/batfish_nxos_hsrp_nxos2.txt": "c3dfe660f1db",
    "real/cisco_nxos/batfish_nxos_n9kv_ebgp_r1.txt": "bd65b5d34eb0",
    # Moved on purpose, by its HSRP group and nothing else: its
    # `key-string 7` is a type-7 key that is not read (the "7" was read
    # as the key), and the statements of the group that are not
    # translated are rows (test_hsrp_is_read.py): was "d0775abcee6e".
    # And again, by its `hsrp version 2` and nothing else: the version
    # is kept on the group, and its row is gone (test_hsrp_is_read.py):
    # was "1f4ef3b24b35".
    "real/cisco_nxos/busterswt_spine_leaf_xk32_1_nxos9312.txt": "1101c7eb0c9a",
    "real/cisco_nxos/nautobot_gc_nxos_snmp_spine01_nxos933.txt": "aeee05bb7bc6",
    "real/cisco_nxos/networklessons_clab_dag_symmetric_irb_leaf1_nxos1027.cfg": "40407e7c1d55",
    "real/cisco_nxos/networklessons_clab_vxlan_mcast_leaf2_nxos.cfg": "37f3d591b64b",
    # Moved on purpose, by a row and nothing else: its `hsrp version 2`
    # is not kept, and a row says so (test_hsrp_is_read.py): was
    # "f3cb7a5a89f3".  And back, by the same statement: the version is
    # kept on the group, and the row is gone: was "be3e0f89a37a".
    "synthetic/cisco_nxos/kitchen_sink.cfg": "65682e2705ae",
    # Moved on purpose, by its `interface range` rows and nothing else: each
    # such stanza is listed among the sections not translated
    # (test_a_header_names_one_interface.py): was "254896e1a85a".  And
    # again, by the range's ports and nothing else: each has a record
    # with the range's lines, and the row is gone
    # (codecs/dell_os10/test_interface_range.py): was "311f99b61d3e".  And
    # again, by its one SNMPv3 trap host and nothing else: the host line
    # is read as a host with its user and level, and its row is gone
    # (test_a_v3_trap_host_names_its_user.py): was "cb639b645ffe".  And
    # again, by its SNMPv3 user, the trap host sent as it and a row, and
    # nothing else: the user's group reads one subtree, and both are left
    # out (test_a_v3_user_in_a_restricted_group.py): was "de70f2c5198c".
    # And again, by its rows for the filters in use and nothing else
    # (test_a_filter_in_use_is_named.py): was "9f3878f32c38".
    "real/dell_os10/azlocal_tor1.txt": "7a6875e45502",
    # Moved on purpose, by its `interface range` rows and nothing else: each
    # such stanza is listed among the sections not translated
    # (test_a_header_names_one_interface.py): was "88bb0da08716".  And
    # again, by the range's ports and nothing else (the same): was
    # "eb3424ade9ae".  And again, by its one SNMPv3 trap host and nothing
    # else (test_a_v3_trap_host_names_its_user.py): was "5486d64e0e69".
    # And again, by its SNMPv3 user, the trap host sent as it and a row
    # (the same): was "8bf245be6356".
    # And again, by its rows for the filters in use and nothing else
    # (test_a_filter_in_use_is_named.py): was "b1236fe9110d".
    "real/dell_os10/azlocal_tor2.txt": "9b6c7b1d6fba",
    "real/dell_os10/azsupport_TOR1_Sample.cfg": "3a2218642e70",
    "real/dell_os10/azsupport_TOR2_Sample.cfg": "aba515878b67",
    # And again, by its rows for the filters in use and nothing else
    # (test_a_filter_in_use_is_named.py): was "d90df897bc10".
    # And again, by the IPv6 address its management port takes from a
    # router's advertisements and nothing else
    # (test_an_ipv6_client_is_read.py): was "19f0382e5a58".
    "real/dell_os10/canu_sw-leaf-bmc-001.cfg": "71db115ada94",
    # Moved on purpose, by its `interface range` rows and nothing else: each
    # such stanza is listed among the sections not translated
    # (test_a_header_names_one_interface.py): was "34857fa6db7b".  And
    # again, by the ranges' ports and nothing else: each has a record with
    # its range's lines, in its LAG and its VLANs, and the rows are gone
    # (codecs/dell_os10/test_interface_range.py): was "35449cd3a9a2".  And
    # again, by one row and nothing else: its indented lines under a `!`,
    # which no reader takes, are said
    # (codecs/dell_os10/test_lines_in_no_stanza.py): was "c94b20e9e87f".
    # And again, by the IPv6 address its management port takes from a
    # router's advertisements and nothing else
    # (test_an_ipv6_client_is_read.py): was "92979ed39e91".
    "real/dell_os10/dellgeos_S5212F-TOR1-Advanced.cfg": "f057d7240eec",
    # Moved on purpose, by its `interface range` rows and nothing else: each
    # such stanza is listed among the sections not translated
    # (test_a_header_names_one_interface.py): was "621b35863c2d".  And
    # again, by the ranges' ports and nothing else (the same): was
    # "b27ce66b0b75".  And
    # again, by one row and nothing else: its indented lines under a `!`,
    # which no reader takes, are said
    # (codecs/dell_os10/test_lines_in_no_stanza.py): was "4715570ab1e7".
    # And again, by the IPv6 address its management port takes from a
    # router's advertisements and nothing else
    # (test_an_ipv6_client_is_read.py): was "19b05f580c47".
    "real/dell_os10/dellgeos_S5212F-TOR1-Universal.cfg": "3d811240fa8e",
    # Moved on purpose, by its `interface range` rows and nothing else: each
    # such stanza is listed among the sections not translated
    # (test_a_header_names_one_interface.py): was "a115f3940371".  And
    # again, by the ranges' ports and nothing else (the same): was
    # "6c9745752293".  And
    # again, by one row and nothing else: its indented lines under a `!`,
    # which no reader takes, are said
    # (codecs/dell_os10/test_lines_in_no_stanza.py): was "476261bfdd89".
    # And again, by the IPv6 address its management port takes from a
    # router's advertisements and nothing else
    # (test_an_ipv6_client_is_read.py): was "51f2d030f97f".
    "real/dell_os10/dellgeos_S5212F-TOR2-Advanced.cfg": "870b39cef2e0",
    # Moved on purpose, by its `interface range` rows and nothing else: each
    # such stanza is listed among the sections not translated
    # (test_a_header_names_one_interface.py): was "c6abd209a7bc".  And
    # again, by the ranges' ports and nothing else (the same): was
    # "36d87c78fda1".  And
    # again, by one row and nothing else: its indented lines under a `!`,
    # which no reader takes, are said
    # (codecs/dell_os10/test_lines_in_no_stanza.py): was "635f162610d4".
    # And again, by the IPv6 address its management port takes from a
    # router's advertisements and nothing else
    # (test_an_ipv6_client_is_read.py): was "a4fd2c1033f5".
    "real/dell_os10/dellgeos_S5212F-TOR2-Universal.cfg": "b32130e1c342",
    # Moved on purpose, by its two SNMPv3 users and nothing else: each is
    # in a group the config does not declare, which grants it no access,
    # and the tree says so (`group_access` "none",
    # test_a_v3_users_group_is_declared.py): was "83e3fd3f9e68".
    "synthetic/dell_os10/kitchen_sink.cfg": "fcac4226f0cf",
    "real/arista_eos/batfish_duplicateprivate_eos4211.txt": "9212a11c378b",
    # Moved on purpose, by the addresses of its `ip address virtual` lines
    # and nothing else: each is the interface's own address and its
    # gateway, on the interface and on its VLAN
    # (codecs/arista_eos/test_one_address_is_both.py): was "eae1bfcebc23".
    "real/arista_eos/batfish_eos_evpn_vlan_based_leaf.txt": "5dfb9b134aa2",
    # Moved on purpose, by the same (the same): was "2d6a763da423".
    "real/arista_eos/batfish_labval_dc1_leaf2a_eos4230.txt": "974010b37962",
    "real/arista_eos/karneliuk_a_eos1_eos4260.txt": "edd6d4065879",
    "real/arista_eos/ksator_dcs_7150s64_eos4224.txt": "f529e8644519",
    # Moved on purpose: its pools are written in EOS's `dhcp server`
    # grammar, and one is served on `Vlan100` (dhcp_pools.py): was
    # "5f8ca989330b".  And again, by its two SNMPv3 users and nothing
    # else: each is in a group the config does not declare, which grants
    # it no access, and the tree says so (`group_access` "none",
    # test_a_v3_users_group_is_declared.py): was "ed0b7291a135".
    "synthetic/arista_eos/kitchen_sink.txt": "cc2805598237",
    "real/cisco_iosxr/batfish_ebgp_border01.txt": "cc14bfa1bb77",
    "real/cisco_iosxr/batfish_ebgp_border02.txt": "18026db9c1da",
    "real/cisco_iosxr/batfish_ibgp_border01.txt": "9cdd850814e4",
    "real/cisco_iosxr/batfish_ibgp_rr.txt": "7147762e76a5",
    "real/cisco_iosxr/batfish_vpnv4_pe1.txt": "3a656fe28a8e",
    "real/cisco_iosxr/batfish_vpnv4_pe2.txt": "b85cb1a63142",
    "real/cisco_iosxr/batfish_vpnv4_pe3.txt": "77b16ca3da7e",
    "real/cisco_iosxr/iosxr_design_cst_pa3_xr752.cfg": "ec51ebfd9d08",
    "real/cisco_iosxr/xrdtools_isis_r1.cfg": "178d0314da43",
    "real/cisco_iosxr/xrdtools_sr_xrd1.cfg": "5dd362d97abb",
    "real/cisco_iosxr/xrdtools_srv6_pe1.cfg": "58d0148f4a0f",
    "synthetic/cisco_iosxr/kitchen_sink.cfg": "75b5a4a7443e",
}

#: The committed inputs that hold a banner: the body pass changes their
#: text, and nothing else's.
HOLD_A_BANNER = {
    # `aaa authentication banner ^C...^C`, on one line.
    "real/cisco_iosxe/batfish_cisco_aaa.txt",
    "real/aruba_aoscx/canu_csm17_spine001_ipv6_vrf.cfg",
    "real/aruba_aoscx/netutils_aoscx_snmpv3_glcx1009.cfg",
    "real/aruba_aoss/aruba_central_5memberstack_rendered.cfg",
    "real/cisco_iosxe/batfish_iosxe_basic_vrrp.txt",
    "real/cisco_iosxe/racc_cat8000v_iosxe179_netconf.txt",
    "real/cisco_iosxe/racc_csr1000v_iosxe169_bgp_ospf.txt",
    "real/cisco_nxos/busterswt_spine_leaf_xk32_1_nxos9312.txt",
    "real/dell_os10/canu_sw-leaf-bmc-001.cfg",
}


def _body_pass(codec: str) -> Callable[[str], str]:
    """The parser's body pass, looked up when asked (a test may have put
    a defect in its place)."""
    return eos_parse.without_bodies if codec == "arista_eos" else MODULES[codec][0].without_banner_bodies


def _check_committed() -> None:
    moved = {}
    for codec, path in COMMITTED:
        try:
            now = _digest(codec, path)
        except ParseError as refused:
            pytest.fail(f"{path} is refused: {refused}")
        if path in BEFORE and now != BEFORE[path]:
            moved[path] = now
    assert moved == {}


def test_every_committed_input_parses_to_the_tree_it_gave() -> None:
    """No committed input of the seven is refused, and each pinned one
    parses to the tree it gave before a banner was read as text: no
    committed banner's body holds a line a reader takes, and none ends
    a line where a device would not."""
    # A capture committed later is held to no digest, only to not being
    # refused.
    assert BEFORE and set(BEFORE) <= {path for _, path in COMMITTED}
    assert {codec for codec, _ in COMMITTED} == set(_DIRS)
    _check_committed()


#: The IOS-XE kitchen sink's pin before its ``ip default-gateway`` was
#: read only where the device uses it.
KITCHEN_SINK_BEFORE_ITS_GATEWAY = "9345ed581dce"


def test_the_kitchen_sink_moved_by_its_gateway_alone() -> None:
    """The IOS-XE kitchen sink states ``ip default-gateway 10.0.0.1``
    as its first route line, a route to the default beside it, and
    neither ``ip routing`` line: its gateway is left out, and one row
    says so.  With the route put back where its line is and that row
    taken out, the tree is the one pinned before: nothing else moved
    but the view the row of its restricted community names, and the
    kind of its management port."""
    path = "synthetic/cisco_iosxe_cli/kitchen_sink.txt"
    tree = _parse("cisco_iosxe_cli", _read(path))
    gateway = CanonicalStaticRoute(destination="0.0.0.0/0", gateway="10.0.0.1")
    assert gateway not in tree.static_routes
    assert any(
        route.destination == "0.0.0.0/0" and route.gateway == "198.51.100.2"
        for route in tree.static_routes
    )
    (row,) = left_out_rows([("unstated-gateway", ["ip", "default-gateway"])])
    assert tree.dropped_tier3_sections.count(row) == 1
    tree.dropped_tier3_sections.remove(row)
    named = " (view OPS-MIBVIEW)"
    assert len([said for said in tree.dropped_tier3_sections if named in said]) == 1
    tree.dropped_tier3_sections = [
        said.replace(named, "") for said in tree.dropped_tier3_sections
    ]
    tree.static_routes.insert(0, gateway)
    (port,) = [i for i in tree.interfaces if i.name == "GigabitEthernet0"]
    assert (port.vrf, port.kind) == ("Mgmt-vrf", "mgmt")
    port.kind = ""
    before = tree.model_dump(mode="json", exclude_defaults=True)
    digest = hashlib.sha256(json.dumps(before, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    assert digest == KITCHEN_SINK_BEFORE_ITS_GATEWAY


def _take_out_borrowed_address_rows(tree: CanonicalIntent) -> int:
    """Take the rows of ports that borrow their address out of *tree*,
    and say how many there were."""
    rows = tree.dropped_tier3_sections
    tree.dropped_tier3_sections = [row for row in rows if " unnumbered " not in row]
    return len(rows) - len(tree.dropped_tier3_sections)


def _let_the_route_rows_hold_nothing(tree: CanonicalIntent) -> None:
    """Take from each row about static routes the words that hold the
    job, as the rows read up to 0.9.0."""
    holds = row_that_holds_the_job("")
    tree.dropped_tier3_sections = [
        row.removesuffix(holds) if row.startswith("ip route: ") else row
        for row in tree.dropped_tier3_sections
    ]


def _let_the_filter_rows_hold_nothing(tree: CanonicalIntent) -> None:
    """Take from each row about a filter in use the words that hold the
    job, as the rows read up to 0.9.0, which had none for a port in a
    security zone."""
    holds = row_that_holds_the_job("")
    tree.dropped_tier3_sections = [
        row.removesuffix(holds) if row.startswith("filter in use: ") else row
        for row in tree.dropped_tier3_sections
        if not row.startswith("filter in use: zone-member security ")
    ]


LEAF = "real/cisco_iosxe/ciscolive_brkops1104_evpn_leaf_iosxe1715.txt"


def _mark_the_leafs_front_port(tree: CanonicalIntent) -> None:
    """Mark ``Ethernet1/3``, a front port in VRF ``management``, as the
    management port, as the parser did up to 0.9.0."""
    (port,) = [i for i in tree.interfaces if i.name == "Ethernet1/3"]
    assert (port.vrf, port.kind) == ("management", "")
    port.kind = "mgmt"


#: By input that has an ``unnumbered`` line: its codec, how many of its
#: ports have one, and its pin before each was a row.
BEFORE_THE_BORROWED_ADDRESS_ROWS = {
    "real/cisco_iosxe/batfish_cisco_interface.txt": ("cisco_iosxe_cli", 1, "7f488ea1f71d"),
    "real/cisco_iosxe/ciscolive_brkops1104_evpn_leaf_iosxe1715.txt": ("cisco_iosxe_cli", 3, "bb8fdbca3777"),
    "real/cisco_iosxe/racc_csr1_iosxe173_umbrella_sig.txt": ("cisco_iosxe_cli", 1, "2816206ebeea"),
    "real/cisco_nxos/busterswt_spine_leaf_xk32_1_nxos9312.txt": ("cisco_nxos", 2, "a456a2250071"),
}


@pytest.mark.parametrize("path", sorted(BEFORE_THE_BORROWED_ADDRESS_ROWS))
def test_an_input_moved_by_its_borrowed_address_rows_alone(path: str) -> None:
    codec, ports, pinned = BEFORE_THE_BORROWED_ADDRESS_ROWS[path]
    tree = _parse(codec, _read(path))
    assert _take_out_borrowed_address_rows(tree) == ports
    _let_the_route_rows_hold_nothing(tree)
    _let_the_filter_rows_hold_nothing(tree)
    if path == LEAF:
        _mark_the_leafs_front_port(tree)
    before = tree.model_dump(mode="json", exclude_defaults=True)
    digest = hashlib.sha256(json.dumps(before, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    assert digest == pinned


#: By input with a filter in use: its codec, and its pin before the row
#: that names the filter held the job.
BEFORE_ITS_FILTERS_HELD = {
    "real/aruba_aoscx/canu_csm17_spine001_ipv6_vrf.cfg": ("aruba_aoscx", "d9fadee5cdbe"),
    "real/aruba_aoscx/netutils_aoscx_snmpv3_glcx1009.cfg": ("aruba_aoscx", "5cbfbd5de6d1"),
    "real/cisco_iosxe/batfish_cisco_interface.txt": ("cisco_iosxe_cli", "7f062e809091"),
    "real/cisco_iosxe/batfish_cisco_snmp.txt": ("cisco_iosxe_cli", "13c974a989d2"),
    "real/cisco_iosxe/ntc_carrier_interfaces.txt": ("cisco_iosxe_cli", "a99bea8ebd2f"),
    "real/cisco_iosxe/racc_csr1_iosxe173_umbrella_sig.txt": ("cisco_iosxe_cli", "a393f3c495f3"),
    "real/cisco_nxos/busterswt_spine_leaf_xk32_1_nxos9312.txt": ("cisco_nxos", "84f5a2d1eedf"),
    "real/dell_os10/azlocal_tor1.txt": ("dell_os10", "c9c14ef3414e"),
    "real/dell_os10/azlocal_tor2.txt": ("dell_os10", "53c2e002bd72"),
    "real/dell_os10/canu_sw-leaf-bmc-001.cfg": ("dell_os10", "f51e9f919098"),
}


@pytest.mark.parametrize("path", sorted(BEFORE_ITS_FILTERS_HELD))
def test_an_input_moved_by_the_end_of_its_filter_rows_alone(path: str) -> None:
    codec, pinned = BEFORE_ITS_FILTERS_HELD[path]
    tree = _parse(codec, _read(path))
    _let_the_filter_rows_hold_nothing(tree)
    before = tree.model_dump(mode="json", exclude_defaults=True)
    digest = hashlib.sha256(json.dumps(before, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    assert digest == pinned


#: The Catalyst leaf's pin before the VLAN of its L3 VNI was read.
LEAF_BEFORE_ITS_L3_VNI = "2ec5c1582fdb"


def test_the_leaf_moved_by_the_vlan_of_its_l3_vni_alone() -> None:
    """``vlan configuration 200`` / ``member vni 100200`` is the VLAN the
    L3 VNI of VRF ``cml_demo`` is on, and was in no record.  With that
    record taken out the tree is the one pinned before."""
    tree = _parse("cisco_iosxe_cli", _read(LEAF))
    (record,) = [v for v in tree.vxlan_vnis if v.vni == 100200]
    assert record.vlan_id == 200
    tree.vxlan_vnis.remove(record)
    assert _take_out_borrowed_address_rows(tree) == 3
    _mark_the_leafs_front_port(tree)
    before = tree.model_dump(mode="json", exclude_defaults=True)
    digest = hashlib.sha256(json.dumps(before, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    assert digest == LEAF_BEFORE_ITS_L3_VNI


def _check_which_hold_a_banner() -> None:
    changed = {path for codec, path in COMMITTED if _body_pass(codec)(_read(path)) != _read(path)}
    assert changed == HOLD_A_BANNER


def test_the_body_pass_changes_the_inputs_that_hold_a_banner() -> None:
    _check_which_hold_a_banner()


# ---------------------------------------------------------------------------
# (e) A line end the device does not count
# ---------------------------------------------------------------------------

#: The characters ``str.splitlines`` ends a line at, a line feed and
#: ``\r\n`` aside.  A device ends a line at a line feed: a body line that
#: ends in one of these is, to the device, one line with the next.
OTHER_LINE_ENDS = {
    "CR": "\r", "VT": "\x0b", "FF": "\x0c", "FS": "\x1c", "GS": "\x1d", "RS": "\x1e",
    "NEL": "\x85", "LS": "\u2028", "PS": "\u2029",
}
#: Per parser: the text before the banner, and a banner with ``{LE}``
#: where a line ends -- on the line that opens it, a line in it and the
#: line that ends it -- with the number of that line.  Each is followed
#: by an account line: were the banner cut there, it would be read.
_EOS_HEAD = "! device: sw1 (DCS-7050, EOS-4.28.0F)\n!\nhostname sw1\n"
LINE_END_PLACES: dict[str, tuple[str, dict[str, tuple[str, int]]]] = {
    "cisco_iosxe_cli": (HEAD["cisco_iosxe_cli"], {
        "the line that opens it": ("banner motd ^C{LE}" + ACCOUNT["cisco_iosxe_cli"] + "\n^C\n", 4),
        "a line in it": ("banner motd ^C\nhi{LE}^C\n" + ACCOUNT["cisco_iosxe_cli"] + "\n^C\n", 5),
        "the line that ends it": ("banner motd ^C\nhi\nx^C{LE}" + ACCOUNT["cisco_iosxe_cli"] + "\n", 6),
    }),
    "cisco_nxos": (HEAD["cisco_nxos"], {
        "the line that opens it": ("scheduler job name J{LE}" + ACCOUNT["cisco_nxos"] + "\nend-job\n", 4),
        "a line in it": ("scheduler job name J\nx{LE}end-job\n" + ACCOUNT["cisco_nxos"] + "\nend-job\n", 5),
        "the line that ends it": ("banner motd #\nhi\nx#{LE}" + ACCOUNT["cisco_nxos"] + "\n", 6),
    }),
    "aruba_aoscx": (HEAD["aruba_aoscx"], {
        "the line that opens it": ("banner motd !{LE}" + ACCOUNT["aruba_aoscx"] + "\n!\n", 3),
        "a line in it": ("banner motd !\nWARNING!{LE}" + ACCOUNT["aruba_aoscx"] + "\n!\n", 4),
        "the line that ends it": ("banner motd !\nhi\n!{LE}" + ACCOUNT["aruba_aoscx"] + "\n", 5),
    }),
    "dell_os10": (HEAD["dell_os10"], {
        "the line that opens it": ("banner motd ^C{LE}" + ACCOUNT["dell_os10"] + "\n^C\n", 3),
        "a line in it": ("banner motd ^C\nHello{LE}^C\n" + ACCOUNT["dell_os10"] + "\n^C\n", 4),
        "the line that ends it": ("banner motd ^C\nhi\n^C{LE}" + ACCOUNT["dell_os10"] + "\n", 5),
    }),
    "aruba_aoss": (HEAD["aruba_aoss"], {
        "the line that opens it": ('banner motd "hi{LE}' + ACCOUNT["aruba_aoss"] + '\n"\n', 2),
        "a line in it": ('banner motd "hi\nWelcome"{LE}' + ACCOUNT["aruba_aoss"] + '\n"\n', 3),
        "the line that ends it": ('banner motd "hi\nbye"{LE}' + ACCOUNT["aruba_aoss"] + "\n", 3),
    }),
    "arista_eos": (_EOS_HEAD, {
        "the line that opens it": ("banner motd{LE}hi\nEOF\n" + "username intruder privilege 15 nopassword\n", 4),
        "a line in it": ("banner motd\nHello{LE}EOF\nusername intruder privilege 15 nopassword\nEOF\n", 5),
        "the line that ends it": ("banner motd\nhi\nEOF{LE}username intruder privilege 15 nopassword\n", 6),
    }),
    "cisco_iosxr": (HEAD["cisco_iosxr"], {
        "the line that opens it": ("banner motd ;{LE}" + ACCOUNT["cisco_iosxr"] + "\n;\n", 3),
        "a line in it": ("banner motd ;\nhi{LE};\n" + ACCOUNT["cisco_iosxr"] + "\n;\n", 4),
        "the line that ends it": ("banner motd ;\nhi\nx;{LE}" + ACCOUNT["cisco_iosxr"] + "\n", 5),
    }),
}
LINE_END_IDS = [
    (codec, place, name)
    for codec, (_, places) in LINE_END_PLACES.items() for place in places for name in OTHER_LINE_ENDS
]


def _check_line_end(codec: str, place: str, name: str) -> None:
    head, places = LINE_END_PLACES[codec]
    body, line = places[place]
    text = head + body.replace("{LE}", OTHER_LINE_ENDS[name])
    error = _refusal(codec, text)
    assert str(error) == _line_end_sentence(codec).format(line=line), (codec, place, name)
    assert (error.path, error.snippet) == (f"line {line}", ""), (codec, place, name)


@pytest.mark.parametrize(("codec", "place", "name"), LINE_END_IDS, ids=[" / ".join(i) for i in LINE_END_IDS])
def test_a_body_line_that_ends_where_a_device_does_not_is_refused(codec: str, place: str, name: str) -> None:
    """Each of those characters ended a banner early, or slipped past a
    refusal, and the account line after it was read: a banner was an
    account again, in jobs that said ``completed``."""
    _check_line_end(codec, place, name)


def test_the_same_texts_with_a_line_feed_are_not_refused_so() -> None:
    """The refusal is the line end's: with a line feed in its place,
    no text above is refused for its line ends."""
    for codec, (head, places) in LINE_END_PLACES.items():
        for place, (body, _) in places.items():
            try:
                _parse(codec, head + body.replace("{LE}", "\n"))
            except ParseError as error:
                assert "ends in a character" not in str(error), (codec, place)


def test_a_line_end_outside_a_body_is_the_parsers_own() -> None:
    """A form feed between two lines of the configuration ends no body,
    and is not refused here."""
    for codec in CODECS:
        text = HEAD[codec] + "\x0c\n" + AFTER[codec]
        assert _holds(codec, text) == AFTER_HOLDS, codec


# ---------------------------------------------------------------------------
# (f) Each check, handed the defect it is for, fails
# ---------------------------------------------------------------------------


def _with_a_defect(module: ModuleType, name: str, old: str, new: str) -> Callable:
    """*module*'s function *name* with *old*, one fragment of its source,
    written as *new*: a defect put back, in this process only.  A
    fragment that is no longer in the source fails here, not in
    silence."""
    source = textwrap.dedent(inspect.getsource(getattr(module, name)))
    assert source.count(old) == 1, old
    space = dict(vars(module))
    exec(compile(source.replace(old, new), "<a defect put back>", "exec"), space)
    return space[name]


def _bodies_by(monkeypatch: pytest.MonkeyPatch, defect: Callable[[str], str]) -> None:
    """The body pass as *defect*, in every place that calls it."""
    for parse_module, codec_module in MODULES.values():
        monkeypatch.setattr(parse_module, "without_banner_bodies", defect)
        monkeypatch.setattr(codec_module, "without_banner_bodies", defect)
    monkeypatch.setattr(aoss_detect, "without_banner_bodies", defect)


def _scanner_by(monkeypatch: pytest.MonkeyPatch, old: str, new: str) -> None:
    """The shared loop with a defect, in each of the parsers that call it."""
    defect = _with_a_defect(_scanner, "without_text_bodies", old, new)
    for parse_module, _ in MODULES.values():
        monkeypatch.setattr(parse_module, "without_text_bodies", defect)


def test_the_checks_fail_when_a_banner_is_read_as_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    _bodies_by(monkeypatch, lambda raw: raw)
    for codec in CODECS:
        with pytest.raises(AssertionError):
            _check_banner_tree(codec)
        with pytest.raises(AssertionError):
            _check_banner_outputs(codec)
    with pytest.raises(AssertionError):
        _check_group_banner_tree()
    with pytest.raises(AssertionError):
        _check_group_banner_outputs()
    for codec, name in FORM_IDS:
        if name in _HIDES_NOTHING:
            continue
        with pytest.raises((AssertionError, ParseError)):
            _check_form(codec, name)
    for name in REFUSED:
        with pytest.raises((AssertionError, pytest.fail.Exception)):
            _check_refused(name)
    with pytest.raises(AssertionError):
        _check_which_hold_a_banner()
    with pytest.raises(AssertionError):
        _check_the_release()


@pytest.mark.parametrize("codec", CODECS)
def test_the_tier3_check_fails_when_the_rows_are_read_from_the_banner(
    codec: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Tier-3 rows are read from the text the parser read."""
    monkeypatch.setattr(MODULES[codec][1], "without_banner_bodies", lambda raw: raw)
    with pytest.raises(AssertionError):
        _check_banner_tree(codec)


@pytest.mark.parametrize("codec", CODECS)
def test_the_json_check_fails_when_the_shape_is_read_before_the_banners(
    codec: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    parse_module, codec_module = MODULES[codec]
    source = textwrap.dedent(inspect.getsource(parse_module.parse_intent))
    found = re.search(r"raw = without_banner_bodies\(raw\)\n(.*?)shape = detect_input_shape\(raw\)", source, re.S)
    assert found is not None
    swapped = "shape = detect_input_shape(raw)\n" + found.group(1) + "raw = without_banner_bodies(raw)"
    monkeypatch.setattr(codec_module, "parse_intent", _with_a_defect(
        parse_module, "parse_intent", found.group(0), swapped,
    ))
    with pytest.raises(ParseError):
        _check_form(codec, "a banner whose text begins as JSON does")


def test_the_committed_check_fails_when_a_banner_ends_only_alone_on_a_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IOS-XE ends a banner at its delimiter ANYWHERE: an IOSv capture
    prints the closing ``^C`` after the text of the body's last line, and
    with a rule of "alone on a line" its banners never end -- two
    committed captures are refused."""
    monkeypatch.setattr(ios_parse, "ends_anywhere", lambda delimiter: lambda text, number: text.strip() == delimiter)
    with pytest.raises(pytest.fail.Exception, match="is refused"):
        _check_committed()


#: The IOS-XE forms that only the Easy VPN group's opener reads.
_GROUP_FORMS = (
    "an Easy VPN group's banner", "an Easy VPN group's banner, a typed delimiter",
    "an Easy VPN group's banner, as typed on several lines",
    "an Easy VPN group's banner whose text begins with the word text",
    "an Easy VPN group, a blank line in it, then another stanza",
)


def test_the_group_checks_fail_when_a_group_opens_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read as lines, the group's banner is configuration; and its
    ``text`` read as a web authentication word leaves a banner that runs
    on to the end of the text."""
    monkeypatch.setattr(ios_parse, "_OPENS_A_GROUP_RE", re.compile(r"(?!)"))
    with pytest.raises(AssertionError):
        _check_group_banner_tree()
    with pytest.raises(AssertionError):
        _check_group_banner_outputs()
    for name in _GROUP_FORMS:
        with pytest.raises((AssertionError, ParseError)):
            _check_form("cisco_iosxe_cli", name)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # The group never ends: a `banner` indented under the next stanza
        # opens a body.
        ("in_group = _OPENS_A_GROUP_RE", "in_group = in_group or _OPENS_A_GROUP_RE"),
        # A blank line ends the group.
        ('if text[:1] not in ("", " ", "\\t"):', 'if text[:1] not in (" ", "\\t"):'),
    ],
    ids=["the group never ends", "a blank line ends the group"],
)
def test_the_group_check_fails_when_the_group_ends_elsewhere(
    old: str, new: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ios_parse, "_openers", _with_a_defect(ios_parse, "_openers", old, new))
    with pytest.raises((AssertionError, ParseError)):
        _check_form("cisco_iosxe_cli", "an Easy VPN group, a blank line in it, then another stanza")


def test_the_macro_checks_fail_when_an_auto_macro_is_read_as_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ios_parse, "_OPENS_AN_AUTO_MACRO_RE", re.compile(r"(?!)"))
    names = [name for name, (_, _, sentence, _, _) in REFUSED.items() if sentence is ios_parse.AUTO_MACRO_MESSAGE]
    assert len(names) == 2
    for name in names:
        with pytest.raises((AssertionError, pytest.fail.Exception)):
            _check_refused(name)


def test_the_caret_check_fails_when_a_caret_alone_ends_a_banner(monkeypatch: pytest.MonkeyPatch) -> None:
    """Batfish and ciscoconfparse2 end a printed banner at a ``^`` alone;
    what the device holds ends at ``^C``."""
    monkeypatch.setattr(ios_parse, "_PRINTED_DELIMITER", "^")
    with pytest.raises(AssertionError):
        _check_form("cisco_iosxe_cli", "a caret alone in the body")


def test_the_unended_checks_fail_when_a_body_may_run_to_the_end(monkeypatch: pytest.MonkeyPatch) -> None:
    _scanner_by(monkeypatch, "if ends is not None:\n        raise ParseError(", "if False:\n        raise ParseError(")
    assert len(UNENDED) >= len(CODECS)
    for name in UNENDED:
        with pytest.raises(pytest.fail.Exception):
            _check_refused(name)


def test_the_case_checks_fail_when_a_delimiter_is_compared_without_its_case(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ios_parse, "ends_anywhere", lambda delimiter: lambda text, number: delimiter.lower() in text.lower(),
    )
    monkeypatch.setattr(
        aoscx_parse, "_ends_at_the_end_of_a_line",
        lambda delimiter: lambda text, number: text.rstrip().lower().endswith(delimiter.lower()),
    )
    for codec in ("cisco_iosxe_cli", "aruba_aoscx"):
        with pytest.raises((AssertionError, ParseError)):
            _check_form(codec, "a delimiter compared by its case")


def test_the_aoscx_checks_fail_when_a_delimiter_anywhere_ends_a_banner(monkeypatch: pytest.MonkeyPatch) -> None:
    """AOS-CX prints the delimiter after the stored text: one with text
    after it on its line is the text's, and a banner such as ``WARNING!
    Authorised access only`` runs on past it."""
    monkeypatch.setattr(aoscx_parse, "_ends_at_the_end_of_a_line", _scanner.ends_anywhere)
    with pytest.raises((AssertionError, ParseError)):
        _check_form("aruba_aoscx", "the delimiter with text after it, in the text")
    with pytest.raises((AssertionError, pytest.fail.Exception)):
        _check_refused("aruba_aoscx: a banner whose delimiter has text after it, and no other")


_TWO_READINGS = "aruba_aoscx: a line that ends with the delimiter, an account under it"


def _check_two_readings_on_every_target() -> None:
    text = REFUSED[_TWO_READINGS][1]
    for target in list_public_codecs():
        job = run_plan_with_checked_names(
            get_codec("aruba_aoscx"), get_codec(target), text, port_rename_map={},
        )
        assert job.status.value == "failed", target
        assert job.error == "parse failed: " + aoscx_parse.TWO_READINGS_MESSAGE.format(line=4), target
        assert "intruder" not in (job.rendered or ""), target


def test_aoscx_a_line_read_two_ways_reaches_no_target() -> None:
    """Read as the banner's end, the account under ``WARNING!`` was in
    the output of nearly every target, most of them in a job that said
    ``completed``."""
    _check_two_readings_on_every_target()


def test_the_two_readings_check_fails_when_the_line_is_taken_for_the_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        aoscx_parse._LinesAfterABanner, "text_may_go_on", lambda self, number, delimiter: False,
    )
    with pytest.raises((AssertionError, pytest.fail.Exception)):
        _check_refused(_TWO_READINGS)
    with pytest.raises(AssertionError):
        _check_two_readings_on_every_target()


def test_aoscx_each_of_many_banners_is_asked_about_its_own_line() -> None:
    """The cursor over the later lines only goes forward: a question for
    a later banner is answered from that banner's own next line."""
    banner = "banner motd !\nlast!\n\n!\n"
    assert aoscx_parse.without_banner_bodies(banner * 50).count("last") == 0
    with pytest.raises(ParseError) as refused:
        aoscx_parse.without_banner_bodies(banner * 3 + "banner exec !\nlast!\nvlan 3998\n!\n")
    assert refused.value.path == "line 14"


def test_aoscx_known_limit_a_text_line_of_the_delimiter_alone_ends_the_banner() -> None:
    """The form every banner is printed in: nothing tells such a line
    of the text from the end, so what follows it is read as config.  A
    known limitation, pinned so that closing it fails here."""
    text = HEAD["aruba_aoscx"] + "banner motd !\nhello\n!\n" + ACCOUNT["aruba_aoscx"] + "\n!\n" + AFTER["aruba_aoscx"]
    assert "intruder" in [user.name for user in _parse("aruba_aoscx", text).local_users]


#: The IOS XR refusals of a banner that may have no end of its own.
_NO_END = [name for name, (_, _, sentence, _, _) in REFUSED.items()
           if sentence is xr_parse.NO_END_OF_ITS_OWN_MESSAGE]


def _check_no_end_on_every_target() -> None:
    assert len(_NO_END) == 5
    for name in _NO_END:
        codec, text, sentence, numbers, _ = REFUSED[name]
        for target in list_public_codecs():
            job = run_plan_with_checked_names(get_codec(codec), get_codec(target), text, port_rename_map={})
            assert job.status.value == "failed", (name, target)
            assert job.error == "parse failed: " + sentence.format(**numbers), (name, target)
            assert "intruder" not in (job.rendered or ""), (name, target)


def test_ios_xr_a_banner_that_may_have_no_end_reaches_no_target() -> None:
    """Read as a typed banner, the account and the lines after it up to
    the next ``!`` (or the next capital letter, or digit) were the
    banner's text: not one of them was translated, in a job that said
    nothing else of it, while the router holds them as configuration.
    Read as a text with no end, a banner typed so would have its account
    in the output.  Onto every public codec the job is refused in words,
    and writes nothing."""
    _check_no_end_on_every_target()


@pytest.mark.parametrize(("function", "old", "new", "forms", "refused"), [
    # Never asked: the text runs on to the next occurrence, as it did.
    ("_openers", "no_end = _may_have_no_end(delimiter, after)", "no_end = False", (), _NO_END),
    # Only the end line asked: a line of the delimiter alone after the
    # text ends the banner.
    ("_openers", "(text_between[0] or line[:line.index(delimiter)].strip())",
     "line[:line.index(delimiter)].strip()", (),
     ("cisco_iosxr: a banner printed with no end, its first character the comment mark",
      "cisco_iosxr: a banner opened with the comment mark alone, text under it")),
    # Every such end refused, blank lines or none before it.
    ("_openers", "(text_between[0] or line[:line.index(delimiter)].strip())", "True",
     ("a text with no end, the comment mark, a comment line under it",
      "a text with no end, the comment mark, blank lines, then a comment line",
      "a letter and its text, the end alone on the next line"), ()),
    # The text on the line that opens the banner counted as text between.
    ("_openers", "if no_end and at != number and line.strip():", "if no_end and line.strip():",
     ("a text with no end, the comment mark, a comment line under it",
      "a letter and its text, the end alone on the next line"), ()),
    # A banner that ends on the line that opens it refused too.
    ("_openers", "if no_end and at != number and (text_between", "if no_end and (text_between",
     ("the comment mark, the end on the line that opens it",), ()),
    # The comment mark not among the first characters that say so.
    ("_may_have_no_end", 'return delimiter == "!" or ', "return ", (),
     ("cisco_iosxr: a banner printed with no end, its first character the comment mark",
      "cisco_iosxr: a banner opened with the comment mark alone, text under it",
      "cisco_iosxr: a banner opened with the comment mark, its end after text")),
    # A letter alone on the line that opens the banner taken for one.
    ("_may_have_no_end", "(delimiter.isalnum() and bool(after.strip()))", "delimiter.isalnum()",
     ("a delimiter compared by its case",), ()),
    # Digits not among them.
    ("_may_have_no_end", "delimiter.isalnum()", "delimiter.isalpha()", (),
     ("cisco_iosxr: a banner printed with no end, its first character a digit",)),
], ids=[
    "never asked", "only the end line asked", "every such end refused", "the opening line counted",
    "an end on the opening line refused", "the comment mark left out", "a letter alone taken", "digits left out",
])
def test_the_no_end_checks_fail_when_the_rule_is_otherwise(
    function: str, old: str, new: str, forms: tuple[str, ...], refused: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(xr_parse, function, _with_a_defect(xr_parse, function, old, new))
    assert forms or refused
    for name in forms:
        with pytest.raises((AssertionError, ParseError)):
            _check_form("cisco_iosxr", name)
    for name in refused:
        with pytest.raises((AssertionError, pytest.fail.Exception)):
            _check_refused(name)
    if function == "_openers" and new == "no_end = False":
        with pytest.raises(AssertionError):
            _check_no_end_on_every_target()


def test_the_macro_check_fails_when_an_at_sign_anywhere_ends_a_macro(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ios_parse, "_is_the_macros_end", lambda text, number: "@" in text)
    with pytest.raises(AssertionError):
        _check_form("cisco_iosxe_cli", "a macro whose lines hold an @")


@pytest.mark.parametrize("defect", [
    lambda text, number: text.strip() == "end-job",
    lambda text, number: text.startswith("end-job"),
], ids=["indented", "a longer word"])
def test_the_job_check_fails_when_end_job_ends_a_job_otherwise(
    defect: Callable[[str, int], bool], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(nxos_parse, "_is_the_jobs_end", defect)
    with pytest.raises(AssertionError):
        _check_form("cisco_nxos", "a scheduler job whose lines hold end-job otherwise")


def test_the_column_0_checks_fail_when_a_line_message_opens_only_indented(monkeypatch: pytest.MonkeyPatch) -> None:
    pattern = ios_parse._OPENS_A_DELIMITED_BODY_RE
    old = r"|[ \t]*(?:vacant-message"
    assert pattern.pattern.count(old) == 1
    monkeypatch.setattr(ios_parse, "_OPENS_A_DELIMITED_BODY_RE", re.compile(
        pattern.pattern.replace(old, r"|[ \t]+(?:vacant-message"), pattern.flags,
    ))
    for name in ("a line's vacant and refuse messages, in column 0", "a web authentication banner, in column 0"):
        with pytest.raises(AssertionError):
            _check_form("cisco_iosxe_cli", name)


def test_the_busy_message_check_fails_when_it_opens_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    pattern = ios_parse._OPENS_A_DELIMITED_BODY_RE
    old = r"|busy-message[ \t]+[^ \t]+[ \t]+"
    assert pattern.pattern.count(old) == 1
    monkeypatch.setattr(ios_parse, "_OPENS_A_DELIMITED_BODY_RE", re.compile(
        pattern.pattern.replace(old, ""), pattern.flags,
    ))
    with pytest.raises(AssertionError):
        _check_form("cisco_iosxe_cli", "a busy message")


def test_the_release_check_fails_when_the_opening_line_is_left_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    """A line that opens a body and goes on with its text, left for the
    readers: the release pattern reads the banner's release."""
    _scanner_by(
        monkeypatch,
        "            if not body.ended:\n                ends = body.ends\n",
        "            if not body.ended:\n                ends = body.ends\n                continue\n",
    )
    with pytest.raises(AssertionError):
        _check_the_release()


#: Per parser: the orphan check removed from its openers.
_NO_ORPHAN_CHECK = {
    "cisco_iosxe_cli": (ios_parse, "if delimiter in text:", "if False:"),
    "dell_os10": (os10_parse, "if alone in opened and alone != _COMMENT_MARK:", "if False:"),
    "aruba_aoss": (aoss_parse, "if quoted_at and '\"' in text and _quotes_in(text) % 2:", "if False:"),
}


@pytest.mark.parametrize("codec", list(_NO_ORPHAN_CHECK))
def test_the_orphan_checks_fail_when_a_text_may_hold_its_end(codec: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real end the device printed is left on a line outside every
    body; not refused, the lines between were configuration -- the
    account among them."""
    module, old, new = _NO_ORPHAN_CHECK[codec]
    monkeypatch.setattr(module, "_openers", _with_a_defect(module, "_openers", old, new))
    assert ORPHANS[codec]
    for name in ORPHANS[codec]:
        with pytest.raises(pytest.fail.Exception):
            _check_refused(name)


def test_the_indented_orphan_check_fails_when_only_column_0_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ^C the device printed follows the text's last line, which may
    be indented."""
    monkeypatch.setattr(ios_parse, "_openers", _with_a_defect(
        ios_parse, "_openers", "if delimiter in text:", "if delimiter in text and not text[:1].isspace():",
    ))
    with pytest.raises(pytest.fail.Exception):
        _check_refused("cisco_iosxe_cli: the text of a banner holds its printed end, its last line indented")


def test_the_before_any_banner_checks_fail_when_an_end_is_looked_for_everywhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What a device prints to end a banner is the end of a banner's text
    only after a banner it ends: before one, or after a banner typed
    with another delimiter, it is the configuration's."""
    monkeypatch.setattr(ios_parse, "_openers", _with_a_defect(
        ios_parse, "_openers", "for delimiter, at in opened.items():",
        "for delimiter, at in dict.fromkeys(_DEVICE_DELIMITERS, 0).items():",
    ))
    monkeypatch.setattr(aoss_parse, "_openers", _with_a_defect(
        aoss_parse, "_openers", "if quoted_at and '\"' in text", "if '\"' in text",
    ))
    with pytest.raises(ParseError):
        _check_form("cisco_iosxe_cli", "^C in a line outside a banner a device printed")
    with pytest.raises(ParseError):
        _check_form("aruba_aoss", "an odd number of quotes before any banner")


def test_the_comment_check_fails_when_a_bang_after_a_bang_banner_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os10_parse, "_openers", _with_a_defect(
        os10_parse, "_openers", "if alone in opened and alone != _COMMENT_MARK:", "if alone in opened:",
    ))
    with pytest.raises(ParseError):
        _check_form("dell_os10", "a line that is ! after a banner delimited by it")


def test_the_escape_check_fails_when_an_escaped_quote_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(aoss_parse, "_quotes_in", lambda text: text.count('"'))
    with pytest.raises(ParseError):
        _check_form("aruba_aoss", "an escaped quote in a line after a banner")


@pytest.mark.parametrize("new", [
    "caret = None", 'caret = rest[:2] if rest[:2] == "^C" else None',
], ids=["a caret alone ends it", "only a capital C is the printed form"])
def test_the_ios_xr_caret_checks_fail_when_a_caret_alone_ends_a_caret_c_banner(
    new: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read as one character, ``^C`` ends at a caret alone and the
    account after it is configuration; whether the router reads it so is
    not established, and the line is refused."""
    old = 'caret = rest[:2] if rest[:2] in ("^C", "^c") else None'
    monkeypatch.setattr(xr_parse, "_openers", _with_a_defect(xr_parse, "_openers", old, new))
    names = [name for name, (_, _, sentence, _, _) in REFUSED.items() if sentence is xr_parse.CARET_MESSAGE]
    assert len(names) == 2
    with pytest.raises(pytest.fail.Exception):
        for name in names:
            _check_refused(name)


def test_the_ios_xr_caret_check_fails_when_both_readings_ending_on_one_line_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Where the two readings end the banner on the same line, nothing is
    in doubt, and nothing is refused."""
    monkeypatch.setattr(xr_parse, "_openers", _with_a_defect(
        xr_parse, "_openers", "if caret and caret not in line:", "if caret and line.count('^') != line.count(caret):",
    ))
    for name in ("^C, a caret alone and the end on one line", "^C on one line, a caret alone before its end"):
        with pytest.raises(ParseError):
            _check_form("cisco_iosxr", name)


def test_the_ios_xr_one_line_check_fails_when_the_opening_line_ends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(xr_parse, "_openers", _with_a_defect(
        xr_parse, "_openers", "ended=_end_in(after, number)", "ended=False",
    ))
    # (Two banners ``cc`` hide it: the first, left open, ends at the second.)
    for name in ("a banner on one line, spaces after its end", "a banner on one line, text after its end"):
        with pytest.raises((AssertionError, ParseError)):
            _check_form("cisco_iosxr", name)


def test_the_ios_xr_checks_fail_when_a_banner_xr_does_not_print_opens_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(xr_parse, "_NAMES_A_BANNER_RE", re.compile(r"(?!)"))
    names = [name for name, (_, _, sentence, _, _) in REFUSED.items() if sentence is xr_parse.UNKNOWN_BANNER_MESSAGE]
    assert len(names) == 4
    for name in names:
        with pytest.raises(pytest.fail.Exception):
            _check_refused(name)


def test_the_ios_xr_case_check_fails_when_a_delimiter_is_compared_without_its_case(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(xr_parse, "_openers", _with_a_defect(
        xr_parse, "_openers", "if delimiter not in line:", "if delimiter.lower() not in line.lower():",
    ))
    with pytest.raises(AssertionError):
        _check_form("cisco_iosxr", "a delimiter compared by its case")


@pytest.mark.parametrize(("old", "new"), [
    ("span[2] = at", "pass"),
    ("lines[what] = lines.get(what, 0) + end - start + 1", "lines[what] = end - start + 1"),
    ("first.setdefault(what, start)", "first[what] = start"),
], ids=["no line counted", "the last banner of a kind only", "the last first line"])
def test_the_ios_xr_row_checks_fail_when_lines_are_miscounted(
    old: str, new: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    function = "_openers" if old == "span[2] = at" else "banner_rows"
    monkeypatch.setattr(xr_parse, function, _with_a_defect(xr_parse, function, old, new))
    with pytest.raises(AssertionError):
        _check_xr_rows()


def test_the_line_end_checks_fail_when_any_line_end_is_taken(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_scanner, "_ends_as_a_device_ends", lambda *args: None)
    monkeypatch.setattr(eos_parse, "_ends_as_the_switch_ends", lambda line, number: None)
    for codec, place, name in LINE_END_IDS:
        with pytest.raises((AssertionError, pytest.fail.Exception)):
            _check_line_end(codec, place, name)
