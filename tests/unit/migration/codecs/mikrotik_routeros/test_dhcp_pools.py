"""A RouterOS ``/ip pool`` is written with the addresses it hands out.

The renderer left out the ``/ip pool`` of a pool that states no range,
or one end of one, and said nothing: such a pool hands out its
network's addresses, and RouterOS takes no pool without its ``ranges``
(the manual: "mandatory").  And the parser kept the first run of a
``ranges=`` that states several, and read a piece in another form as
nothing, silently.  See the docstring of
``mikrotik_routeros/dhcp_pools.py``.

Every run of a ``ranges=`` is held: the largest as the pool's range,
the others beside it (``more_ranges``), each written back after it in
``ranges``.  Up to 0.8.1 the others were a row of the sections not
translated, which does not hold a job.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalDHCPRange,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs._dhcp_pools import MORE_RANGES
from netcanon.migration.codecs.mikrotik_routeros import MikroTikRouterOSCodec
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan
from tests.unit.migration.test_a_pool_of_several_runs import WRITES_EVERY_RUN, WRITES_ONE_RUN

pytestmark = pytest.mark.unit


def _tree(*addresses: str, **pool: str) -> CanonicalIntent:
    """One interface with *addresses* (each a /24) and one pool of
    192.0.2.0/24 on it, with the fields *pool* states."""
    iface = CanonicalInterface(
        name="ether2",
        ipv4_addresses=[
            CanonicalIPv4Address(ip=address, prefix_length=24) for address in addresses
        ],
    )
    fields = {"interface": "ether2", "network": "192.0.2.0/24", "gateway": "192.0.2.1"}
    fields.update(pool)
    return CanonicalIntent(
        source_vendor="test", source_format="test", hostname="r1",
        interfaces=[iface], dhcp_servers=[CanonicalDHCPPool(**fields)],
    )


def _beside(pool: CanonicalDHCPPool) -> list[tuple[str, str]]:
    """The runs *pool* hands out beside its range."""
    return [(run.start_ip, run.end_ip) for run in pool.more_ranges]


def _pool_lines(text: str) -> list[str]:
    """The lines of the ``/ip pool`` section, its header left out."""
    lines = text.splitlines()
    start = lines.index("/ip pool") + 1
    end = lines.index("", start)
    return lines[start:end]


class TestAPoolWithNoWholeRange:

    def test_no_range_is_its_networks_hosts_less_the_interfaces_own(self) -> None:
        tree = _tree("192.0.2.1")
        codec = MikroTikRouterOSCodec()
        lines = _pool_lines(codec.render(tree))
        assert lines[-1] == "add name=dhcp_pool1 ranges=192.0.2.2-192.0.2.254"
        assert lines[0].startswith("# review: the source states no range for the pool of ether2")
        warnings = [w for w in codec.render_warnings(tree) if "DHCP" in w]
        assert len(warnings) == 1
        assert "ether2" in warnings[0] and "192.0.2.1-192.0.2.254" in warnings[0]

    def test_an_own_address_inside_splits_the_ranges(self) -> None:
        tree = _tree("192.0.2.1", "192.0.2.100")
        lines = _pool_lines(MikroTikRouterOSCodec().render(tree))
        assert lines[-1] == (
            "add name=dhcp_pool1 ranges=192.0.2.2-192.0.2.99,192.0.2.101-192.0.2.254"
        )

    def test_one_end_is_kept_and_the_other_is_the_networks(self) -> None:
        tree = _tree("192.0.2.1", start_ip="192.0.2.50")
        lines = _pool_lines(MikroTikRouterOSCodec().render(tree))
        assert lines[-1] == "add name=dhcp_pool1 ranges=192.0.2.50-192.0.2.254"
        assert "one end of its range" in lines[0]

    @pytest.mark.parametrize(
        ("pool", "why"),
        [
            ({"network": ""}, "it states no range and no network"),
            ({"start_ip": "198.51.100.5"}, "its range is not in its network"),
        ],
    )
    def test_a_pool_that_can_be_given_no_range_is_a_review_line(
        self, pool: dict[str, str], why: str,
    ) -> None:
        tree = _tree("192.0.2.1", **pool)
        codec = MikroTikRouterOSCodec()
        lines = _pool_lines(codec.render(tree))
        assert len(lines) == 1
        assert lines[0].startswith("# review: a DHCP pool of the source")
        assert why in lines[0]
        assert [w for w in codec.render_warnings(tree) if why in w]

    def test_every_address_its_own_is_a_review_line(self) -> None:
        tree = _tree("192.0.2.1", "192.0.2.2", start_ip="192.0.2.1", network="192.0.2.0/30")
        lines = _pool_lines(MikroTikRouterOSCodec().render(tree))
        assert lines == [
            "# review: a DHCP pool of the source (ether2) is not written: every "
            "address of its range is this output's own, and RouterOS takes no "
            "/ip pool without its ranges",
        ]

    def test_a_pool_that_states_its_range_is_as_it_was(self) -> None:
        tree = _tree("192.0.2.1", start_ip="192.0.2.100", end_ip="192.0.2.200")
        codec = MikroTikRouterOSCodec()
        assert _pool_lines(codec.render(tree)) == [
            "add name=dhcp_pool1 ranges=192.0.2.100-192.0.2.200",
        ]
        assert not [w for w in codec.render_warnings(tree) if "DHCP" in w]

    def test_the_output_reads_back_to_a_run_of_the_network(self) -> None:
        codec = MikroTikRouterOSCodec()
        back = codec.parse(codec.render(_tree("192.0.2.1", "192.0.2.100")))
        assert [(p.network, p.start_ip, p.end_ip) for p in back.dhcp_servers] == [
            ("192.0.2.0/24", "192.0.2.101", "192.0.2.254"),
        ]
        assert _beside(back.dhcp_servers[0]) == [("192.0.2.2", "192.0.2.99")]


#: A server on ether2 that takes its addresses from the pool ``lan``,
#: and the network that holds them.
_NETWORK = (
    "# 2026-01-01 00:00:00 by RouterOS 7.14\n"
    "/ip dhcp-server\nadd address-pool=lan interface=ether2 name=dhcp1\n"
    "/ip dhcp-server network\nadd address=192.0.2.0/24 gateway=192.0.2.1\n"
)


class TestTheParserReadsEveryRange:

    def test_every_run_is_held(self) -> None:
        tree = MikroTikRouterOSCodec().parse(
            _NETWORK
            + "/ip pool\nadd name=lan ranges=192.0.2.10-192.0.2.20,192.0.2.100-192.0.2.200\n",
        )
        (pool,) = tree.dhcp_servers
        assert (pool.start_ip, pool.end_ip) == ("192.0.2.100", "192.0.2.200")
        assert _beside(pool) == [("192.0.2.10", "192.0.2.20")]
        assert not [row for row in tree.dropped_tier3_sections if row.startswith("/ip pool")]

    def test_the_others_are_in_address_order(self) -> None:
        tree = MikroTikRouterOSCodec().parse(
            _NETWORK + "/ip pool\nadd name=lan "
            "ranges=192.0.2.200-192.0.2.250,192.0.2.10-192.0.2.20,192.0.2.100-192.0.2.180\n",
        )
        (pool,) = tree.dhcp_servers
        assert (pool.start_ip, pool.end_ip) == ("192.0.2.100", "192.0.2.180")
        assert _beside(pool) == [("192.0.2.10", "192.0.2.20"), ("192.0.2.200", "192.0.2.250")]

    @pytest.mark.parametrize(
        "ranges",
        [
            pytest.param("192.0.2.21-192.0.2.30,192.0.2.10-192.0.2.20", id="meet end to end"),
            pytest.param("192.0.2.10-192.0.2.25,192.0.2.20-192.0.2.30", id="overlap"),
        ],
    )
    def test_ranges_that_meet_or_overlap_are_one_run(self, ranges: str) -> None:
        tree = MikroTikRouterOSCodec().parse(_NETWORK + f"/ip pool\nadd name=lan ranges={ranges}\n")
        (pool,) = tree.dhcp_servers
        assert (pool.start_ip, pool.end_ip, _beside(pool)) == ("192.0.2.10", "192.0.2.30", [])

    def test_the_lower_of_two_as_large_is_kept(self) -> None:
        tree = MikroTikRouterOSCodec().parse(
            _NETWORK + "/ip pool\nadd name=lan ranges=192.0.2.50-192.0.2.59,192.0.2.10-192.0.2.19\n",
        )
        assert [(p.start_ip, p.end_ip) for p in tree.dhcp_servers] == [
            ("192.0.2.10", "192.0.2.19"),
        ]
        assert _beside(tree.dhcp_servers[0]) == [("192.0.2.50", "192.0.2.59")]

    def test_a_piece_in_another_form_is_said(self) -> None:
        tree = MikroTikRouterOSCodec().parse(
            _NETWORK + "/ip pool\nadd name=lan ranges=192.0.2.10-192.0.2.20,192.0.2.30\n",
        )
        assert [(p.start_ip, p.end_ip) for p in tree.dhcp_servers] == [
            ("192.0.2.10", "192.0.2.20"),
        ]
        rows = [row for row in tree.dropped_tier3_sections if row.startswith("/ip pool")]
        assert rows == [
            "/ip pool lan: ranges= a range in a form this parser does not read "
            "(it reads <from>-<to>); not translated",
        ]

    def test_one_range_says_nothing(self) -> None:
        tree = MikroTikRouterOSCodec().parse(
            _NETWORK + "/ip pool\nadd name=lan ranges=192.0.2.10-192.0.2.20\n",
        )
        assert [(p.start_ip, p.end_ip) for p in tree.dhcp_servers] == [
            ("192.0.2.10", "192.0.2.20"),
        ]
        assert _beside(tree.dhcp_servers[0]) == []
        assert not [row for row in tree.dropped_tier3_sections if row.startswith("/ip pool")]


def _with_runs(*runs: tuple[str, str], **fields: str) -> CanonicalIntent:
    """The tree of :func:`_tree` (ether2 at 192.0.2.1) whose pool's
    range is .100-.199, with *runs* beside it."""
    pool: dict[str, str] = {"start_ip": "192.0.2.100", "end_ip": "192.0.2.199"}
    pool.update(fields)
    tree = _tree("192.0.2.1", **pool)
    tree.dhcp_servers[0].more_ranges = [
        CanonicalDHCPRange(start_ip=a, end_ip=b) for a, b in runs
    ]
    return tree


class TestTheRunsBeside:
    """Each run beside a pool's range follows it in ``ranges``, in
    address order; one RouterOS cannot be given is a review line
    before the pool's ``add``, and a warning of the job."""

    def test_each_follows_the_pools_own(self) -> None:
        tree = _with_runs(("192.0.2.20", "192.0.2.29"), ("192.0.2.2", "192.0.2.9"))
        codec = MikroTikRouterOSCodec()
        text = codec.render(tree)
        assert _pool_lines(text) == [
            "add name=dhcp_pool1 ranges=192.0.2.100-192.0.2.199,192.0.2.2-192.0.2.9,"
            "192.0.2.20-192.0.2.29",
        ]
        assert not [w for w in codec.render_warnings(tree) if "DHCP" in w]
        (pool,) = codec.parse(text).dhcp_servers
        assert (pool.start_ip, pool.end_ip) == ("192.0.2.100", "192.0.2.199")
        assert _beside(pool) == [("192.0.2.2", "192.0.2.9"), ("192.0.2.20", "192.0.2.29")]

    @pytest.mark.parametrize(
        ("run", "why"),
        [
            pytest.param(("192.0.2.2", ""), "it does not state both its ends", id="no last"),
            pytest.param(("", "192.0.2.9"), "it does not state both its ends", id="no first"),
            pytest.param(
                ("0.0.0.0", "192.0.2.9"), "an end of it is not an address a client can be given",
                id="0.0.0.0",
            ),
            pytest.param(
                ("192.0.2.2", "two"), "an end of it is not an address a client can be given",
                id="not an address",
            ),
            pytest.param(
                ("192.0.2.9", "192.0.2.2"), "its first address is above its last",
                id="out of order",
            ),
            pytest.param(
                ("198.51.100.2", "198.51.100.9"), "it is not inside the network 192.0.2.0/24",
                id="another network",
            ),
            pytest.param(
                ("192.0.2.0", "192.0.2.9"), "it is not inside the network 192.0.2.0/24",
                id="the network address",
            ),
            pytest.param(
                ("192.0.2.150", "192.0.2.249"),
                "it shares an address with another range of this pool", id="over the range",
            ),
            pytest.param(
                ("192.0.2.90", "192.0.2.100"),
                "it shares an address with another range of this pool", id="onto its first",
            ),
        ],
    )
    def test_one_routeros_cannot_be_given_is_said(self, run: tuple[str, str], why: str) -> None:
        tree = _with_runs(run)
        codec = MikroTikRouterOSCodec()
        text = codec.render(tree)
        shown = f"{run[0] or '(none)'}-{run[1] or '(none)'}"
        assert _pool_lines(text) == [
            f"# review: the range {shown} of the pool of ether2 is not written: {why}",
            "add name=dhcp_pool1 ranges=192.0.2.100-192.0.2.199",
        ]
        assert [w for w in codec.render_warnings(tree) if "DHCP" in w] == [
            f"RouterOS DHCP pool ether2: a range of it is not written, since {why}; "
            "a review line in the output says so.",
        ]
        (pool,) = codec.parse(text).dhcp_servers
        assert _beside(pool) == []

    def test_of_two_that_share_an_address_the_first_is_written(self) -> None:
        tree = _with_runs(("192.0.2.30", "192.0.2.49"), ("192.0.2.20", "192.0.2.39"))
        lines = _pool_lines(MikroTikRouterOSCodec().render(tree))
        assert lines[-1] == "add name=dhcp_pool1 ranges=192.0.2.100-192.0.2.199,192.0.2.20-192.0.2.39"
        assert "the range 192.0.2.30-192.0.2.49 of the pool of ether2 is not written" in lines[0]

    def test_a_pool_that_states_no_network_is_not_asked(self) -> None:
        tree = _with_runs(("198.51.100.2", "198.51.100.9"), network="")
        lines = _pool_lines(MikroTikRouterOSCodec().render(tree))
        assert lines == [
            "add name=dhcp_pool1 ranges=192.0.2.100-192.0.2.199,198.51.100.2-198.51.100.9",
        ]

    def test_a_pool_that_states_one_end_has_its_runs_after_the_range_it_is_given(self) -> None:
        tree = _with_runs(("192.0.2.2", "192.0.2.9"), end_ip="")
        codec = MikroTikRouterOSCodec()
        text = codec.render(tree)
        assert _pool_lines(text)[-1] == "add name=dhcp_pool1 ranges=192.0.2.100-192.0.2.254,192.0.2.2-192.0.2.9"
        (pool,) = codec.parse(text).dhcp_servers
        assert (pool.start_ip, pool.end_ip) == ("192.0.2.100", "192.0.2.254")
        assert _beside(pool) == [("192.0.2.2", "192.0.2.9")]

    def test_a_run_inside_what_a_pool_of_no_range_is_given_is_said(self) -> None:
        tree = _with_runs(("192.0.2.2", "192.0.2.9"), start_ip="", end_ip="")
        lines = _pool_lines(MikroTikRouterOSCodec().render(tree))
        assert lines[-1] == "add name=dhcp_pool1 ranges=192.0.2.2-192.0.2.254"
        assert any(
            "192.0.2.2-192.0.2.9 of the pool of ether2 is not written: it shares an address" in line
            for line in lines
        )


