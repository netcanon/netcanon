"""What a configuration group's wildcard gives, and to which names.

A group may name the objects it configures by a pattern in angle
brackets: ``set groups G interfaces <ge-*> mtu 9000``.  Juniper, "Using
Wildcards with Configuration Groups": "any term using a wildcard pattern
must be enclosed in angle brackets"; wildcard expressions "match (and
provide configuration data for) existing statements in the
configuration"; and "the first item encountered in the configuration
that matches is used".  A pattern takes ``*`` (any string of
characters), ``?`` (any single character) and a class in ``[ ]``, with
``-`` for a range and a first ``!`` to negate it.

Up to 0.8.2 the parser read the pattern as a name: ``<*>`` was an
interface called ``<*>``, written onto every target, and what the group
gave went to no port.

What is read here, and what is not established:

* A pattern is matched against the names the config states at the top
  level, under the same path, and what its statements give is given to
  each name it matches there.  A pattern that matches no such name
  gives nothing, as on the device.
* Whether the device also matches a name that only a group states is
  not established: a pattern that would match one is a row, and gives
  that name nothing.
* Every item of a level that matches a name gives it what it holds --
  a pattern, or the name written out -- and where two give one value,
  the item the group names first wins.  Juniper's example: "The
  preference value from <*a*> overrides the preference in <*b*>".  The
  parser keeps the last value it reads, so the group's statements are
  read with a later item's ahead of an earlier one's.
* A pattern this does not read is a row, and gives nothing: a class
  that is not closed, more than :data:`LONGEST` characters,
  :data:`DEEPEST` words or more into its statement, in a statement of
  more than :data:`LONGEST_GIVEN` words, or a pattern met after
  :data:`MOST_PATTERNS` others in the applied groups.  Each bound is
  far past what a written config holds; together they keep the work a
  pattern makes within a few times the config's own words.
* The whole name is matched, in its case (Juniper does not say); ``*``
  takes any character, ``/`` and ``:`` among them.
* Words that are statements of their own under a level
  (:data:`NOT_A_NAME`: ``interface-range``, ``traceoptions`` and the
  like) are not names a pattern matches.

What the patterns give is counted before it is made (``copies``): a
group of a few lines and a config of many interfaces multiply.

A group applied below the top (``set interfaces ge-0/0/1 apply-groups
G``) gives the statements it holds under that level's path, a pattern
there matching the level's own word (:class:`Levels`).  Juniper, on
applying groups: "Groups listed in nested apply-groups statements take
priority over groups in outer statements", and "Values specified at
the specific hierarchy level override values inherited from the
configuration group".  Juniper's one example of a group applied below
the top writes the level's whole path in the group (``groups one
protocols bgp group <*a*>``, applied at ``protocols bgp group abcd``):
that a group gives a level only what it holds under the level's path
is read from that example, not from a sentence.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable

from ...limits import charge, ticked

#: The longest pattern read (the brackets included): a longer one is a
#: row.
LONGEST = 64

#: How many words into a statement (after the group's name) a pattern
#: may stand: one further is a row.  Junos names an object some five
#: words in at most (``routing-instances <*> protocols bgp group <*>``).
DEEPEST = 8

#: The most words in a statement a pattern gives: each name it matches
#: is given a copy of the statement.
LONGEST_GIVEN = 64

#: The most different patterns read, in the order the applied groups
#: state them: each is matched against every name at its level.
MOST_PATTERNS = 64

#: Words that are a statement of their own at a level, never the name of
#: an object there.
NOT_A_NAME = frozenset({
    "apply-groups", "apply-groups-except", "apply-macro", "interface-range",
    "interface-set", "traceoptions",
})

#: The words of a refusal, beside the kind ``copies``.
_COPIES = "statements of a group given to each name its wildcard matches"

#: What a group applied below the top gives, in words, for a refusal.
COPIES_BELOW = "statements of a group given to each level an apply-groups below the top names"

_STAR = object()
_ONE = object()

#: The names under a path nobody states (never written to).
_NONE: dict[str, None] = {}


def is_wildcard(word: str) -> bool:
    """True for a word a group writes in angle brackets (``<ge-*>``)."""
    return len(word) > 2 and word[0] == "<" and word[-1] == ">"


class Pattern:
    """A pattern of a group, read from the word between its brackets.

    Raises:
        ValueError: A class that is not closed.
    """

    __slots__ = ("_items",)

    def __init__(self, body: str) -> None:
        items: list[object] = []
        i = 0
        while i < len(body):
            ch = body[i]
            if ch == "*":
                if not items or items[-1] is not _STAR:
                    items.append(_STAR)
                i += 1
            elif ch == "?":
                items.append(_ONE)
                i += 1
            elif ch == "[":
                i, item = _a_class(body, i + 1)
                items.append(item)
            else:
                items.append(ch)
                i += 1
        self._items = tuple(items)

    def matches(self, name: str) -> bool:
        """True when the whole of *name* is a string the pattern takes.

        Each item but ``*`` takes one character, so the last ``*`` met
        is the one place to try again from: no more than the length of
        the name times the length of the pattern.
        """
        items = self._items
        i = j = 0
        star = -1
        mark = 0
        while i < len(name):
            if j < len(items) and items[j] is _STAR:
                star, mark = j, i
                j += 1
            elif j < len(items) and _takes(items[j], name[i]):
                i += 1
                j += 1
            elif star >= 0:
                j = star + 1
                mark += 1
                i = mark
            else:
                return False
        while j < len(items) and items[j] is _STAR:
            j += 1
        return j == len(items)


def _a_class(body: str, i: int) -> tuple[int, tuple[bool, tuple[tuple[str, str], ...]]]:
    """The class that begins at *body[i]* (after its ``[``): where the
    word goes on after its ``]``, and the class as ``(negated, ranges)``.
    A ``]`` first in the class is one of its characters, as in a shell.
    """
    negated = i < len(body) and body[i] == "!"
    if negated:
        i += 1
    ranges: list[tuple[str, str]] = []
    first = True
    while i < len(body):
        ch = body[i]
        if ch == "]" and not first:
            return i + 1, (negated, tuple(ranges))
        first = False
        if i + 2 < len(body) and body[i + 1] == "-" and body[i + 2] != "]":
            ranges.append((ch, body[i + 2]))
            i += 3
        else:
            ranges.append((ch, ch))
            i += 1
    raise ValueError("a class that is not closed")


def _takes(item: object, ch: str) -> bool:
    if item is _ONE:
        return True
    if isinstance(item, str):
        return item == ch
    negated, ranges = item  # type: ignore[misc]
    return any(low <= ch <= high for low, high in ranges) != negated


def read_pattern(word: str) -> Pattern | None:
    """The pattern of the word *word* (``<...>``), or None for one this
    does not read."""
    if len(word) > LONGEST:
        return None
    try:
        return Pattern(word[1:-1])
    except ValueError:
        return None


class _Names:
    """The names a list of statements states under a path.

    The statements are put in the order of their first :data:`DEEPEST`
    words once, so that those under one path are a run of that order:
    each path asked for is read once, and the paths of one depth are
    runs that do not meet.  No index is kept for a path nobody asks
    for.
    """

    def __init__(self, statements: list[list[str]]) -> None:
        self._statements = statements
        self._order = sorted(
            range(len(statements)), key=lambda index: statements[index][:DEEPEST],
        )
        self._read: dict[tuple[str, ...], dict[str, None]] = {}

    def under(self, path: tuple[str, ...]) -> dict[str, None]:
        """The names stated right under *path*, in the order the
        statements first state them.  A word under a pattern, or one of
        :data:`NOT_A_NAME`, is no name."""
        if path in self._read:
            return self._read[path]
        k = len(path)
        statements = self._statements
        words = list(path)

        def key(index: int) -> list[str]:
            return statements[index][:k]

        first = bisect_left(self._order, words, key=key)
        last = bisect_right(self._order, words, key=key)
        found: dict[str, int] = {}
        for index in ticked(self._order[first:last]):
            tokens = statements[index]
            if len(tokens) <= k:
                continue
            name = tokens[k]
            if name in NOT_A_NAME or any(is_wildcard(word) for word in tokens[:k + 1]):
                continue
            if index < found.get(name, index + 1):
                found[name] = index
        if not found:
            # Kept for no path: a text of many paths that state
            # nothing would otherwise be an entry each.
            return _NONE
        names = dict.fromkeys(sorted(found, key=found.__getitem__))
        self._read[path] = names
        return names


#: Of a group applied below the top: the different paths with a
#: pattern in them, of one length, that are matched against a level.
#: A statement under a path past this is a row.
MOST_PATHS = 64


class Levels:
    """A group's statements by the first words of their paths, for a
    group applied below the top.

    The statements whose path begins with a level's words are looked up
    once a level: those that write the words out by a key, and those
    with a pattern among them (at most :data:`MOST_PATHS` different
    paths a length) one path at a time.  An index is made for a length
    when a level of that length first asks.
    """

    def __init__(self, statements: list[list[str]]) -> None:
        self._statements = statements
        self._at: dict[
            int,
            tuple[dict[tuple[str, ...], list[int]], list[tuple[tuple[str, ...], list[int]]]],
        ] = {}
        # The paths with a pattern already said to be a row.
        self._said: set[tuple[str, ...]] = set()

    def _index(
        self, k: int,
    ) -> tuple[
        dict[tuple[str, ...], list[int]],
        list[tuple[tuple[str, ...], list[int]]],
        list[int],
    ]:
        if k in self._at:
            literal, patterned = self._at[k]
            return literal, patterned, []
        literal: dict[tuple[str, ...], list[int]] = {}
        with_a_pattern: dict[tuple[str, ...], list[int]] = {}
        for index, tokens in enumerate(ticked(self._statements)):
            if len(tokens) <= k:
                continue
            prefix = tuple(tokens[:k])
            if any(is_wildcard(word) for word in prefix):
                with_a_pattern.setdefault(prefix, []).append(index)
            else:
                literal.setdefault(prefix, []).append(index)
        paths = list(with_a_pattern.items())
        self._at[k] = (literal, paths[:MOST_PATHS])
        return literal, paths[:MOST_PATHS], [
            index for _, indices in paths[MOST_PATHS:] for index in indices
        ]

    def under(
        self, path: tuple[str, ...], pattern_of: Callable[[str], Pattern | None],
    ) -> tuple[list[int], list[int]]:
        """The statements a level *path* is given.

        Args:
            path: The level's words, from the top.
            pattern_of: The pattern of a word, or None for one not read.

        Returns:
            ``(found, rows)``: the indices of the statements whose path
            begins with *path* -- each word written out, or a pattern
            that matches it -- in the group's order; and the indices of
            those not read (a pattern not read, or past
            :data:`MOST_PATHS`), each said once.
        """
        literal, patterned, rows = self._index(len(path))
        found = list(literal.get(path, ()))
        for prefix, indices in ticked(patterned):
            for word, name in zip(prefix, path, strict=True):
                if word == name:
                    continue
                pattern = pattern_of(word) if is_wildcard(word) else None
                if pattern is None:
                    if is_wildcard(word) and prefix not in self._said:
                        self._said.add(prefix)
                        rows.extend(indices)
                    break
                if not pattern.matches(name):
                    break
            else:
                found.extend(indices)
        found.sort()
        return found, rows


class GroupWildcards:
    """What the applied groups' patterns give, built once over the
    statements of the top level.

    Args:
        top_level: The statements of the top level, as words.
        groups: Each group's statements (after its name), as words.
        applied: The groups that are applied, in any order.
    """

    def __init__(
        self,
        top_level: list[list[str]],
        groups: dict[str, list[list[str]]],
        applied: Iterable[str],
    ) -> None:
        applied = [gname for gname in applied if gname in groups]
        # Each pattern read, the first MOST_PATTERNS of them.
        self._patterns: dict[str, Pattern | None] = {}
        for gname in applied:
            for tokens in ticked(groups[gname]):
                for word in tokens:
                    if is_wildcard(word) and word not in self._patterns:
                        self._patterns[word] = (
                            read_pattern(word) if len(self._patterns) < MOST_PATTERNS else None
                        )
        self._depths: list[int] = []
        if not self._patterns:
            return
        self._depths = sorted({
            k
            for gname in applied
            for tokens in ticked(groups[gname])
            for k, word in enumerate(tokens[:DEEPEST])
            if is_wildcard(word)
        })
        # The names stated at the top level, and by a group alone.
        self._stated = _Names(top_level)
        self._by_a_group = _Names([
            tokens for gname in applied for tokens in ticked(groups[gname])
        ])

    def __bool__(self) -> bool:
        return bool(self._patterns)

    def pattern(self, word: str) -> Pattern | None:
        """The pattern of *word*, a pattern of an applied group, or None
        for one not read."""
        return self._patterns.get(word)

    def given(
        self, gname: str, statements: list[list[str]],
        outer: list[tuple[int, ...]] | None = None,
    ) -> tuple[list[list[str]], list[tuple[str, int]]]:
        """What the group *gname* gives the config.

        Args:
            gname: The group's name.
            statements: Its statements, as words, after its name.
            outer: For a group applied below the top, the order of each
                statement's items at the levels above the one it was
                applied at, which comes first: an earlier item there
                wins whatever the items below it.

        Returns:
            ``(statements, rows)``: the group's statements with each
            pattern given to the names it matches, in order; and a row
            ``(label, index of the statement)`` for each pattern that is
            not read, or would match a name only a group states.

        Raises:
            LimitExceeded: What the patterns give passes the limit on
                ``copies``.
        """
        at_all = [
            [k for k, word in enumerate(tokens) if is_wildcard(word)]
            for tokens in ticked(statements)
        ]
        if not any(at_all):
            if outer is not None:
                order = sorted(
                    enumerate(statements), key=lambda item: outer[item[0]], reverse=True,
                )
                return [tokens for _, tokens in order], []
            return statements, []
        first: list[tuple[int, ...]] = outer if outer is not None else [()] * len(statements)
        depths = self._depths
        # Each item at each written path a pattern of the group stands
        # at, to the order in which its statements first name it.  Where
        # no pattern stands, the items are names, each its own object,
        # and their order decides nothing.
        rank_at: dict[tuple[str, ...], dict[str, int]] = {
            tuple(tokens[:k]): {}
            for index, tokens in enumerate(ticked(statements))
            for k in at_all[index] if k < DEEPEST
        }
        for tokens in ticked(statements):
            for k in depths:
                if k < len(tokens):
                    items = rank_at.get(tuple(tokens[:k]))
                    if items is not None:
                        items.setdefault(tokens[k], len(items))

        def ranks(tokens: list[str]) -> tuple[int, ...]:
            return tuple(
                rank_at.get(tuple(tokens[:k]), {}).get(tokens[k], 0)
                for k in depths if k < len(tokens)
            )

        # What a pattern matches under a path, asked once: a group's
        # statements share a few patterns, and each is matched against
        # the names of a path once, not once a statement.
        matched: dict[tuple[str, tuple[str, ...]], tuple[list[str], bool]] = {}

        def matches(word: str, pattern: Pattern, under: tuple[str, ...]) -> tuple[list[str], bool]:
            key = (word, under)
            if key not in matched:
                stated = self._stated.under(under)
                by_a_group = self._by_a_group.under(under)
                if not stated and not by_a_group:
                    return [], False
                matched[key] = (
                    [name for name in ticked(stated) if pattern.matches(name)],
                    any(
                        pattern.matches(name)
                        for name in ticked(by_a_group)
                        if name not in stated
                    ),
                )
            return matched[key]

        given: list[tuple[tuple[int, ...], list[str]]] = []
        rows: list[tuple[str, int]] = []
        for index, tokens in enumerate(ticked(statements)):
            at = at_all[index]
            if not at:
                given.append((first[index] + ranks(tokens), tokens))
                continue
            current = [tokens]
            for k in at:
                word = tokens[k]
                label = f"set groups {gname} " + " ".join(tokens[:k + 1])
                pattern = self._patterns.get(word)
                if at[-1] >= DEEPEST or len(tokens) > LONGEST_GIVEN or pattern is None:
                    rows.append((label, index))
                    current = []
                    break
                chosen: list[tuple[list[str], list[str]]] = []
                for made in ticked(current):
                    names, by_a_group = matches(word, pattern, tuple(made[:k]))
                    if by_a_group:
                        rows.append((label, index))
                    if names:
                        chosen.append((made, names))
                charge("copies", sum(len(names) for _, names in chosen), label, _COPIES)
                current = [
                    [*made[:k], name, *made[k + 1:]]
                    for made, names in chosen for name in names
                ]
            order = first[index] + ranks(tokens)
            given.extend((order, made) for made in current)
        # A later item's statements ahead of an earlier one's, each
        # item's in the group's order: the first item's value is the
        # one the parser keeps.
        given.sort(key=lambda item: item[0], reverse=True)
        return [made for _, made in given], rows
