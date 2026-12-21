"""A VyOS output puts a comment only where VyOS's loader takes one.

vyos1x-config, the library VyOS reads a config with, makes a token of a
``/* */`` comment (``vyos1x_lexer.mll``: the comment is returned as a
``COMMENT``, not skipped), and its grammar (``vyos1x_parser.mly``) takes
a comment only as the start of a node, a tag node or a leaf.  A comment
before a closing brace, or with nothing after it, is a syntax error, and
the whole config does not load.  The ``//`` lines of the trailer are no
comments to that lexer (it has no rule for them): VyOS takes them off
before it parses, so a comment before them stands at the end.

Up to 0.8.2 the renderer wrote what it left out where it would have
been -- a local user, an SNMPv3 user, a second route by one next hop --
and where nothing followed in the block, the comment was the last line
before its ``}``: nearly half the outputs of the committed inputs onto
VyOS did not load, each in a job that was ``partial`` for the thing the
comment said, when only that thing was meant to be missing.  The parser
here skips a comment wherever it is, so a round trip did not see it.

Read here, as TEXT by a reader of this module's own: every committed
input onto VyOS, and a tree that leaves out each kind of user; the pass
that moves a comment, by itself; and each of those with the pass taken
out, which the reader has to refuse.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalLocalUser,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import render as vyos_render
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

_QUOTED = re.compile(r'"[^"]*"')


def _comments_the_grammar_refuses(text: str) -> list[int]:
    """The line numbers of the comments vyos1x's grammar does not take.

    A comment is a line that begins ``/*``; it has to be followed, past
    blank lines and other comments, by a node -- a line that is not
    ``}`` -- and not by the end of the text.  The ``//`` lines are taken
    off first, as VyOS takes them off.  A comment after a node on the
    node's own line (outside a quoted value) is refused as well: the
    lexer's comment swallows the newline that ends the leaf.
    """
    kept = [
        (number, line.strip())
        for number, line in enumerate(text.splitlines(), 1)
        if not line.strip().startswith("//")
    ]
    refused: list[int] = []
    for index, (number, line) in enumerate(kept):
        if not line.startswith("/*"):
            if "/*" in _QUOTED.sub("", line):
                refused.append(number)
            continue
        after = next(
            (t for _, t in kept[index + 1:] if t and not t.startswith("/*")),
            "",
        )
        if after in ("", "}"):
            refused.append(number)
    return refused


def _comments(text: str) -> list[str]:
    return sorted(
        line.strip() for line in text.splitlines()
        if line.strip().startswith("/*")
    )


def _as_written_up_to_0_8_1(lines: list[str]) -> list[str]:
    return lines


#: A user VyOS takes, then one left out for each reason the renderer
#: has, the last by name the last of ``login``.
_USERS = CanonicalIntent(
    hostname="r1",
    source_vendor="cisco_iosxe_cli",
    local_users=[
        CanonicalLocalUser(name="admin", privilege_level=15, hashed_password="$6$fakesalt$fakehash"),
        CanonicalLocalUser(name="nohash", privilege_level=15),
        CanonicalLocalUser(name="typeseven", privilege_level=15, hashed_password="7 0822455D0A16"),
        CanonicalLocalUser(name="viewer", privilege_level=1, hashed_password="$6$fakesalt$fakehash"),
        CanonicalLocalUser(name="zz two words", privilege_level=15, hashed_password="$6$fakesalt$fakehash"),
    ],
)


class TestThePass:
    """The pass by itself, on lines typed here."""

    def test_a_comment_before_a_closing_brace_goes_before_its_block(self) -> None:
        lines = ["system {", "    login {", "        user a {", "        }",
                 "        /* user b -- left out */", "    }", "}"]
        assert vyos_render._comments_before_a_node(lines) == [
            "system {", "    /* user b -- left out */", "    login {",
            "        user a {", "        }", "    }", "}",
        ]

    def test_a_block_left_empty_keeps_its_braces(self) -> None:
        lines = ["system {", "    host-name r1", "    login {",
                 "        /* user b -- left out */", "    }", "}"]
        assert vyos_render._comments_before_a_node(lines) == [
            "system {", "    host-name r1", "    /* user b -- left out */",
            "    login {", "    }", "}",
        ]

    def test_comments_keep_their_order(self) -> None:
        lines = ["a {", "    /* one */", "    /* two */", "}"]
        assert vyos_render._comments_before_a_node(lines) == [
            "/* one */", "/* two */", "a {", "}",
        ]

    def test_a_comment_a_node_follows_stays(self) -> None:
        lines = ["a {", "    /* one */", "", "    b 1", "}"]
        assert vyos_render._comments_before_a_node(lines) == lines

    def test_a_comment_at_the_end_goes_before_the_last_node_at_the_top(self) -> None:
        lines = ["a {", "}", "b {", "    c 1", "}", "/* left out */",
                 "// vyos-config-version: x"]
        assert vyos_render._comments_before_a_node(lines) == [
            "a {", "}", "/* left out */", "b {", "    c 1", "}",
            "// vyos-config-version: x",
        ]

    def test_a_comment_moved_twice_lands_before_its_block_each_time(self) -> None:
        lines = ["a {", "    b {", "        /* one */", "    }", "    /* two */", "}"]
        out = vyos_render._comments_before_a_node(lines)
        assert out == ["/* two */", "a {", "    /* one */", "    b {", "    }", "}"]
        assert _comments_the_grammar_refuses("\n".join(out)) == []

    def test_it_only_moves_lines(self) -> None:
        lines = ["a {", "    /* one */", "    b {", "        /* two */", "    }", "}",
                 "c 1", "/* three */"]
        out = vyos_render._comments_before_a_node(lines)
        assert sorted(x.strip() for x in out) == sorted(x.strip() for x in lines)


