"""A Junos port's bundle is read from every form Juniper documents
for it, and only from a bundle's name.

A port joins an aggregated Ethernet bundle with ``802.3ad ae<N>``,
under ``ether-options`` on EX switches and under ``gigether-options``
or ``fastether-options`` on routers (Juniper, ``802.3ad``, the EX
Series and the routing pages).  The same statement takes ``primary``
or ``backup`` (link protection) and a ``lacp`` block of the member's
own (``port-priority``, and on EX ``force-up``).  The parser read the
EX form only, and took the word after ``802.3ad`` for the bundle's
name whatever it was:

* a router's ``gigether-options 802.3ad ae1`` was not read at all, so
  the bundle came out with no member on every target, in jobs that
  said ``completed`` -- Junos to Junos among them;
* ``ether-options 802.3ad lacp force-up`` made a bundle called
  ``lacp``, and ``802.3ad primary`` one called ``primary``, and moved
  the port into it: a word of the config where a name goes.

And an SRX chassis cluster's ``redundant-parent reth<N>`` (under the
same two router containers) and the reth's own
``redundant-ether-options`` were read as nothing and said nowhere: the
cluster's child links came out bound to no interface in a job that
said ``completed``.  The tree has no form for a redundant Ethernet
interface, so both are left out and said, a row each.

What is read here: the tree, typed by hand; the rows; the output of
every public target parsed back with that target's own parser, held
to the output of the same bundles written in the form the parser
always read; and on the targets whose parser reads a bundle back,
each address on a bundle of two.  Each check is handed the defect it
is for.
"""
from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

JUNOS = "juniper_junos"

_ADDRESSES = ("192.0.2.1", "198.51.100.1", "203.0.113.1")


def _config(*, plain: bool) -> str:
    """Three bundles of two ports, one in each container Juniper
    documents.  With *plain*, every membership is written in the EX
    form the parser always read and no option line is written: the
    same bundles, the reference the other form is held to."""
    def member(port: str, box: str, ae: str) -> str:
        return f"set interfaces {port} {'ether-options' if plain else box} 802.3ad {ae}"

    def option(port: str, box: str, words: str) -> list[str]:
        return [] if plain else [f"set interfaces {port} {box} 802.3ad {words}"]

    return "\n".join([
        "set system host-name r1",
        member("ge-0/0/1", "ether-options", "ae1"),
        member("ge-0/0/2", "ether-options", "ae1"),
        *option("ge-0/0/2", "ether-options", "lacp force-up"),
        member("ge-0/0/3", "gigether-options", "ae2"),
        *option("ge-0/0/3", "gigether-options", "primary"),
        member("ge-0/0/4", "gigether-options", "ae2"),
        *option("ge-0/0/4", "gigether-options", "backup"),
        member("fe-0/0/5", "fastether-options", "ae3"),
        member("fe-0/0/6", "fastether-options", "ae3"),
        *option("fe-0/0/6", "fastether-options", "lacp port-priority 100"),
        "set interfaces ae1 aggregated-ether-options lacp active",
        f"set interfaces ae1 unit 0 family inet address {_ADDRESSES[0]}/24",
        "set interfaces ae2 aggregated-ether-options lacp active",
        f"set interfaces ae2 unit 0 family inet address {_ADDRESSES[1]}/24",
        f"set interfaces ae3 unit 0 family inet address {_ADDRESSES[2]}/24",
    ]) + "\n"


_BUNDLES = _config(plain=False)
_PLAIN = _config(plain=True)

#: What the tree holds, typed by hand.
_EXPECTED_LAGS = {
    "ae1": ["ge-0/0/1", "ge-0/0/2"],
    "ae2": ["ge-0/0/3", "ge-0/0/4"],
    "ae3": ["fe-0/0/5", "fe-0/0/6"],
}

_OPTIONS_ROW = (
    "interfaces ge-0/0/2, ge-0/0/3, ge-0/0/4 and 1 more: an 802.3ad "
    "statement other than the bundle's name (primary, backup, lacp) -- a "
    "member's link protection and its own LACP settings have no form in "
    "the tree, so the statement is not translated; the port is still a "
    "member of its bundle"
)

_CLUSTER = "\n".join([
    "set system host-name r1",
    "set interfaces ge-0/0/1 gigether-options redundant-parent reth0",
    "set interfaces ge-5/0/1 gigether-options redundant-parent reth0",
    "set interfaces fe-0/0/7 fastether-options redundant-parent reth1",
    "set interfaces reth0 redundant-ether-options redundancy-group 1",
    "set interfaces reth0 unit 0 family inet address 192.0.2.1/24",
]) + "\n"

_CLUSTER_ROWS = [
    "interfaces ge-0/0/1, ge-5/0/1, fe-0/0/7: redundant-parent -- a "
    "chassis cluster's redundant Ethernet interface has no form in the "
    "tree, so the port is not translated as its child link",
    "interfaces reth0: redundant-ether-options -- a chassis cluster's "
    "redundant Ethernet interface has no form in the tree, so its "
    "redundancy group and options are not translated; its units are",
]

