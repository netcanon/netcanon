"""A DHCP pool that hands out more than one run of addresses.

A pool can hand out several runs: an IOS-XE pool with an exclusion in
the middle of its network, Junos and FortiOS pools of several ranges,
a RouterOS ``ranges=`` of several, an EOS subnet or an AOS-S pool of
several ``range`` lines.  The tree held one run of a pool
(``start_ip``-``end_ip``), so each of those parsers kept one -- the
largest, or the first -- and said the others in a row of what was not
translated, in a job that said ``completed``: the target handed out
fewer addresses than the source.

The tree holds the others now (``CanonicalDHCPPool.more_ranges``),
beside the largest, which stays the pool's own range so that a target
that takes one run is given the largest.  A pool that holds them is
walked as ``/dhcp-servers/pool/more-ranges``, and every codec that
writes one run of a pool, or none, declares that path unsupported, so
that a job with such a pool is held (``partial``) rather than said to
be complete.

This module holds that in place while each codec is taught to read and
write every run, one change at a time: :data:`WRITES_EVERY_RUN` names
the codecs that do, and is compared for EQUALITY with what each codec's
matrix says, so a codec that starts to write every run fails here until
it is named, and one that declares nothing (and so is ``supported`` by
the default of an exact-string match) fails as well.
"""

from __future__ import annotations

import pytest

import netcanon.migration  # noqa: F401  (side effect: the codec registry)
from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalDHCPRange,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.canonical.xpath_walker import _walk_canonical
from netcanon.migration.codecs._dhcp_pools import MORE_RANGES, MORE_RANGES_NOT_WRITTEN
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_validate import validate_against
from netcanon.tools.sanitize import sanitize_intent

pytestmark = pytest.mark.unit

#: The public codecs that read and write every run of a pool.  None yet:
#: each is added by the change that teaches it.
WRITES_EVERY_RUN: frozenset[str] = frozenset()

#: The public codecs that write a DHCP pool at all, with one run of it.
#: The others write no pool, and declare every field of one unsupported.
WRITES_ONE_RUN: frozenset[str] = frozenset({
    "arista_eos", "aruba_aoss", "cisco_iosxe_cli", "fortigate_cli",
    "juniper_junos", "mikrotik_routeros", "opnsense",
})


def _pool(**kw) -> CanonicalDHCPPool:
    """A pool of 10.7.7.0/24 that hands out two runs: .100-.199, its
    largest, and .10-.49 beside it."""
    base = {
        "network": "10.7.7.0/24", "interface": "Ethernet1",
        "start_ip": "10.7.7.100", "end_ip": "10.7.7.199", "gateway": "10.7.7.1",
        "more_ranges": [CanonicalDHCPRange(start_ip="10.7.7.10", end_ip="10.7.7.49")],
    }
    base.update(kw)
    return CanonicalDHCPPool(**base)


def _tree(pool: CanonicalDHCPPool) -> CanonicalIntent:
    return CanonicalIntent(
        hostname="r1",
        interfaces=[CanonicalInterface(
            name="Ethernet1",
            ipv4_addresses=[CanonicalIPv4Address(ip="10.7.7.1", prefix_length=24)],
        )],
        dhcp_servers=[pool],
    )


def _validated(tree: CanonicalIntent, name: str):
    """The validation report of *tree* onto the codec *name*.  The
    report walks a canonical tree only through a source codec, as the
    pipeline gives it one."""
    return validate_against(tree, get_codec(name), source=get_codec("arista_eos"))


class TestTheField:
    def test_a_pool_states_no_other_run_unless_told(self):
        assert CanonicalDHCPPool().more_ranges == []
        assert CanonicalDHCPRange().start_ip == "" and CanonicalDHCPRange().end_ip == ""

    def test_a_tree_of_one_run_dumps_as_before(self):
        # A field at its default is left out of a dump that leaves out
        # defaults, so the pins of every committed input's tree hold.
        dumped = _tree(_pool(more_ranges=[])).model_dump(exclude_defaults=True)
        assert "more_ranges" not in dumped["dhcp_servers"][0]