class TestUsersLeftOut:
    def _out(self) -> str:
        return get_codec("vyos").render(_USERS.model_copy(deep=True))

    def test_no_comment_is_where_the_grammar_takes_none(self) -> None:
        assert _comments_the_grammar_refuses(self._out()) == []

    def test_each_user_left_out_is_still_said(self) -> None:
        said = " ".join(_comments(self._out()))
        for name in ("nohash", "typeseven", "viewer", "zz two words"):
            assert name in said, name

    def test_the_user_kept_reads_back(self) -> None:
        tree = get_codec("vyos").parse(self._out())
        assert [u.name for u in tree.local_users] == ["admin"]

    def test_the_reader_refuses_the_output_of_0_8_1(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(vyos_render, "_comments_before_a_node", _as_written_up_to_0_8_1)
        out = self._out()
        assert _comments_the_grammar_refuses(out) != []
        # The pass moves lines; it writes none and loses none.
        monkeypatch.undo()
        assert _comments(self._out()) == _comments(out)


class TestEveryCommittedInputOntoVyos:
    def test_no_comment_is_where_the_grammar_takes_none(self) -> None:
        seen = 0
        for codec, name, path in CAPTURES:
            text = path.read_text(encoding="utf-8", errors="replace")
            job = run_plan_with_checked_names(get_codec(codec), get_codec("vyos"), text, {})
            out = job.rendered or ""
            assert _comments_the_grammar_refuses(out) == [], name
            seen += len(_comments(out))
        # The committed inputs write comments onto VyOS: the check reads some.
        assert seen > 0

    def test_the_reader_refuses_an_output_of_0_8_1(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(vyos_render, "_comments_before_a_node", _as_written_up_to_0_8_1)
        for codec, _, path in CAPTURES:
            text = path.read_text(encoding="utf-8", errors="replace")
            job = run_plan_with_checked_names(get_codec(codec), get_codec("vyos"), text, {})
            if _comments_the_grammar_refuses(job.rendered or ""):
                return
        pytest.fail("no committed input onto VyOS put a comment before a closing brace")


class TestTheReader:
    """The reader is handed each shape it is for."""

    @pytest.mark.parametrize("text", [
        "a {\n    /* x */\n}\n",
        "a {\n}\n/* x */\n",
        "a {\n}\n/* x */\n// vyos-config-version: y\n",
        "a {\n    b 1 /* x */\n}\n",
    ], ids=["before-a-brace", "at-the-end", "before-the-trailer", "after-a-leaf"])
    def test_it_refuses(self, text: str) -> None:
        assert _comments_the_grammar_refuses(text) != []

    @pytest.mark.parametrize("text", [
        "/* x */\na {\n}\n",
        "a {\n    /* x */\n    /* y */\n\n    b 1\n}\n",
        'a {\n    description "not /* a comment"\n}\n',
    ], ids=["before-a-block", "before-a-leaf", "in-a-quoted-value"])
    def test_it_takes(self, text: str) -> None:
        assert _comments_the_grammar_refuses(text) == []