_TWO_RANGES = _NETWORK + "/ip pool\nadd name=lan ranges=192.0.2.2-192.0.2.99,192.0.2.101-192.0.2.200\n"


@pytest.mark.parametrize("target", sorted(WRITES_EVERY_RUN))
def test_every_run_reaches_every_target_that_writes_them(target: str) -> None:
    codec = get_codec(target)
    job = run_plan(MikroTikRouterOSCodec(), codec, _TWO_RANGES, force=True)
    assert job.status in ("completed", "partial"), job.error
    assert MORE_RANGES not in {u.path for u in job.validation.unsupported_paths}
    pools = codec.parse(job.rendered or "").dhcp_servers
    assert [(p.start_ip, p.end_ip, _beside(p)) for p in pools] == [
        ("192.0.2.101", "192.0.2.200", [("192.0.2.2", "192.0.2.99")]),
    ]


@pytest.mark.parametrize("target", sorted(WRITES_ONE_RUN - WRITES_EVERY_RUN))
def test_onto_a_target_that_writes_one_run_the_job_is_held(target: str) -> None:
    job = run_plan(MikroTikRouterOSCodec(), get_codec(target), _TWO_RANGES, force=True)
    assert job.status == "partial"
    assert MORE_RANGES in {u.path for u in job.validation.unsupported_paths}
