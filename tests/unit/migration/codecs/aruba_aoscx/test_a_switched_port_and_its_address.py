"""A port that switches and holds an address is said, not emptied, on AOS-CX.

The tree can say both of one interface: two committed inputs have one
(an IOS-XE trunk and an AOS-S access port, each with an address).  Under a
name the AOS-CX classifier reads as a port or a LAG -- which an entry of
the port map gives it (``{"A1": "1/1/49"}``) -- the renderer wrote it as a
switched port (``no routing`` and its VLAN lines) and left its address out
with nothing said, in a job that could say ``completed``.

HPE's ``ip address`` page for AOS-CX: "Sets an IPv4 address for the
current layer 3 interface"; its ``routing`` page: the ``no`` form makes
the interface a layer 2 one.  No HPE page found says what the switch does
with an address typed on a layer 2 interface.  So the port is written as
the tree says it switches, with its VLANs; a ``! review:`` line in its
stanza gives the address, the job's warnings restate it, and the job is
not ``completed``.  The output is read here as text and with the AOS-CX
parser, and each check is handed a job with the defect it is for.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from types import SimpleNamespace

import pytest

from netcanon.migration._said import said_while_rendering
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSCX = get_codec("aruba_aoscx")
FIXTURES = Path(__file__).resolve().parents[4] / "fixtures"
_SUFFIXES = {".txt", ".cfg", ".xml", ".conf", ".rsc", ".set"}

#: The port each such interface is sent to by an entry: a name the
#: AOS-CX classifier reads as a port.
_TO = "1/1/49"

#: The committed inputs' interfaces that switch and hold an address,
#: typed by hand: (source codec, interface name, mode).
_EXPECTED = {
    ("cisco_iosxe_cli", "Ethernet0", "trunk"),
    ("aruba_aoss", "A1", "access"),
}


@cache
def _found() -> dict[tuple[str, str, str], tuple[str, list[str]]]:
    """Each committed input's interface that switches and holds an
    address: ``(codec, name, mode)`` to the input's text and the
    interface's addresses as ``<ip>/<length>``."""
    public = set(list_public_codecs())
    found: dict[tuple[str, str, str], tuple[str, list[str]]] = {}
    for tier in ("real", "synthetic"):
        for folder in sorted((FIXTURES / tier).iterdir()):
            codec = DIR_TO_CODEC_NAME.get(folder.name)
            if codec not in public:
                continue
            for path in sorted(folder.rglob("*")):
                if path.suffix not in _SUFFIXES or not path.is_file():
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                try:
                    tree = get_codec(codec).parse(text)
                except Exception:
                    continue
                for iface in tree.interfaces:
                    held = [f"{a.ip}/{a.prefix_length}" for a in iface.ipv4_addresses]
                    held += [f"{a.ip}/{a.prefix_length}" for a in iface.ipv6_addresses]
                    if iface.switchport_mode in ("access", "trunk") and held:
                        found[(codec, iface.name, iface.switchport_mode)] = (text, held)
    return found


def _stanza(text: str, name: str) -> list[str]:
    lines = text.splitlines()
    start = lines.index(f"interface {name}")
    body = []
    for line in lines[start + 1:]:
        if not line.startswith(" "):
            break
        body.append(line.strip())
    return body


def _problems(job, port: str, mode: str, addresses: list[str]) -> list[str]:
    """What the job shows that it must not, as complaints; ``[]`` when
    it shows none.  Read from the output's text, the output parsed with
    the AOS-CX parser, the job's warnings and its status."""
    problems: list[str] = []
    body = _stanza(job.rendered, port)
    if "no routing" not in body:
        problems.append(f"{port} is not written as a switched port")
    if any(line.startswith(("ip address", "ipv6 address")) for line in body):
        problems.append(f"{port} is given an address beside no routing")
    said = [line for line in body if line.startswith("! review:")]
    for address in addresses:
        if not any(address in line for line in said):
            problems.append(f"no review line of {port} gives {address}")
        if not any(
            w.startswith(f"Review: interface {port} -- ") and address in w for w in job.warnings
        ):
            problems.append(f"no warning of the job gives {address} on {port}")
    back = {i.name: i for i in AOSCX.parse(job.rendered).interfaces}
    if port not in back or back[port].switchport_mode != mode:
        problems.append(f"{port} does not read back as a {mode} port")
    if job.status == MigrationJobStatus.completed:
        problems.append("the job says completed")
    return problems


