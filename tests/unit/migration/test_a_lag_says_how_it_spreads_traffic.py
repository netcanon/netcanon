"""A bond that takes turns, broadcasts or balances by load stays so.

A LAG's ``mode`` says what its peer has to be; how this end spreads
what it sends was not in the tree.  RouterOS ``balance-rr`` (its default)
and ``broadcast`` came back ``balance-xor``, ``balance-tlb`` and
``balance-alb`` came back ``active-backup``, and VyOS and OPNsense the
same, in jobs that said ``completed``.  ``CanonicalLAG.balancing`` holds
it, the RouterOS, VyOS and OPNsense codecs read and write it, and every
other codec declares ``/lags/lag/balancing`` lossy, so the job says it.

What each word means is typed here by hand from the vendors' pages,
never taken from the codecs' tables: Linux bonding (Bonding Driver
Options), MikroTik "Bonding" (``mode``, default ``balance-rr``), VyOS
"Bond / Link Aggregation" (``mode``, default ``802.3ad``), FreeBSD
lagg(4).  Each output is read twice: with the target's own parser, and
as text, for the target's own word.  The check is shown the old render
map and has to fail.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_PATH = "/lags/lag/balancing"

#: Each platform's word -> (what the peer must be, how this end spreads
#: what it sends).  ``None`` is a bond that states no mode.
_MEANS = {
    "mikrotik_routeros": {
        None: ("static", "round-robin"),
        "balance-rr": ("static", "round-robin"),
        "balance-xor": ("static", "hash"),
        "broadcast": ("static", "broadcast"),
        "802.3ad": ("active", "hash"),
        "active-backup": ("active-backup", "hash"),
        "balance-tlb": ("active-backup", "transmit-load-balance"),
        "balance-alb": ("active-backup", "adaptive-load-balance"),
    },
    "vyos": {
        None: ("active", "hash"),
        "802.3ad": ("active", "hash"),
        "xor-hash": ("static", "hash"),
        "round-robin": ("static", "round-robin"),
        "broadcast": ("static", "broadcast"),
        "active-backup": ("active-backup", "hash"),
        "transmit-load-balance": ("active-backup", "transmit-load-balance"),
        "adaptive-load-balance": ("active-backup", "adaptive-load-balance"),
    },
    "opnsense": {
        "lacp": ("active", "hash"),
        "failover": ("active-backup", "hash"),
        "fec": ("static", "hash"),
        "loadbalance": ("static", "hash"),
        "roundrobin": ("static", "round-robin"),
        "broadcast": ("static", "broadcast"),
    },
}

#: The word each bonding target has for a LAG that does not hash.
#: lagg(4) has no bond that balances what it sends by load: ``failover``
#: is the nearest, sends through one port, and the matrix says so.
_WORD = {
    "mikrotik_routeros": {
        ("static", "round-robin"): "balance-rr",
        ("static", "broadcast"): "broadcast",
        ("active-backup", "transmit-load-balance"): "balance-tlb",
        ("active-backup", "adaptive-load-balance"): "balance-alb",
    },
    "vyos": {
        ("static", "round-robin"): "round-robin",
        ("static", "broadcast"): "broadcast",
        ("active-backup", "transmit-load-balance"): "transmit-load-balance",
        ("active-backup", "adaptive-load-balance"): "adaptive-load-balance",
    },
    "opnsense": {
        ("static", "round-robin"): "roundrobin",
        ("static", "broadcast"): "broadcast",
        ("active-backup", "transmit-load-balance"): "failover",
        ("active-backup", "adaptive-load-balance"): "failover",
    },
}

_BONDING = tuple(_MEANS)


def _source(codec: str, word: str | None) -> str:
    if codec == "mikrotik_routeros":
        mode = f" mode={word}" if word else ""
        return (
            "/interface bonding\n"
            f"add name=bond1 slaves=ether1,ether2{mode}\n"
            "/system identity\n"
            "set name=r1\n"
        )
    if codec == "vyos":
        mode = f"        mode {word}\n" if word else ""
        return (
            "interfaces {\n"
            "    bonding bond1 {\n"
            "        member {\n"
            "            interface eth1\n"
            "            interface eth2\n"
            "        }\n"
            f"{mode}"
            "    }\n"
            "    ethernet eth1 {\n"
            "    }\n"
            "    ethernet eth2 {\n"
            "    }\n"
            "}\n"
            "system {\n"
            "    host-name r1\n"
            "}\n"
        )
    return (
        '<?xml version="1.0"?>\n'
        "<opnsense>\n"
        "  <system><hostname>fw1</hostname></system>\n"
        "  <interfaces><lan><if>igb0</if><enable>1</enable>"
        "<ipaddr>10.9.0.1</ipaddr><subnet>24</subnet></lan></interfaces>\n"
        "  <laggs><lagg><laggif>lagg1</laggif><members>igb1,igb2</members>"
        f"<proto>{word}</proto></lagg></laggs>\n"
        "</opnsense>\n"
    )


def _job(source: str, word: str | None, target: str):
    # An empty port map, as the API sends: the names are translated.
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), _source(source, word),
        port_rename_map={}, devices_known=False,
    )


def _word_in(target: str, out: str) -> str | None:
    """The target's word for its one bond, read from the text."""
    if target == "mikrotik_routeros":
        found = [m.group(1) for line in out.splitlines() if "slaves=" in line
                 for m in [re.search(r"\bmode=(\S+)", line)] if m]
    elif target == "vyos":
        block = out[out.find("bonding "):]
        found = re.findall(r"(?m)^\s+mode (\S+)\s*$", block)[:1]
    else:
        laggs = out[out.find("<laggs>"):out.find("</laggs>")]
        found = re.findall(r"<proto>([^<]*)</proto>", laggs)
    return found[0] if len(found) == 1 else None


