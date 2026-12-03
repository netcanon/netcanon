"""
Unit tests for :mod:`netcanon.migration.canonical.snmp_names`.

Layer A tests — transform-level correctness on synthetic
:class:`CanonicalIntent` trees, no I/O, no codec-specific behaviour.
Mirrors the structural shape of test_local_user_names.py /
test_vlan_names.py.

``CanonicalIntent.snmp`` holds one :class:`CanonicalSNMP` whose
``communities`` is a list, each record a string and its access.  The
rename touches the string only, so what a community allows goes with
it; an entry that would give two communities one string is not
applied, since the two may differ in what they allow.
"""

from __future__ import annotations

import time

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
)
from netcanon.migration.canonical.snmp_names import (
    SnmpRenameResult,
    build_snmp_community_rename_transform,
    translate_snmp_community,
)

pytestmark = pytest.mark.unit


def _tree_with_snmp(
    *communities: str | tuple[str, bool],
    location: str = "",
    contact: str = "",
    trap_hosts: list[str] | None = None,
) -> CanonicalIntent:
    """A tree whose SNMP block holds *communities* — a string is a
    read-only community, ``(string, True)`` a read-write one."""
    records = [
        CanonicalSNMPCommunity(community=c)
        if isinstance(c, str)
        else CanonicalSNMPCommunity(community=c[0], read_write=c[1])
        for c in communities
    ]
    return CanonicalIntent(
        snmp=CanonicalSNMP(
            communities=records,
            location=location,
            contact=contact,
            trap_hosts=list(trap_hosts or []),
        ),
    )


def _strings(intent: CanonicalIntent) -> list[str]:
    return [c.community for c in intent.snmp.communities]


def _tree_without_snmp() -> CanonicalIntent:
    """Canonical tree with snmp=None — the source had no SNMP
    block."""
    return CanonicalIntent()


# ---------------------------------------------------------------------------
# Identity / no-op semantics — parity with the list-oriented orchestrators
# ---------------------------------------------------------------------------


class TestIdentityAndNoOps:
    def test_empty_map_is_noop(self):
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(intent, rename_map={})
        assert result.applied == {}
        assert result.dropped == []
        assert _strings(intent) == ["public"]

    def test_none_map_is_noop(self):
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(intent, rename_map=None)
        assert result == SnmpRenameResult()
        assert _strings(intent) == ["public"]

    def test_non_canonical_input_returns_empty_result(self):
        """Mock adapters produce plain dicts; defensive guard prevents
        crashes when the transform is wired into a mock-codec smoke
        test."""
        result = translate_snmp_community(
            {"not": "canonical"},  # type: ignore[arg-type]
            rename_map={"public": "monitoring-ro"},
        )
        assert result == SnmpRenameResult()


# ---------------------------------------------------------------------------
# Rename — the dominant operator use case
# ---------------------------------------------------------------------------


class TestSimpleRename:
    def test_single_rename(self):
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(
            intent, rename_map={"public": "monitoring-ro"},
        )
        assert result.applied == {"public": "monitoring-ro"}
        assert result.dropped == []
        assert result.warnings == []
        assert _strings(intent) == ["monitoring-ro"]

    def test_rename_preserves_other_snmp_fields(self):
        """Location / contact / trap_hosts pass through untouched — the
        orchestrator's scope is the community strings only."""
        intent = _tree_with_snmp(
            "public",
            location="Building 2",
            contact="netops@example.com",
            trap_hosts=["10.0.0.5", "10.0.0.6"],
        )
        translate_snmp_community(
            intent, rename_map={"public": "monitoring-ro"},
        )
        assert _strings(intent) == ["monitoring-ro"]
        assert intent.snmp.location == "Building 2"
        assert intent.snmp.contact == "netops@example.com"
        assert [h.address for h in intent.snmp.trap_hosts] == ["10.0.0.5", "10.0.0.6"]

    def test_rename_to_same_value_is_noop(self):
        intent = _tree_with_snmp("public")
        translate_snmp_community(intent, rename_map={"public": "public"})
        assert _strings(intent) == ["public"]

    def test_each_community_is_renamed_in_its_place(self):
        intent = _tree_with_snmp("public", ("private", True), "ops")
        result = translate_snmp_community(
            intent, rename_map={"private": "rw-new", "ops": "ops-new"},
        )
        assert result.applied == {"private": "rw-new", "ops": "ops-new"}
        assert _strings(intent) == ["public", "rw-new", "ops-new"]

    def test_what_a_community_allows_goes_with_its_string(self):
        intent = _tree_with_snmp("public", ("private", True))
        translate_snmp_community(intent, rename_map={"private": "rw-new"})
        assert [(c.community, c.read_write) for c in intent.snmp.communities] == [
            ("public", False), ("rw-new", True),
        ]

    def test_two_communities_can_trade_strings(self):
        """Every entry is applied at once, so a swap is no collision."""
        intent = _tree_with_snmp("a", ("b", True))
        result = translate_snmp_community(intent, rename_map={"a": "b", "b": "a"})
        assert result.warnings == []
        assert [(c.community, c.read_write) for c in intent.snmp.communities] == [
            ("b", False), ("a", True),
        ]


