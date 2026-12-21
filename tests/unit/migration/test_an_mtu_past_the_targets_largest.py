"""An MTU the target does not take is written as the largest it takes,
and said.

HPE's command reference gives AOS-CX 9198 bytes at most, for ``mtu`` and
for ``ip mtu``, and Arista's user manual gives EOS 9214.  An NX-OS or an
OS10 config states 9216 as a matter of course, and both codecs wrote the
number as it stood: a line the switch refuses, after which the interface
has its default of 1500, in jobs that said ``completed``.

What a line may hold is typed here, from the vendors' pages
(``docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md``), and
read from the output's text: a codec's own parser takes any number.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVlan,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.services.migration_pipeline import run_plan_with_checked_names

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "real"

#: The largest number each statement takes, from the vendor's page.
LARGEST = {
    ("aruba_aoscx", "mtu"): 9198,
    ("aruba_aoscx", "ip mtu"): 9198,
    ("arista_eos", "mtu"): 9214,
}

_LINE = re.compile(r"^\s+((?:ip |ipv6 )?mtu) (\d+)$")


def _stanzas(text: str) -> dict[str, list[str]]:
    """The lines under each ``interface`` line of *text*."""
    found: dict[str, list[str]] = {}
    name = None
    for line in text.splitlines():
        if line.startswith("interface "):
            name = line[len("interface "):]
            found[name] = []
        elif line[:1].isspace() and name is not None:
            found[name].append(line.strip())
        else:
            name = None
    return found


def _rendered(target: str, name: str, **fields: Any) -> list[str]:
    """The lines of the interface *name* in *target*'s output."""
    tree = CanonicalIntent(
        hostname="s1",
        vlans=[CanonicalVlan(id=30, name="v30")],
        interfaces=[CanonicalInterface(name=name, **fields)],
    )
    return _stanzas(get_codec(target).render(tree))[name]


_ADDRESS = [CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)]


@pytest.mark.parametrize("name, fields, lines", [
    ("1/1/1", {"mtu": 9216}, ["mtu 9198"]),
    ("1/1/1", {"mtu": 9216, "ipv4_addresses": _ADDRESS}, ["mtu 9198", "ip mtu 9198"]),
    ("1/1/1.30", {"mtu": 9216, "ipv4_addresses": _ADDRESS}, ["ip mtu 9198"]),
    ("vlan30", {"mtu": 9216, "ipv4_addresses": _ADDRESS}, ["ip mtu 9198"]),
    ("vlan30", {"mtu": 9216}, ["ip mtu 9198"]),
    ("lag 1", {"mtu": 9216}, ["mtu 9198"]),
], ids=["port", "routed port", "sub-interface", "VLAN interface", "VLAN interface with no address", "LAG"])
def test_aos_cx_is_given_9198_and_a_line_says_the_sources_size(
    name: str, fields: dict[str, Any], lines: list[str],
) -> None:
    written = _rendered("aruba_aoscx", name, **fields)
    assert [ln for ln in written if "mtu" in ln.split()] == lines, written
    said = [ln for ln in written if ln.startswith("! review: ")]
    assert len(said) == 1 and "9216" in said[0] and "9198" in said[0], written
    # The line stands above the size it speaks of.
    assert written.index(said[0]) < written.index(lines[0])


@pytest.mark.parametrize("name", ["Ethernet1", "Vlan30", "Port-Channel1"])
def test_eos_is_given_9214_and_a_line_says_the_sources_size(name: str) -> None:
    written = _rendered("arista_eos", name, mtu=9216)
    assert [ln for ln in written if ln.startswith("mtu ")] == ["mtu 9214"], written
    said = [ln for ln in written if ln.startswith("! review: ")]
    assert len(said) == 1 and "9216" in said[0] and "9214" in said[0], written


@pytest.mark.parametrize("target, name, largest", [
    ("aruba_aoscx", "1/1/1", 9198),
    ("arista_eos", "Ethernet1", 9214),
])
def test_the_largest_itself_is_written_as_it_is(target: str, name: str, largest: int) -> None:
    written = _rendered(target, name, mtu=largest)
    assert f"mtu {largest}" in written
    assert not [ln for ln in written if "review:" in ln], written
    past = _rendered(target, name, mtu=largest + 1)
    assert f"mtu {largest}" in past
    assert [ln for ln in past if "review:" in ln], past


def test_an_ip_mtu_past_the_largest_is_said_under_a_payload_that_is_not() -> None:
    written = _rendered("aruba_aoscx", "1/1/1", mtu=9000, ip_mtu=9216, ipv4_addresses=_ADDRESS)
    assert "mtu 9000" in written and "ip mtu 9198" in written, written
    assert len([ln for ln in written if "review:" in ln]) == 1, written


@pytest.mark.parametrize("target, name, largest", [
    ("aruba_aoscx", "loopback 0", 9198),
    ("arista_eos", "Loopback0", 9214),
])
def test_a_loopback_is_on_no_link_and_nothing_is_said(target: str, name: str, largest: int) -> None:
    written = _rendered(target, name, mtu=9216)
    assert f"mtu {largest}" in written, written
    assert not [ln for ln in written if "review:" in ln], written


@pytest.mark.parametrize("target", ["aruba_aoscx", "arista_eos"])
def test_the_job_is_partial_and_names_the_interface(target: str) -> None:
    source = (
        "!Command: show running-config\n"
        "version 9.3(5) Bios:version\n"
        "hostname s1\n"
        "interface Ethernet1/1\n"
        "  no switchport\n"
        "  mtu 9216\n"
        "  ip address 192.0.2.1/24\n"
        "  no shutdown\n"
    )
    job = run_plan_with_checked_names(
        get_codec("cisco_nxos"), get_codec(target), source, port_rename_map={},
    )
    assert job.status.value == "partial", job.warnings
    said = [w for w in job.warnings if "9216" in w]
    assert len(said) == 1 and "interface " in said[0], job.warnings
    small = run_plan_with_checked_names(
        get_codec("cisco_nxos"), get_codec(target), source.replace("9216", "9000"), port_rename_map={},
    )
    assert small.status.value == "completed", small.warnings


@functools.cache
def _outputs(target: str) -> dict[str, str]:
    """The output for *target* of every committed input."""
    return {
        f"{folder}/{path.name}": run_plan_with_checked_names(
            get_codec(codec), get_codec(target),
            path.read_text(encoding="utf-8", errors="replace"),
            port_rename_map={},
        ).rendered or ""
        for folder, codec in sorted(DIR_TO_CODEC_NAME.items())
        for path in sorted((FIXTURES / folder).glob("*"))
        if path.is_file()
    }


@pytest.mark.parametrize("target", ["aruba_aoscx", "arista_eos"])
def test_no_output_of_a_committed_input_has_a_size_the_target_does_not_take(target: str) -> None:
    outputs = _outputs(target)
    sizes = [
        (where, name, m[1], int(m[2]))
        for where, text in outputs.items()
        for name, lines in _stanzas(text).items()
        for m in (_LINE.match(" " + ln) for ln in lines) if m
    ]
    # The inputs do hold sizes past the largest: the check has work.
    assert sum(size == LARGEST[target, "mtu"] for _, _, stmt, size in sizes if stmt == "mtu") >= 3
    assert [row for row in sizes if row[3] > LARGEST[target, row[2]]] == []