#: The targets whose own parser reads a bundle and its members back
#: from what the renderer writes for three bundles: every address is
#: on an interface that is a bundle of two.  Measured; the others
#: read fewer bundles back from their own output, from the plain form
#: as well (held to it below).
_READS_EVERY_BUNDLE_BACK = frozenset({
    "arista_eos", "aruba_aoscx", "cisco_iosxe_cli", "cisco_iosxr",
    "cisco_nxos", "dell_os10", "juniper_junos", "vyos",
})


def _lags(tree: CanonicalIntent) -> dict[str, list[str]]:
    return {lag.name: sorted(lag.members) for lag in tree.lags}


def _members(tree: CanonicalIntent) -> dict[str, str]:
    return {
        iface.name: iface.lag_member_of
        for iface in tree.interfaces
        if iface.lag_member_of
    }


def _tree_problems(tree: CanonicalIntent) -> list[str]:
    """What is wrong with the tree of :data:`_BUNDLES`, by hand."""
    problems = []
    if _lags(tree) != _EXPECTED_LAGS:
        problems.append(f"bundles {_lags(tree)}")
    expected_members = {
        port: ae for ae, ports in _EXPECTED_LAGS.items() for port in ports
    }
    if _members(tree) != expected_members:
        problems.append(f"members {_members(tree)}")
    return problems


def _read_back(target: str, text: str) -> tuple[str, dict[str, int], list[int]]:
    """The job's status, how many members the bundle holding each
    address has in the output as the target's parser reads it, and
    the sizes of the bundles it reads."""
    job = run_plan_with_checked_names(
        get_codec(JUNOS), get_codec(target), text, {},
    )
    back = get_codec(target).parse(job.rendered or "")
    sizes = {lag.name: len(lag.members) for lag in back.lags}
    on = {}
    for iface in back.interfaces:
        for address in iface.ipv4_addresses:
            if address.ip in _ADDRESSES:
                on[address.ip] = sizes.get(iface.name, 0)
    return job.status.value, on, sorted(sizes.values())


class TestTheTree:
    def test_every_container_and_only_a_bundles_name(self) -> None:
        assert _tree_problems(get_codec(JUNOS).parse(_BUNDLES)) == []

    def test_the_plain_form_is_the_same_tree(self) -> None:
        assert _tree_problems(get_codec(JUNOS).parse(_PLAIN)) == []

    def test_what_has_no_form_is_said(self) -> None:
        tree = get_codec(JUNOS).parse(_BUNDLES)
        assert tree.dropped_tier3_sections == [_OPTIONS_ROW]

    def test_the_plain_form_says_nothing(self) -> None:
        assert get_codec(JUNOS).parse(_PLAIN).dropped_tier3_sections == []

    def test_a_word_after_the_name_is_said(self) -> None:
        # ``802.3ad ae1 primary`` on one line: the bundle, and a row.
        text = "\n".join([
            "set system host-name r1",
            "set interfaces ge-1/0/1 gigether-options 802.3ad ae1 primary",
            "set interfaces ge-1/0/2 gigether-options 802.3ad ae1",
        ]) + "\n"
        tree = get_codec(JUNOS).parse(text)
        assert _lags(tree) == {"ae1": ["ge-1/0/1", "ge-1/0/2"]}
        assert [row.split(":")[0] for row in tree.dropped_tier3_sections] == [
            "interfaces ge-1/0/1",
        ]

    @pytest.mark.parametrize("words", ["lacp", "primary", "backup", "ae1.0", "x"])
    def test_no_other_word_is_a_bundle(self, words: str) -> None:
        text = (
            "set system host-name r1\n"
            f"set interfaces ge-1/0/1 gigether-options 802.3ad {words}\n"
        )
        tree = get_codec(JUNOS).parse(text)
        assert tree.lags == []
        assert _members(tree) == {}
        assert [row.split(":")[0] for row in tree.dropped_tier3_sections] == [
            "interfaces ge-1/0/1",
        ]


class TestEveryTarget:
    @pytest.mark.parametrize("target", list_public_codecs())
    def test_as_the_plain_form_is_written(self, target: str) -> None:
        assert _read_back(target, _BUNDLES) == _read_back(target, _PLAIN)

    @pytest.mark.parametrize("target", sorted(_READS_EVERY_BUNDLE_BACK))
    def test_each_address_on_a_bundle_of_two(self, target: str) -> None:
        _status, on, _sizes = _read_back(target, _BUNDLES)
        assert on == dict.fromkeys(_ADDRESSES, 2)

    def test_the_table_names_public_codecs(self) -> None:
        assert set(list_public_codecs()) >= _READS_EVERY_BUNDLE_BACK

    def test_junos_to_junos_is_completed_and_says_it(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(JUNOS), get_codec(JUNOS), _BUNDLES, {},
        )
        assert job.status.value == "completed"
        assert job.dropped_tier3_sections == [_OPTIONS_ROW]


