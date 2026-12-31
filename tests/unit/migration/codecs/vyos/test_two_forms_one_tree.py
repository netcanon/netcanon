"""A VyOS config in set form is read as the same config in braces.

VyOS prints a config two ways: ``config.boot``, in braces, and ``show
configuration commands``, a ``set`` line a leaf.  VyOS's own example of
the second (https://docs.vyos.io/en/latest/cli.html) puts a leaf's value
in single quotes, and a tag value as well where the line ends at it:

    set interfaces ethernet eth0 address 'dhcp'
    set interfaces loopback 'lo'
    set system ntp server '0.pool.ntp.org'

The parser writes set lines out as braces before it reads them
(``_setform_to_brace``), with no schema: it knows a leaf by a list of
words.  Up to 0.7.7 ``name-server`` and ``domain-name`` were not on it,
so the DNS servers and the domain of a set form were blocks named by
the value and were lost from every output; and a tag value kept its
quotes, so every NTP server of such a printout was ``'0.pool.ntp.org'``
on every target, and ``loopback 'lo'`` an interface called ``'lo'``.

Every committed VyOS input is in braces.  Here each is written out as
set lines by a writer of the test's own -- as VyOS prints them, and as
an operator may type them, every value bare -- and the parses are held
equal, the Tier-3 rows included.  The writer is not the parser's: it
tells a leaf from a block by the braces, which a set line does not have.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_CAPTURES = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "vyos"
_VYOS = get_codec("vyos")


def _words(text: str) -> list[str]:
    """The words of a brace line, a quoted value one word without its
    quotes."""
    out, cur, quote = [], "", None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
            else:
                cur += ch
        elif ch in "\"'":
            quote = ch
        elif ch.isspace():
            if cur:
                out.append(cur)
                cur = ""
        else:
            cur += ch
    if cur:
        out.append(cur)
    return out


def _set_form(brace: str, *, printed: bool) -> str:
    """*brace* as set lines.  ``printed``: as VyOS prints them (a leaf's
    value, and a tag value the line ends at, in single quotes);
    otherwise every value bare."""
    def q(value: str) -> str:
        return f"'{value}'" if printed else value

    path: list[list[str]] = []
    held: list[int] = []
    out: list[str] = []
    in_comment = False
    for raw in brace.splitlines():
        s = raw.strip()
        if in_comment:
            in_comment = "*/" not in s
            continue
        if not s or s.startswith(("//", "#")):
            continue
        if s.startswith("/*"):
            in_comment = "*/" not in s
            continue
        above = [w for p in path for w in p]
        if s.endswith("}") and s[:-1].rstrip().endswith("{"):
            # A node with nothing under it, printed on one line.
            if held:
                held[-1] += 1
            w = _words(s[:-1].rstrip()[:-1])
            out.append("set " + " ".join(above + w[:1] + [q(v) for v in w[1:]]))
        elif s.endswith("{"):
            if held:
                held[-1] += 1
            path.append(_words(s[:-1]))
            held.append(0)
        elif s == "}":
            node = path.pop()
            if held.pop() == 0:
                above = [w for p in path for w in p]
                out.append("set " + " ".join(above + node[:1] + [q(w) for w in node[1:]]))
        else:
            if held:
                held[-1] += 1
            w = _words(s)
            out.append("set " + " ".join(above + w[:1] + [q(v) for v in w[1:]]))
    return "\n".join(out) + "\n"


def _tree(text: str) -> dict:
    """The parse of *text* but its release, which the brace form states
    in a trailing comment and no set line does."""
    tree = _VYOS.parse(text).model_dump()
    tree.pop("source_version")
    return tree


_INPUTS = sorted(p for p in _CAPTURES.iterdir() if p.is_file())


class TestEveryCommittedInput:
    @pytest.mark.parametrize("printed", [True, False], ids=["as-printed", "bare"])
    def test_its_set_form_is_the_same_tree(self, printed: bool) -> None:
        differ = []
        for index, capture in enumerate(_INPUTS):
            raw = capture.read_text(encoding="utf-8", errors="replace")
            assert not raw.lstrip().startswith("set "), index
            brace, lines = _tree(raw), _tree(_set_form(raw, printed=printed))
            differ += [(index, k) for k in brace if brace[k] != lines[k]]
        assert differ == []

    def test_the_comparison_has_something_to_compare(self) -> None:
        """Each field the mend is for is held by some committed input,
        so the comparison above is not of empty lists."""
        held = {"dns_servers": 0, "domain": 0, "ntp_servers": 0, "interfaces": 0}
        for capture in _INPUTS:
            tree = _VYOS.parse(capture.read_text(encoding="utf-8", errors="replace"))
            for field in held:
                held[field] += bool(getattr(tree, field))
        assert all(held.values()), held


#: Every kind of interface VyOS's guide has a page for.
_KINDS = (
    "bonding", "bridge", "dummy", "ethernet", "geneve", "input", "l2tpv3", "loopback",
    "macsec", "openvpn", "pppoe", "pseudo-ethernet", "sstpc", "tunnel", "virtual-ethernet",
    "vti", "vxlan", "wireguard", "wireless", "wwan",
)

#: What an interface of any kind may state.
_STATEMENTS = (
    "",
    "address 198.51.100.9/24",
    "address dhcp",
    "address dhcpv6",
    "disable",
    "address dhcp\ndisable",
    "description uplink",
    "ipv6 {\naddress {\nautoconf\n}\n}",
    "ipv6 {\naddress {\neui64 2001:db8::/64\n}\n}",
    "ipv6 {\naddress {\nno-default-link-local\n}\n}",
    "vif 10 {\naddress 198.51.100.9/24\n}",
    "vif 10 {\naddress dhcp\ndisable\n}",
    "vif-s 10 {\nvif-c 20 {\naddress dhcp\n}\n}",
    "vif 10 {\npppoe 0 {\nuser-id u\n}\n}",
    "peer a {\naddress 198.51.100.9\n}",
)


class TestEveryKindOfInterface:
    """The committed inputs have six kinds or so.  A kind the parser
    had no word for was read in the set form with its name as a node
    of its own, so a row that names the interface was there for one
    form and not for the other."""

    @pytest.mark.parametrize("printed", [True, False], ids=["as-printed", "bare"])
    @pytest.mark.parametrize("kind", _KINDS)
    def test_two_of_a_kind_are_the_same_tree(self, kind: str, printed: bool) -> None:
        for statement in _STATEMENTS:
            brace = (
                "interfaces {\nethernet eth9 {\naddress 192.0.2.1/24\n}\n"
                f"{kind} one1 {{\n{statement}\n}}\n{kind} two2 {{\naddress 203.0.113.9/24\n}}\n}}\n"
                "system {\nhost-name v1\n}\n"
            )
            assert _tree(_set_form(brace, printed=printed)) == _tree(brace), statement


_HEAD = "set system host-name 'v1'\nset interfaces ethernet eth0 address '192.0.2.1/24'\n"

#: Each form and what the tree holds for it, typed by hand.
_FORMS = [
    ("set system name-server '192.0.2.53'", "dns_servers", ["192.0.2.53"]),
    ("set system name-server 192.0.2.53", "dns_servers", ["192.0.2.53"]),
    ("set system domain-name 'example.net'", "domain", "example.net"),
    ("set system domain-name example.net", "domain", "example.net"),
    ("set system ntp server '0.pool.ntp.org'", "ntp_servers", ["0.pool.ntp.org"]),
    ("set service ntp server '192.0.2.123'", "ntp_servers", ["192.0.2.123"]),
    ("set service ntp server 192.0.2.123", "ntp_servers", ["192.0.2.123"]),
]


class TestEachForm:
    @pytest.mark.parametrize(("line", "field", "held"), _FORMS, ids=[f[0] for f in _FORMS])
    def test_the_parse(self, line: str, field: str, held) -> None:
        assert getattr(_VYOS.parse(_HEAD + line + "\n"), field) == held

    @pytest.mark.parametrize("quoted", ["'lo'", "lo"])
    def test_an_empty_loopback(self, quoted: str) -> None:
        tree = _VYOS.parse(_HEAD + f"set interfaces loopback {quoted}\n")
        assert [i.name for i in tree.interfaces] == ["eth0", "lo"]

    @pytest.mark.parametrize("quoted", ["'ops'", "ops"])
    def test_a_user(self, quoted: str) -> None:
        tree = _VYOS.parse(
            _HEAD + f"set system login user {quoted} authentication "
            "encrypted-password '$6$fake$hash'\n"
        )
        assert [u.name for u in tree.local_users] == ["ops"]

    @pytest.mark.parametrize("quoted", ["'blue'", "blue"])
    def test_a_vrf(self, quoted: str) -> None:
        tree = _VYOS.parse(_HEAD + f"set vrf name {quoted} table '100'\n")
        assert [r.name for r in tree.routing_instances] == ["blue"]


def _job(text: str, target: str):
    job = run_plan_with_checked_names(
        _VYOS, get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, f"vyos -> {target}: {job.error}"
    return job


_PRINTED = (
    _HEAD
    + "set system name-server '203.0.113.53'\n"
    + "set system ntp server '203.0.113.123'\n"
)


def _supported(xpath: str) -> list[str]:
    return [
        c for c in list_public_codecs()
        if get_codec(c).capabilities.classify(xpath) == "supported"
    ]


class TestTheOutput:
    @pytest.mark.parametrize("target", _supported("/system/dns-server"))
    def test_a_dns_server_reaches_the_output(self, target: str) -> None:
        rendered = _job(_PRINTED, target).rendered
        assert re.search(r"(?<![\d.])203\.0\.113\.53(?![\d.])", rendered), target

    @pytest.mark.parametrize("target", _supported("/system/ntp-server"))
    def test_an_ntp_server_reaches_the_output_without_its_quotes(self, target: str) -> None:
        rendered = _job(_PRINTED, target).rendered
        assert re.search(r"(?<![\d.'])203\.0\.113\.123(?![\d.'])", rendered), target