# ---------------------------------------------------------------------------
# Collisions — two communities on one string
# ---------------------------------------------------------------------------


class TestCollisions:
    def test_a_rename_onto_a_community_left_as_it_is_is_skipped(self):
        """``private`` (read-write) renamed onto ``public`` (read-only)
        would give the device one string with two accesses."""
        intent = _tree_with_snmp("public", ("private", True))
        result = translate_snmp_community(intent, rename_map={"private": "public"})
        assert result.applied == {}
        assert _strings(intent) == ["public", "private"]
        assert len(result.warnings) == 1
        assert "would give two communities one string" in result.warnings[0]

    def test_two_renames_onto_one_string_are_both_skipped(self):
        intent = _tree_with_snmp("a", "b", "c")
        result = translate_snmp_community(
            intent, rename_map={"a": "x", "b": "x", "c": "y"},
        )
        assert result.applied == {"c": "y"}
        assert _strings(intent) == ["a", "b", "y"]
        assert sum("would give two communities one string" in w for w in result.warnings) == 2

    def test_a_rename_onto_a_dropped_community_is_no_collision(self):
        intent = _tree_with_snmp("public", ("private", True))
        result = translate_snmp_community(
            intent, rename_map={"public": None, "private": "public"},
        )
        assert result.warnings == []
        assert result.dropped == ["public"]
        assert [(c.community, c.read_write) for c in intent.snmp.communities] == [
            ("public", True),
        ]

    def test_a_collision_warning_quotes_only_the_operators_entry(self):
        """The entry is the operator's own text; a community left as it
        is is a secret of the source and is not quoted."""
        intent = _tree_with_snmp("S3CRET-ONE", "S3CRET-TWO")
        result = translate_snmp_community(
            intent, rename_map={"S3CRET-TWO": "S3CRET-ONE"},
        )
        assert len(result.warnings) == 1
        assert result.warnings[0].count("S3CRET-ONE") == 1  # the target typed

    def test_an_entry_set_aside_can_set_aside_the_next(self):
        """``a`` onto ``b`` and ``b`` onto ``c``, with ``c`` left as it
        is: ``b`` is set aside first, and then ``b`` is ``b`` again, so
        ``a`` onto it is set aside too."""
        intent = _tree_with_snmp("a", "b", "c")
        result = translate_snmp_community(
            intent, rename_map={"a": "b", "b": "c"},
        )
        assert result.applied == {}
        assert _strings(intent) == ["a", "b", "c"]
        assert sum("would give two communities one string" in w for w in result.warnings) == 2

    def test_a_chain_over_many_communities_costs_one_pass(self):
        """Each community moved onto the next, the last left as it is:
        every entry is set aside, one after another.  Setting them aside
        a round at a time read every community again for each, which is
        the square of a count a pasted config decides."""
        n = 20_000
        names = [f"c{i}" for i in range(n)]
        intent = _tree_with_snmp(*names)
        started = time.perf_counter()
        result = translate_snmp_community(
            intent, rename_map={names[i]: names[i + 1] for i in range(n - 1)},
        )
        assert time.perf_counter() - started < 2.0
        assert result.applied == {}
        assert _strings(intent) == names
        assert len(result.warnings) == n - 1


# ---------------------------------------------------------------------------
# Drop / clear semantics
# ---------------------------------------------------------------------------


class TestClear:
    def test_none_value_leaves_the_community_out(self):
        intent = _tree_with_snmp("public", ("private", True))
        result = translate_snmp_community(intent, rename_map={"private": None})
        assert result.applied == {}
        assert result.dropped == ["private"]
        assert _strings(intent) == ["public"]

    def test_clear_preserves_other_snmp_fields(self):
        intent = _tree_with_snmp(
            "public", location="HQ", contact="ops@example.com",
            trap_hosts=["10.1.1.1"],
        )
        translate_snmp_community(intent, rename_map={"public": None})
        assert intent.snmp.communities == []
        assert intent.snmp.location == "HQ"
        assert intent.snmp.contact == "ops@example.com"
        assert [h.address for h in intent.snmp.trap_hosts] == ["10.1.1.1"]

    def test_dropping_the_trap_community_says_the_hosts_move(self):
        """A trap host is sent its traps with the first community: drop
        it, and the hosts are sent them with the next."""
        intent = _tree_with_snmp("public", "ops", trap_hosts=["10.1.1.1"])
        result = translate_snmp_community(intent, rename_map={"public": None})
        assert intent.snmp.trap_community == "ops"
        assert any("trap hosts" in w for w in result.warnings)

    def test_dropping_another_community_says_nothing_of_the_hosts(self):
        intent = _tree_with_snmp("public", "ops", trap_hosts=["10.1.1.1"])
        result = translate_snmp_community(intent, rename_map={"ops": None})
        assert intent.snmp.trap_community == "public"
        assert result.warnings == []


