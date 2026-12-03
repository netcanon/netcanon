"""A VyOS trap target is written, and read back.

Up to 0.8.1 the VyOS codec wrote no ``service snmp trap-target`` and its
parser read none: every trap host of another vendor was dropped onto
VyOS (declared lossy), and a VyOS source's trap targets were in no
output and no row.  VyOS takes ``trap-target <address> { community <c>
}`` (vyos-1x ``service_snmp.xml.in``: an ``ip-address`` tag node with a
``community`` and a ``port`` leaf), refuses a trap target with no
community at commit (``service_snmp.py``), and writes the community as
it stands into ``snmpd.conf``'s ``trap2sink`` line.  So the renderer
writes a host that is an address and a community that is one word, and
a comment for anything else: no community is made up.

Each target's output is read here as text, and with the VyOS parser;
each check is handed the defect it is for.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import render as vyos_render

pytestmark = pytest.mark.unit

VYOS = get_codec("vyos")

#: A VyOS config as ``show configuration`` prints it, typed by hand.
CURLY = """\
service {
    snmp {
        community fakeCommA {
            authorization ro
        }
        trap-target 192.0.2.20 {
            community fakeCommA
        }
        trap-target 2001:db8::20 {
            community fakeCommA
            port 1162
        }
    }
}
system {
    host-name v1
}
"""

#: The same, in the set form, with a host stated twice and an SNMPv3
#: trap target, which is not a v1/v2c host.
SET_FORM = """\
set system host-name v1
set service snmp community fakeCommA authorization ro
set service snmp trap-target 192.0.2.20 community fakeCommA
set service snmp trap-target 2001:db8::20 community fakeCommA
set service snmp trap-target 2001:db8::20 port 1162
set service snmp v3 trap-target 192.0.2.30 user fakeUser
"""

HOSTS = ["192.0.2.20", "2001:db8::20"]


def _tree(hosts: list[str], community: str = "fakeCommA") -> CanonicalIntent:
    return CanonicalIntent(
        source_vendor="cisco_iosxe_cli",
        hostname="r1",
        snmp=CanonicalSNMP(
            communities=[CanonicalSNMPCommunity(community=community)] if community else [],
            trap_hosts=hosts,
        ),
    )


def _blocks(out: str) -> dict[str, list[str]]:
    """Each ``trap-target <address> { ... }`` block of *out* by its
    address, read from the text: the statements up to its closing brace."""
    lines = [ln.strip() for ln in out.splitlines()]
    found: dict[str, list[str]] = {}
    for i, line in enumerate(lines):
        if line.startswith("trap-target ") and line.endswith(" {"):
            host = line[len("trap-target "):-2]
            body = []
            for inner in lines[i + 1:]:
                if inner == "}":
                    break
                body.append(inner)
            assert host not in found, host
            found[host] = body
    return found


@pytest.mark.parametrize("text", [CURLY, SET_FORM], ids=["curly", "set"])
def test_each_form_reads_each_trap_target_once(text: str) -> None:
    tree = VYOS.parse(text)
    assert tree.snmp is not None
    assert [h.address for h in tree.snmp.trap_hosts] == HOSTS
    assert [c.community for c in tree.snmp.communities] == ["fakeCommA"]


def test_a_bare_trap_target_is_read() -> None:
    """VyOS's own guide shows the leaf with nothing under it."""
    tree = VYOS.parse(
        "set system host-name v1\nset service snmp trap-target 203.0.113.10\n"
    )
    assert tree.snmp is not None
    assert [h.address for h in tree.snmp.trap_hosts] == ["203.0.113.10"]


def _check_written(out: str) -> None:
    assert _blocks(out) == {host: ["community fakeCommA"] for host in HOSTS}


def test_each_host_is_written_with_the_first_community() -> None:
    _check_written(VYOS.render(_tree(HOSTS)))


def test_the_written_check_fails_when_no_trap_target_is_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(vyos_render, "_render_trap_targets", lambda snmp: [])
    with pytest.raises(AssertionError):
        _check_written(VYOS.render(_tree(HOSTS)))


def test_a_vyos_config_comes_back_as_it_went() -> None:
    tree = VYOS.parse(CURLY)
    again = VYOS.parse(VYOS.render(tree))
    assert again.snmp is not None
    assert [h.address for h in again.snmp.trap_hosts] == HOSTS


def test_a_host_of_another_vendor_reaches_vyos_and_comes_back() -> None:
    source = get_codec("cisco_iosxe_cli").parse(
        "hostname r1\n"
        "snmp-server community fakeCommA RO\n"
        "snmp-server host 192.0.2.20 version 2c fakeCommA\n"
    )
    out = VYOS.render(source)
    assert _blocks(out) == {"192.0.2.20": ["community fakeCommA"]}
    back = VYOS.parse(out)
    assert back.snmp is not None
    assert [h.address for h in back.snmp.trap_hosts] == ["192.0.2.20"]


def test_a_vyos_host_reaches_another_vendor() -> None:
    out = get_codec("cisco_iosxe_cli").render(VYOS.parse(CURLY))
    lines = [ln for ln in out.splitlines() if "192.0.2.20" in ln]
    assert lines and all("fakeCommA" in ln and not ln.startswith("!") for ln in lines), lines


def _comment_only(out: str, host: str) -> list[str]:
    """The lines of *out* that name *host*; each must be a comment."""
    named = [ln.strip() for ln in out.splitlines() if host in ln]
    assert named and all(ln.startswith("/*") and ln.endswith("*/") for ln in named), named
    return named


def test_with_no_community_a_host_is_a_review_comment() -> None:
    out = VYOS.render(_tree(["192.0.2.20"], community=""))
    assert _blocks(out) == {}
    (line,) = _comment_only(out, "192.0.2.20")
    assert line.startswith("/* service snmp trap-target 192.0.2.20 -- review: ")
    assert "public" not in out


def test_a_community_with_white_space_is_left_out() -> None:
    out = VYOS.render(_tree(["192.0.2.20"], community="fake comm"))
    assert _blocks(out) == {}
    _comment_only(out, "192.0.2.20")
    assert "fake comm" not in out


def test_a_host_that_is_not_an_address_is_left_out() -> None:
    out = VYOS.render(_tree(["traps.example.net"]))
    assert _blocks(out) == {}
    assert "traps.example.net" not in out
    said = [ln.strip() for ln in out.splitlines() if "trap-target" in ln]
    assert len(said) == 1 and said[0].startswith("/* service snmp trap-target -- review: ")


def test_the_comment_check_fails_when_the_host_is_written_bare() -> None:
    with pytest.raises(AssertionError):
        _comment_only("        trap-target 192.0.2.20 {\n        }\n", "192.0.2.20")
