"""The contributor rules keep each Hard Rule short and its history one link away.

``AGENTS.md`` is read at the start of every session, and its Hard Rules
had grown to most of its length: each rule's statement, then the failure
that made it, what hid that failure and every corollary found since.
Each rule now keeps its statement and what checks it (``Check:``); a
rule with a history links a page under ``docs/hard-rules/``
(``History:``) that holds the rest, moved there word for word.

This module holds that shape:

* every link in ``AGENTS.md`` and in those pages resolves, to a file or
  a directory in the repository, and to a heading where it names one;
* every rule ends with a ``Check:`` (its ``History:`` aside) that names
  its tests by path or says, in these words, "no automated check" -- so
  that one search finds every rule nothing checks;
* every path a ``Check:`` names exists (one with a ``*`` matches a file);
* every page is linked from one rule, and the rule states, word for
  word, what the page's rule states;
* a rule with no page stays short, so that a history is not written
  back into the file every session reads.

Each check is handed the defect it is for, and has to find it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_AGENTS = _ROOT / "AGENTS.md"
_PAGES = _ROOT / "docs" / "hard-rules"

#: A rule with no page of its own is at most this many lines.
_SHORT = 12

#: Rules kept whole although longer, each with why: what they hold is a
#: procedure a contributor follows step by step, not a history.
_KEPT_WHOLE = {
    "push to an online / public repository": (
        "the review it asks for before a push is a list of what to look for, read at the moment of the push"
    ),
}

#: What a rule nothing checks says, word for word.
_NO_CHECK = "no automated check"

#: What checks a rule is a short list.  A ``Check:`` longer than this has
#: more of the rule after it: it was put in the middle of the rule, and
#: the rule's own text would be read as what checks it.
_CHECK_LINES = 8

_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_CODE = re.compile(r"`([^`\n]+)`")
_HISTORY = re.compile(r"History:\s*\[[^\]]*\]\((docs/hard-rules/[^)#\s]+\.md)\)")


def _words(text: str) -> str:
    return " ".join(text.split())


def _slug(heading: str) -> str:
    """The anchor GitHub and GitLab give a heading."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return text.replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    found: set[str] = set()
    fenced = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and (match := re.match(r"#{1,6}\s+(.*?)\s*$", line)):
            found.add(_slug(match[1]))
    return found


def broken_links(doc: Path, text: str) -> list[str]:
    """Each link in *text* (read as if it were *doc*) that goes nowhere."""
    problems = []
    for target in _LINK.findall(text):
        if re.match(r"[a-z][a-z0-9+.-]*:", target):
            continue
        path_part, _, anchor = target.partition("#")
        dest = (doc.parent / path_part).resolve() if path_part else doc
        if dest != _ROOT and _ROOT not in dest.parents:
            problems.append(f"{target}: outside the repository")
        elif not dest.exists():
            problems.append(f"{target}: no such file or directory")
        elif anchor and dest.suffix != ".md":
            problems.append(f"{target}: a heading in a file that is not Markdown")
        elif anchor and anchor not in _anchors(dest):
            problems.append(f"{target}: no such heading")
    return problems


def rules(text: str) -> list[str]:
    """The Hard Rules of *text*, one string each, as written."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("## Hard Rules"))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("## "))
    section = lines[start:end]
    starts = [i for i, line in enumerate(section) if line.startswith("- **Never**")]
    found = []
    for a, b in zip(starts, [*starts[1:], len(section)]):
        body = section[a:b]
        while body and body[-1].strip() in ("", "---"):
            body.pop()
        found.append("\n".join(body))
    return found


def history(rule: str) -> str | None:
    match = _HISTORY.search(rule)
    return match[1] if match else None


def check_text(rule: str) -> str | None:
    """What the rule's ``Check:`` says, up to its ``History:``."""
    match = re.search(r"\bCheck:(.*?)(?:\bHistory:|\Z)", rule, re.S)
    return match[1] if match else None


def checked_paths(rule: str) -> list[str]:
    text = check_text(rule)
    return [code for code in _CODE.findall(text) if "/" in code] if text else []


def says_what_checks_it(rule: str) -> bool:
    """The rule has one ``Check:``, at its end, and it names a path or
    says that nothing checks the rule, in the words of ``_NO_CHECK``."""
    text = check_text(rule)
    if text is None or rule.count("Check:") != 1:
        return False
    if text.strip().count("\n") + 1 > _CHECK_LINES:
        return False
    return bool(checked_paths(rule)) or _NO_CHECK in _words(text)


def missing_paths(paths: list[str]) -> list[str]:
    return [p for p in paths if not (list(_ROOT.glob(p)) if "*" in p else (_ROOT / p).exists())]


def states_what_its_page_states(rule: str, page: str) -> bool:
    """The rule's statement (all it says before ``Check:``) begins the
    rule the page holds, word for word."""
    statement = _words(rule.split("Check:", 1)[0])
    return "- **Never**" in page and _words(page[page.index("- **Never**") :]).startswith(statement)


def too_long(rule: str) -> bool:
    return history(rule) is None and rule.count("\n") + 1 > _SHORT


_TEXT = _AGENTS.read_text(encoding="utf-8")
_RULES = rules(_TEXT)
_PAGE_FILES = sorted(p for p in _PAGES.glob("*.md") if p.name != "README.md")


def _rule_id(rule: str) -> str:
    return _words(rule)[len("- **Never** ") :][:48]


def _doc_id(path: Path) -> str:
    return path.relative_to(_ROOT).as_posix()


def _kept_whole(rule: str) -> bool:
    return any(key in _words(rule) for key in _KEPT_WHOLE)