def _range(*statements: str) -> str:
    return "\n".join([
        "set system host-name r1",
        "set interfaces interface-range R member ge-0/0/1",
        "set interfaces interface-range R member ge-0/0/2",
        *statements,
        "set interfaces ae1 aggregated-ether-options lacp active",
        f"set interfaces ae1 unit 0 family inet address {_ADDRESSES[0]}/24",
    ]) + "\n"


class TestARange:
    """An ``interface-range``'s ``802.3ad`` gives its bundle to each
    member, as a port's own line does.  Unread, the bundle came out
    with no member and nothing said."""

    @pytest.mark.parametrize("box", sorted(["ether-options", "gigether-options", "fastether-options"]))
    def test_each_member_joins(self, box: str) -> None:
        tree = get_codec(JUNOS).parse(_range(f"set interfaces interface-range R {box} 802.3ad ae1"))
        assert _lags(tree) == {"ae1": ["ge-0/0/1", "ge-0/0/2"]}
        assert _members(tree) == {"ge-0/0/1": "ae1", "ge-0/0/2": "ae1"}
        assert tree.dropped_tier3_sections == []

    def test_a_members_own_line_wins(self) -> None:
        tree = get_codec(JUNOS).parse(_range(
            "set interfaces interface-range R ether-options 802.3ad ae1",
            "set interfaces ge-0/0/2 ether-options 802.3ad ae2",
        ))
        assert _lags(tree) == {"ae1": ["ge-0/0/1"], "ae2": ["ge-0/0/2"]}

    def test_a_deactivated_members_path_holds_it_back(self) -> None:
        tree = get_codec(JUNOS).parse(_range(
            "set interfaces interface-range R ether-options 802.3ad ae1",
            "deactivate interfaces ge-0/0/2 ether-options 802.3ad ae1",
        ))
        assert _members(tree) == {"ge-0/0/1": "ae1"}

    def test_another_word_is_said_under_the_range(self) -> None:
        tree = get_codec(JUNOS).parse(_range(
            "set interfaces interface-range R ether-options 802.3ad ae1",
            "set interfaces interface-range R ether-options 802.3ad lacp force-up",
        ))
        assert _members(tree) == {"ge-0/0/1": "ae1", "ge-0/0/2": "ae1"}
        assert [row.split(":")[0] for row in tree.dropped_tier3_sections] == [
            "interfaces interface-range R",
        ]

    @pytest.mark.parametrize("target", list_public_codecs())
    def test_as_each_port_says_it(self, target: str) -> None:
        by_range = _range("set interfaces interface-range R ether-options 802.3ad ae1")
        by_port = _range(
            "set interfaces ge-0/0/1 ether-options 802.3ad ae1",
            "set interfaces ge-0/0/2 ether-options 802.3ad ae1",
        )
        assert _read_back(target, by_range) == _read_back(target, by_port)


class TestAChassisCluster:
    def test_no_bundle_is_made(self) -> None:
        tree = get_codec(JUNOS).parse(_CLUSTER)
        assert tree.lags == []
        assert _members(tree) == {}

    def test_both_are_said(self) -> None:
        assert get_codec(JUNOS).parse(_CLUSTER).dropped_tier3_sections == _CLUSTER_ROWS

    @pytest.mark.parametrize("target", list_public_codecs())
    def test_every_job_says_it(self, target: str) -> None:
        job = run_plan_with_checked_names(
            get_codec(JUNOS), get_codec(target), _CLUSTER, {},
        )
        assert job.dropped_tier3_sections[:2] == _CLUSTER_ROWS


class TestTheChecksFail:
    """Each check handed the defect it is for."""

    def test_a_router_member_not_read(self) -> None:
        tree = get_codec(JUNOS).parse(_BUNDLES)
        lag = next(lag for lag in tree.lags if lag.name == "ae2")
        lag.members = []
        for iface in tree.interfaces:
            if iface.lag_member_of == "ae2":
                iface.lag_member_of = None
        assert _tree_problems(tree)

    def test_a_word_taken_for_a_bundle(self) -> None:
        tree = get_codec(JUNOS).parse(_BUNDLES)
        lacp = tree.lags[0].model_copy(update={"name": "lacp", "members": ["ge-0/0/2"]})
        tree.lags.append(lacp)
        for iface in tree.interfaces:
            if iface.name == "ge-0/0/2":
                iface.lag_member_of = "lacp"
        assert _tree_problems(tree)

    def test_a_bundle_left_with_no_member_onto_a_target(self) -> None:
        # The comparison with the plain form, given an output whose
        # bundle lost its members: the old reading of a router's form.
        target = "cisco_iosxe_cli"
        lost = _BUNDLES.replace("gigether-options 802.3ad ae2", "gigether-options speed 1g")
        assert _read_back(target, lost) != _read_back(target, _PLAIN)