# ---------------------------------------------------------------------------
# Edge cases — no SNMP block, no community, non-matching source
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_no_snmp_block_emits_warning_and_noops(self):
        intent = _tree_without_snmp()
        result = translate_snmp_community(
            intent, rename_map={"public": "monitoring-ro"},
        )
        assert result.applied == {}
        assert result.dropped == []
        assert len(result.warnings) == 1
        assert "no SNMP block" in result.warnings[0]
        assert intent.snmp is None

    def test_non_matching_source_emits_warning(self):
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(
            intent, rename_map={"private": "monitoring-ro"},
        )
        assert result.applied == {}
        assert result.dropped == []
        assert len(result.warnings) == 1
        assert "does not match" in result.warnings[0]
        assert _strings(intent) == ["public"]

    def test_community_value_never_appears_in_warnings(self):
        """SEC-6 (2026-07-03 review): the SNMP community is a shared secret;
        the operator-visible warnings (and the DEBUG entry log) must name the
        source rename key but NEVER echo the parsed community value."""
        intent = _tree_with_snmp("S3CRET-COMMUNITY")
        result = translate_snmp_community(
            intent, rename_map={"wrong-src": "monitoring-ro"},
        )
        assert result.warnings  # a non-match warning fired
        assert all("S3CRET-COMMUNITY" not in w for w in result.warnings)
        assert any("wrong-src" in w for w in result.warnings)  # key still named

    def test_no_community_with_override(self):
        """Source has an SNMP block with a location and no community:
        every entry warns."""
        intent = _tree_with_snmp(location="DC1")
        result = translate_snmp_community(
            intent, rename_map={"public": "monitoring-ro"},
        )
        assert result.applied == {}
        assert "does not match" in result.warnings[0]
        assert intent.snmp.location == "DC1"

    def test_entries_that_match_apply_and_the_rest_warn(self):
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(
            intent,
            rename_map={
                "stale-community": "never-mind",
                "public": "monitoring-ro",
                "another-stale": "also-skipped",
            },
        )
        assert result.applied == {"public": "monitoring-ro"}
        assert _strings(intent) == ["monitoring-ro"]
        assert sum("does not match" in w for w in result.warnings) == 2


# ---------------------------------------------------------------------------
# Input validation — empty / malformed map entries
# ---------------------------------------------------------------------------


class TestInputValidation:
    def test_empty_source_key_warns_and_skips(self):
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(intent, rename_map={"": "new"})
        assert result.applied == {}
        assert any("empty" in w for w in result.warnings)
        assert _strings(intent) == ["public"]

    def test_empty_target_value_warns_and_skips(self):
        """Empty string target (not None) is treated as malformed —
        None means "clear", but '' is an operator mistake."""
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(intent, rename_map={"public": ""})
        assert result.applied == {}
        assert result.dropped == []
        assert any("empty" in w for w in result.warnings)
        assert _strings(intent) == ["public"]

    def test_non_string_source_warns(self):
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(
            intent,
            rename_map={123: "new"},  # type: ignore[dict-item]
        )
        assert any("not a string" in w for w in result.warnings)

    def test_whitespace_only_source_warns(self):
        intent = _tree_with_snmp("public")
        result = translate_snmp_community(intent, rename_map={"   ": "new"})
        assert any("empty" in w for w in result.warnings)


# ---------------------------------------------------------------------------
# build_snmp_community_rename_transform — pipeline integration surface
# ---------------------------------------------------------------------------


class TestTransformBuilder:
    def test_returns_tuple_with_transform_and_result(self):
        transform, result = build_snmp_community_rename_transform(
            rename_map={"public": "monitoring-ro"},
        )
        assert callable(transform)
        assert isinstance(result, SnmpRenameResult)
        assert result.applied == {}

    def test_transform_applies_and_populates_result(self):
        intent = _tree_with_snmp("public")
        transform, result = build_snmp_community_rename_transform(
            rename_map={"public": "monitoring-ro"},
        )
        returned = transform(intent)
        assert returned is intent
        assert _strings(intent) == ["monitoring-ro"]
        assert result.applied == {"public": "monitoring-ro"}

    def test_transform_with_none_map_is_noop(self):
        intent = _tree_with_snmp("public")
        transform, result = build_snmp_community_rename_transform(rename_map=None)
        transform(intent)
        assert _strings(intent) == ["public"]
        assert result.applied == {}

    def test_transform_with_clear_populates_dropped(self):
        intent = _tree_with_snmp("public")
        transform, result = build_snmp_community_rename_transform(
            rename_map={"public": None},
        )
        transform(intent)
        assert intent.snmp.communities == []
        assert result.dropped == ["public"]
