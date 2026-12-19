"""Every ``router static`` block of an IOS XR config is read.

A config merged by hand, or pasted with the block in it twice, has a
second ``router static``; so does one whose first block is an empty
header.  Typing ``router static`` again enters the one static
configuration the router holds, so the routes of every block are its
routes.  The parser took the line in column 0 that ends a block for
that alone, and a second ``router static`` was never read: every route
after it was lost, in jobs that said ``completed``, with no row.

The texts are typed by hand.  Each form is held to the one block that
states the same routes, in the tree and in the output of every public
codec, and the one block is held to the routes it was written for, since
a parser that read nothing would pass a comparison of two empty trees.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

XR = "cisco_iosxr"

#: Targets that write no static route at all: the IOS-XE NETCONF codec
#: renders interfaces only (its matrix declares the routes unsupported),
#: so neither form reaches its output.  Compared for equality with what
#: is measured, so a target that starts writing routes fails until it
#: is taken out.
WRITES_NO_ROUTE = {"cisco_iosxe"}

#: Targets with no VRF: a route of one is left out and said, on a
#: comment line of the output that asks for a check (written as a
#: route, it would route traffic of the VRF in the main table).
#: Compared for equality with what is measured.
SAYS_A_VRF_ROUTE = {"aruba_aoss", "fortigate_cli", "mikrotik_routeros", "opnsense"}

#: What opens a comment line on a target, after its indentation.
_COMMENT = ("!", "#", ";", "//", "<!--")

_VRF = """hostname pe1
vrf CUST
 address-family ipv4 unicast
 !
!
"""
_INTERFACE = """interface GigabitEthernet0/0/0/1
 ipv4 address 192.0.2.1 255.255.255.0
!
"""
_HEAD = _VRF + _INTERFACE

#: One block, which every other form below states again in pieces.
_ONE = _HEAD + """router static
 address-family ipv4 unicast
  198.51.100.0/24 192.0.2.254
  203.0.113.0/24 192.0.2.253
 !
 vrf CUST
  address-family ipv4 unicast
   10.20.0.0/16 192.0.2.252
  !
 !
!
"""

_FIRST = """router static
 address-family ipv4 unicast
  198.51.100.0/24 192.0.2.254
  203.0.113.0/24 192.0.2.253
 !
"""

_SECOND = """router static
 vrf CUST
  address-family ipv4 unicast
   10.20.0.0/16 192.0.2.252
  !
 !
!
"""

FORMS = {
    # The block in two, each closed as the router prints it.
    "two blocks": _HEAD + _FIRST + "!\n" + _SECOND,
    # An empty header first, then the block.
    "an empty header first": _HEAD + "router static\n!\n" + _ONE[len(_HEAD):],
    # The second header with no `!` before it: the line that ends the
    # first block is the line that opens the second.
    "the header ends the block": _HEAD + _FIRST + _SECOND,
    # A stanza of another kind between the two.
    "a stanza between": _VRF + _FIRST + "!\n" + _INTERFACE + _SECOND,
}


def _lines_with(output: str, text: str) -> list[str]:
    return [line.strip() for line in output.splitlines() if text in line]


def _written(output: str, text: str) -> bool:
    """Whether *text* is on a line of *output* that is not a comment."""
    return any(not line.startswith(_COMMENT) for line in _lines_with(output, text))


def _said(output: str, text: str) -> bool:
    """Whether *text* is on a comment line of *output* that asks for
    a check."""
    return any(
        line.startswith(_COMMENT) and "review" in line
        for line in _lines_with(output, text)
    )


def _routes(text: str) -> list[tuple[str, str, str]]:
    return [
        (r.vrf, r.destination, r.gateway)
        for r in get_codec(XR).parse(text).static_routes
    ]


def test_the_one_block_holds_the_routes_it_was_written_for() -> None:
    assert _routes(_ONE) == [
        ("", "198.51.100.0/24", "192.0.2.254"),
        ("", "203.0.113.0/24", "192.0.2.253"),
        ("CUST", "10.20.0.0/16", "192.0.2.252"),
    ]


@pytest.mark.parametrize("form", sorted(FORMS))
def test_every_block_is_read_into_the_tree(form: str) -> None:
    codec = get_codec(XR)
    pieces, whole = codec.parse(FORMS[form]), codec.parse(_ONE)
    assert pieces.static_routes == whole.static_routes
    assert pieces.dropped_tier3_sections == whole.dropped_tier3_sections


@pytest.mark.parametrize("form", sorted(FORMS))
def test_every_block_writes_what_one_block_writes_on_every_target(form: str) -> None:
    codec = get_codec(XR)
    pieces, whole = codec.parse(FORMS[form]), codec.parse(_ONE)
    differ = [
        target for target in list_public_codecs()
        if get_codec(target).render(pieces) != get_codec(target).render(whole)
    ]
    assert differ == []


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_route_of_the_second_block_reaches_the_output(target: str) -> None:
    """Through the plan path, read as text: the route the first block
    does not state is in the output of every target that writes routes,
    on a line that is not a comment; a target with no VRF says it on a
    comment line instead, and writes it on none that is not.  A route
    found only in a comment would pass a search of the whole text."""
    job = run_plan_with_checked_names(
        get_codec(XR), get_codec(target), FORMS["two blocks"], port_rename_map={},
    )
    assert job.status is not MigrationJobStatus.failed, job.error
    output = job.rendered or ""
    if target in WRITES_NO_ROUTE:
        assert "198.51.100.0" not in output
        return
    assert _written(output, "198.51.100.0")
    if target in SAYS_A_VRF_ROUTE:
        assert not _written(output, "10.20.0.0")
        assert _said(output, "10.20.0.0")
    else:
        assert _written(output, "10.20.0.0")


def test_the_comment_check_fails_where_a_route_is_only_said() -> None:
    """The check is handed an output that says the route and writes
    it nowhere, and has to fail."""
    said_only = "! review: static route 10.20.0.0/16 in VRF CUST; not written\n"
    assert not _written(said_only, "10.20.0.0")
    assert _said(said_only, "10.20.0.0")
    assert _written(" ip route vrf CUST 10.20.0.0/16 192.0.2.252\n", "10.20.0.0")


def test_the_vrf_set_names_public_codecs_only() -> None:
    assert set(list_public_codecs()) >= SAYS_A_VRF_ROUTE | WRITES_NO_ROUTE
    assert not SAYS_A_VRF_ROUTE & WRITES_NO_ROUTE


def test_a_vrf_in_both_blocks_is_one_vrfs_routes() -> None:
    text = _HEAD + """router static
 vrf CUST
  address-family ipv4 unicast
   10.20.0.0/16 192.0.2.252
  !
 !
!
router static
 vrf CUST
  address-family ipv4 unicast
   10.30.0.0/16 192.0.2.251
  !
 !
!
"""
    assert _routes(text) == [
        ("CUST", "10.20.0.0/16", "192.0.2.252"),
        ("CUST", "10.30.0.0/16", "192.0.2.251"),
    ]