class TestTheWalk:
    def test_a_pool_of_several_runs_is_walked_as_such(self):
        assert MORE_RANGES in set(_walk_canonical(_tree(_pool())))

    def test_a_pool_of_one_run_is_not(self):
        paths = set(_walk_canonical(_tree(_pool(more_ranges=[]))))
        assert "/dhcp-servers/pool/range" in paths
        assert MORE_RANGES not in paths

    def test_the_walker_and_the_codecs_name_one_path(self):
        walked = set(_walk_canonical(_tree(_pool())))
        assert {MORE_RANGES, "/dhcp-servers/pool/more-ranges"} <= walked


class TestEveryCodecSaysWhatItWrites:
    def test_the_rosters_name_public_codecs(self):
        public = set(list_public_codecs())
        assert public >= WRITES_ONE_RUN
        assert WRITES_ONE_RUN >= WRITES_EVERY_RUN

    def test_each_public_codec_is_supported_exactly_where_it_writes_every_run(self):
        measured = {
            name for name in list_public_codecs()
            if get_codec(name).capabilities.classify(MORE_RANGES) == "supported"
        }
        assert measured == WRITES_EVERY_RUN

    @pytest.mark.parametrize("name", sorted(WRITES_ONE_RUN))
    def test_a_codec_that_writes_one_run_says_why(self, name):
        caps = get_codec(name).capabilities
        if name in WRITES_EVERY_RUN:
            return
        reasons = [u.reason for u in caps.unsupported if u.path == MORE_RANGES]
        assert reasons == [MORE_RANGES_NOT_WRITTEN]


class TestAJobWithSuchAPoolIsHeld:
    @pytest.mark.parametrize("name", sorted(list_public_codecs()))
    def test_onto_every_codec_that_does_not_write_every_run(self, name):
        report = _validated(_tree(_pool()), name)
        if name in WRITES_EVERY_RUN:
            assert MORE_RANGES not in {u.path for u in report.unsupported_paths}
            return
        assert report.severity == "block"
        assert MORE_RANGES in {u.path for u in report.unsupported_paths}

    @pytest.mark.parametrize("name", sorted(WRITES_ONE_RUN))
    def test_a_pool_of_one_run_is_not_held_for_it(self, name):
        report = _validated(_tree(_pool(more_ranges=[])), name)
        assert MORE_RANGES not in {u.path for u in report.unsupported_paths}

    @pytest.mark.parametrize("name", sorted(list_public_codecs()))
    def test_every_renderer_takes_such_a_tree(self, name):
        # A renderer that does not write the other runs still writes the
        # pool; none fails on the field.
        assert get_codec(name).render(_tree(_pool()))


class TestTheSanitiser:
    def test_a_public_run_is_redacted_and_a_lan_one_kept(self):
        pool = _pool(
            network="9.9.9.0/24", start_ip="9.9.9.100", end_ip="9.9.9.199",
            gateway="9.9.9.1",
            more_ranges=[
                CanonicalDHCPRange(start_ip="9.9.9.10", end_ip="9.9.9.49"),
                CanonicalDHCPRange(start_ip="10.1.1.10", end_ip="10.1.1.20"),
            ],
        )
        sanitized, subs = sanitize_intent(_tree(pool))
        public, lan = sanitized.dhcp_servers[0].more_ranges
        assert "9.9.9." not in public.start_ip + public.end_ip
        assert (lan.start_ip, lan.end_ip) == ("10.1.1.10", "10.1.1.20")
        fields = {s.field for s in subs}
        assert "dhcp_servers[0].more_ranges[0].start_ip" in fields
        assert "dhcp_servers[0].more_ranges[0].end_ip" in fields
        assert not any("more_ranges[1]" in f for f in fields)
