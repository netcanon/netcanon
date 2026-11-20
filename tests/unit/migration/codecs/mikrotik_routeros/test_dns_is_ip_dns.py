"""RouterOS keeps its DNS servers in ``/ip dns``, and has no ``/system dns``.

MikroTik, DNS (https://help.mikrotik.com/docs/spaces/ROS/pages/37748767/DNS):
the menu is ``/ip dns``, and its example is ``/ip dns set
servers=1.1.1.1``.  Up to 0.7.7 the parser read DNS servers from a
``/system dns`` section only, which no RouterOS export holds -- so the
servers of every committed RouterOS input that has them were lost from
every output, in jobs that said nothing -- and the renderer wrote its
DNS servers under ``/system dns``, a menu the device does not have.

The committed inputs are read here by a reader of the test's own, not
by the parser, and every output is read as text.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_CAPTURES = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "mikrotik"
_SERVERS = re.compile(r"(?<![\w-])servers=(\S*)")
_ROS = get_codec("mikrotik_routeros")


def _text(*sections: str) -> str:
    return (
        "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n"
        "/system identity\nset name=m1\n"
        "/ip address\nadd address=192.0.2.1/24 interface=ether1\n"
        + "".join(section + "\n" for section in sections)
    )


def _dns_of(raw: str) -> list[str]:
    """The DNS servers of the main table *raw* states, read line by
    line: the last ``servers=`` of an ``/ip dns`` ``set`` line, each
    server without the ``@main`` it may carry, none of another VRF."""
    joined = re.sub(r"\\\r?\n[^\S\n]*", "", raw)
    section, servers = None, []
    for line in joined.splitlines():
        if line.startswith("/"):
            section = line.strip()
        elif section == "/ip dns" and line.startswith("set"):
            m = _SERVERS.search(line)
            if m:
                servers = [s for s in m.group(1).strip('"').split(",") if s]
    kept = []
    for server in servers:
        address, at, vrf = server.rpartition("@")
        if not at:
            kept.append(server)
        elif vrf == "main":
            kept.append(address)
    return kept


class TestTheParse:
    def test_ip_dns_is_read(self) -> None:
        tree = _ROS.parse(_text(
            "/ip dns", "set allow-remote-requests=yes servers=203.0.113.53,2001:db8::53",
        ))
        assert tree.dns_servers == ["203.0.113.53", "2001:db8::53"]

    def test_a_later_set_is_the_list(self) -> None:
        tree = _ROS.parse(_text(
            "/ip dns", "set servers=203.0.113.1,203.0.113.2", "set servers=203.0.113.3",
        ))
        assert tree.dns_servers == ["203.0.113.3"]

    def test_system_dns_is_no_menu_of_routeros(self) -> None:
        tree = _ROS.parse(_text("/system dns", "set servers=203.0.113.53"))
        assert tree.dns_servers == []

    def test_every_committed_input_keeps_its_servers(self) -> None:
        stated = 0
        for index, capture in enumerate(sorted(_CAPTURES.iterdir())):
            raw = capture.read_text(encoding="utf-8", errors="replace")
            expected = _dns_of(raw)
            assert _ROS.parse(raw).dns_servers == expected, index
            stated += len(expected)
        assert stated, "no committed RouterOS input states a DNS server"


def _job(source: str, text: str, target: str):
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, f"{source} -> {target}: {job.error}"
    return job


def _block(rendered: str) -> list[str]:
    """The lines of the output's ``/ip dns`` section."""
    lines = rendered.splitlines()
    start = lines.index("/ip dns") + 1
    end = next(
        (i for i in range(start, len(lines)) if lines[i].startswith("/")), len(lines),
    )
    return [line for line in lines[start:end] if line]


class TestTheOutput:
    def test_the_renderer_writes_ip_dns(self) -> None:
        out = _ROS.render(CanonicalIntent(dns_servers=["203.0.113.1", "203.0.113.2"]))
        assert "/system dns" not in out
        assert _block(out) == ["set servers=203.0.113.1,203.0.113.2"]
        assert _ROS.parse(out).dns_servers == ["203.0.113.1", "203.0.113.2"]

    @pytest.mark.parametrize("source", [
        ("cisco_iosxe_cli", "hostname r1\n!\nip name-server 203.0.113.1 203.0.113.2\n!\nend\n"),
        ("mikrotik_routeros", _text("/ip dns", "set servers=203.0.113.1,203.0.113.2")),
    ], ids=lambda s: s[0])
    def test_onto_routeros(self, source: tuple[str, str]) -> None:
        rendered = _job(source[0], source[1], "mikrotik_routeros").rendered
        assert "/system dns" not in rendered
        assert _block(rendered) == ["set servers=203.0.113.1,203.0.113.2"]

    @pytest.mark.parametrize("target", [
        c for c in list_public_codecs()
        if get_codec(c).capabilities.classify("/system/dns-server") == "supported"
    ])
    def test_onto_every_codec_that_writes_a_server(self, target: str) -> None:
        rendered = _job(
            "mikrotik_routeros", _text("/ip dns", "set servers=203.0.113.53"), target,
        ).rendered
        assert re.search(r"(?<![\d.])203\.0\.113\.53(?![\d.])", rendered), target