class TestEveryLink:
    @pytest.mark.parametrize("doc", [_AGENTS, _PAGES / "README.md", *_PAGE_FILES], ids=_doc_id)
    def test_it_resolves(self, doc: Path) -> None:
        assert broken_links(doc, doc.read_text(encoding="utf-8")) == []

    def test_each_page_is_linked_from_one_rule_and_nothing_else_is_there(self) -> None:
        linked = [history(rule) for rule in _RULES if history(rule)]
        assert len(linked) == len(set(linked)), "two rules link one page"
        assert sorted(linked) == [_doc_id(p) for p in _PAGE_FILES]


class TestEveryRule:
    def test_the_section_is_read_whole(self) -> None:
        assert len(_RULES) == len(re.findall(r"^- \*\*Never\*\*", _TEXT, re.M))
        assert len(_RULES) > 30 and len(_PAGE_FILES) > 20

    @pytest.mark.parametrize("rule", _RULES, ids=_rule_id)
    def test_it_says_what_checks_it(self, rule: str) -> None:
        assert says_what_checks_it(rule), (
            f'a Hard Rule ends with a `Check:` that names its tests by path or says "{_NO_CHECK}"'
        )

    @pytest.mark.parametrize("rule", _RULES, ids=_rule_id)
    def test_what_checks_it_exists(self, rule: str) -> None:
        assert missing_paths(checked_paths(rule)) == []

    @pytest.mark.parametrize("rule", [r for r in _RULES if history(r)], ids=_rule_id)
    def test_a_rule_with_a_page_says_what_checks_it_and_what_the_page_states(self, rule: str) -> None:
        assert checked_paths(rule), "a rule with a page names what checks it, by path"
        page = (_ROOT / history(rule)).read_text(encoding="utf-8")
        assert states_what_its_page_states(rule, page)

    @pytest.mark.parametrize("rule", [r for r in _RULES if not _kept_whole(r)], ids=_rule_id)
    def test_a_rule_with_no_page_is_short(self, rule: str) -> None:
        assert not too_long(rule), (
            f"a Hard Rule with no page is at most {_SHORT} lines: put its history on a page under "
            "docs/hard-rules/ and link it (the doc-sync row \"A new hard rule\")"
        )

    def test_each_rule_kept_whole_is_there_once(self) -> None:
        for key in _KEPT_WHOLE:
            assert sum(key in _words(rule) for rule in _RULES) == 1, key


class TestEachCheckFindsItsDefect:
    _DOC = _PAGES / "a-page.md"

    def test_a_link_to_nothing(self) -> None:
        assert broken_links(self._DOC, "[a](no-such-page.md)") == ["no-such-page.md: no such file or directory"]

    def test_a_heading_that_is_not_there(self) -> None:
        assert broken_links(self._DOC, "[a](../../AGENTS.md#hard-rules-never-break)") == []
        assert broken_links(self._DOC, "[a](../../AGENTS.md#hard-rules-sometimes-break)") == [
            "../../AGENTS.md#hard-rules-sometimes-break: no such heading"
        ]

    def test_a_link_out_of_the_repository(self) -> None:
        found = broken_links(self._DOC, "[a](../../../elsewhere.md)")
        assert found == ["../../../elsewhere.md: outside the repository"]

    def test_a_path_a_check_names_that_is_not_there(self) -> None:
        absent = ["tests/unit/test_no_such_thing.py", "tests/unit/test_*_no_such.py"]
        rule = "- **Never** x.\n  Check: `tests/unit/test_ruff_pin_is_exact.py`, " + ", ".join(f"`{p}`" for p in absent)
        assert missing_paths(checked_paths(rule)) == absent

    def test_a_rule_that_does_not_say_what_checks_it(self) -> None:
        assert says_what_checks_it("- **Never** x.\n  Check: `tests/unit/test_ruff_pin_is_exact.py`.")
        assert says_what_checks_it(f"- **Never** x.\n  Check: {_NO_CHECK}; nothing can.")
        assert says_what_checks_it("- **Never** x.\n  Check: for the rest there is no automated\n  check.")
        assert says_what_checks_it("- **Never** x.\n  Check: `a/b`.\n  History: [p](docs/hard-rules/p.md).")
        assert not says_what_checks_it("- **Never** x.")
        assert not says_what_checks_it("- **Never** x.\n  Check: not checked automatically.")
        assert not says_what_checks_it("- **Never** x.\n  Check: `a/b`.\n  Check: `c/d`.")

    def test_a_check_in_the_middle_of_a_rule(self) -> None:
        rest = "\n".join(["  more of the rule."] * _CHECK_LINES)
        assert says_what_checks_it(f"- **Never** x.\n{rest}\n  Check: {_NO_CHECK}.")
        assert not says_what_checks_it(f"- **Never** x.\n  Check: {_NO_CHECK}.\n{rest}")

    def test_a_statement_its_page_does_not_hold(self) -> None:
        page = "# t\n\n- **Never** do one thing.  Because.\n"
        assert states_what_its_page_states("- **Never** do one\n  thing.\n  Check: `a/b`.", page)
        assert not states_what_its_page_states("- **Never** do another thing.\n  Check: `a/b`.", page)

    def test_a_long_rule_with_no_page(self) -> None:
        long_rule = "\n".join(["- **Never** x."] + ["  more."] * _SHORT)
        assert too_long(long_rule)
        assert not too_long(long_rule + "\n  History: [p](docs/hard-rules/p.md).")

    def test_the_reader_of_rules_finds_each(self) -> None:
        text = "## Hard Rules (Never Break)\n\n- **Never** a.\n  b.\n- **Never** c.\n\n---\n\n## Next\n"
        assert rules(text) == ["- **Never** a.\n  b.", "- **Never** c."]