def _lossy(job) -> set[str]:
    validation = job.validation
    if validation is None:
        return set()
    return {p.path for p in validation.lossy_paths} | {
        p.path for p in validation.unsupported_paths}


def _cases():
    for source, words in _MEANS.items():
        for word, (_mode, balancing) in words.items():
            if balancing != "hash":
                for target in _BONDING:
                    yield source, word, target


def _carried(source: str, word: str | None, target: str) -> str | None:
    """What is wrong with *source*'s *word* on *target*, or ``None``."""
    meant = _MEANS[source][word]
    job = _job(source, word, target)
    out = job.rendered or ""
    lags = get_codec(target).parse(out).lags
    if len(lags) != 1:
        return f"{len(lags)} LAGs read back"
    got = (lags[0].mode, lags[0].balancing)
    text = _word_in(target, out)
    if text != _WORD[target][meant]:
        return f"written {text!r}, not {_WORD[target][meant]!r}"
    if _MEANS[target].get(text) == meant:
        return None if got == meant else f"read back {got}, meant {meant}"
    # The target has no word for it: what it writes is its nearest, and
    # the job says the balancing was not carried.
    if _PATH not in _lossy(job):
        return f"written {text!r} for {meant} and the job does not say so"
    return None


@pytest.mark.parametrize(
    ("source", "word"),
    [(s, w) for s, words in _MEANS.items() for w in words],
)
def test_the_parser_reads_what_the_word_means(source, word):
    tree = get_codec(source).parse(_source(source, word))
    assert [(lag.mode, lag.balancing) for lag in tree.lags] == [
        _MEANS[source][word]]


@pytest.mark.parametrize(("source", "word", "target"), list(_cases()))
def test_a_bonding_target_carries_it_or_says_so(source, word, target):
    assert _carried(source, word, target) is None


@pytest.mark.parametrize("target", list_public_codecs())
def test_every_target_carries_round_robin_or_says_so(target):
    job = _job("mikrotik_routeros", "balance-rr", target)
    lags = get_codec(target).parse(job.rendered or "").lags
    carried = [lag.balancing for lag in lags] == ["round-robin"]
    assert carried or _PATH in _lossy(job), target


def test_a_lag_that_hashes_says_nothing():
    for source, word in (("mikrotik_routeros", "balance-xor"),
                         ("vyos", "802.3ad"), ("opnsense", "lacp")):
        for target in list_public_codecs():
            assert _PATH not in _lossy(_job(source, word, target)), (source, target)


def test_the_check_fails_on_the_old_render_maps(monkeypatch):
    from netcanon.migration.codecs.mikrotik_routeros import render as ros
    from netcanon.migration.codecs.opnsense import render as opn
    from netcanon.migration.codecs.vyos import render as vy

    case = ("mikrotik_routeros", "balance-rr")
    assert _carried(*case, "mikrotik_routeros") is None
    monkeypatch.delitem(
        ros._CANONICAL_MODE_TO_ROUTEROS_BONDING, ("static", "round-robin"))
    assert _carried(*case, "mikrotik_routeros")
    monkeypatch.delitem(vy._CANONICAL_TO_VYOS_BOND_MODE, ("static", "round-robin"))
    assert _carried(*case, "vyos")
    monkeypatch.delitem(
        opn._CANONICAL_MODE_TO_OPNSENSE_PROTO, ("static", "round-robin"))
    assert _carried(*case, "opnsense")


def test_the_check_fails_where_the_job_does_not_say_it(monkeypatch):
    from netcanon.migration.codecs.opnsense.codec import OPNsenseCodec

    case = ("vyos", "adaptive-load-balance", "opnsense")
    assert _carried(*case) is None
    caps = OPNsenseCodec().capabilities
    monkeypatch.setattr(
        type(caps), "classify",
        lambda self, path, _old=type(caps).classify: (
            "supported" if path == _PATH else _old(self, path)),
    )
    assert _carried(*case)