def test_the_committed_inputs_are_the_ones_typed() -> None:
    assert set(_found()) == _EXPECTED


@pytest.mark.parametrize("key", sorted(_EXPECTED), ids=lambda k: f"{k[0]}-{k[1]}")
def test_under_an_aoscx_port_name_the_address_is_said(key) -> None:
    codec, name, mode = key
    text, addresses = _found()[key]
    job = run_plan_with_checked_names(
        get_codec(codec), AOSCX, text, port_rename_map={name: _TO},
    )
    assert job.port_renames[name] == _TO
    assert _problems(job, _TO, mode, addresses) == []


@pytest.mark.parametrize("key", sorted(_EXPECTED), ids=lambda k: f"{k[0]}-{k[1]}")
def test_each_check_fails_on_the_defect(key) -> None:
    """The job as it was made before: no review line in the stanza, no
    warning, and a status that could say ``completed``."""
    codec, name, mode = key
    text, addresses = _found()[key]
    job = run_plan_with_checked_names(
        get_codec(codec), AOSCX, text, port_rename_map={name: _TO},
    )
    defect = SimpleNamespace(
        rendered="\n".join(
            line for line in job.rendered.splitlines() if "! review: the source gives" not in line
        ),
        warnings=[w for w in job.warnings if not w.startswith(f"Review: interface {_TO} -- ")],
        status=MigrationJobStatus.completed,
    )
    problems = _problems(defect, _TO, mode, addresses)
    assert any("no review line" in p for p in problems)
    assert any("no warning" in p for p in problems)
    assert "the job says completed" in problems
    addressed = SimpleNamespace(
        rendered=job.rendered.replace(
            f"interface {_TO}\n", f"interface {_TO}\n    ip address {addresses[0]}\n", 1,
        ),
        warnings=job.warnings, status=job.status,
    )
    assert any("beside no routing" in p for p in _problems(addressed, _TO, mode, addresses))


def test_a_port_and_a_lag_by_hand() -> None:
    """Both families of address, on a port and on a LAG: each in the
    review line and in the warning, and no address line."""
    tree = CanonicalIntent(
        hostname="sw1",
        interfaces=[
            CanonicalInterface(
                name="1/1/6", switchport_mode="access", access_vlan=10,
                ipv4_addresses=[CanonicalIPv4Address(ip="10.0.0.2", prefix_length=30)],
                ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8::2", prefix_length=64)],
            ),
            CanonicalInterface(
                name="lag 1", switchport_mode="trunk", trunk_native_vlan=10,
                trunk_allowed_vlans=[10, 20],
                ipv4_addresses=[CanonicalIPv4Address(ip="10.0.1.2", prefix_length=30)],
            ),
        ],
    )
    with said_while_rendering() as said:
        out = AOSCX.render(tree)
    port = _stanza(out, "1/1/6")
    assert port[:3] == ["no shutdown", "no routing", "vlan access 10"]
    assert port[3].startswith("! review: the source gives 1/1/6 the address 10.0.0.2/30, 2001:db8::2/64 ")
    lag = _stanza(out, "lag 1")
    assert "no routing" in lag and "vlan trunk allowed 10,20" in lag
    assert any(line.startswith("! review: the source gives lag 1 the address 10.0.1.2/30 ") for line in lag)
    for body in (port, lag):
        assert not any(line.startswith(("ip address", "ipv6 address")) for line in body)
    assert [w.split(" -- ")[0] for w in said] == ["Review: interface 1/1/6", "Review: interface lag 1"]


def test_a_switched_port_with_no_address_has_no_line() -> None:
    tree = CanonicalIntent(
        hostname="sw1",
        interfaces=[CanonicalInterface(name="1/1/6", switchport_mode="access", access_vlan=10)],
    )
    with said_while_rendering() as said:
        out = AOSCX.render(tree)
    assert _stanza(out, "1/1/6") == ["no shutdown", "no routing", "vlan access 10"]
    assert said == []
