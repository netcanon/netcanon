"""``interface management`` under ``ip vrf management`` is said.

By Dell's steps (read as a search excerpt) that line puts the management
port in the VRF.  It is not read, so the output has the port in one routing
table with the front ports.
"""
from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_HEAD = "! Version 10.5.4.0\nhostname sw\n!\nip vrf default\n!\n"
_PORT = "interface mgmt1/1/1\n no shutdown\n ip address 192.0.2.5/24\n!\n"
_ROW = (
    "ip vrf interface: {} line(s) that put an interface in a VRF from the VRF's side "
    "(`interface management` under `ip vrf management`) are not read -- check which VRF "
    "the interface is in in the output; the job is partial for this"
)


@pytest.mark.parametrize("stanza, lines", [
    ("ip vrf management\n interface management\n!\n", 1),
    ("ip vrf management\n\n  Interface Management\n!\n", 1),
    ("ip vrf management\n\tinterface management\n!\n", 1),
    ("ip vrf management\n interface management\n!\nip vrf BLUE\n interface vlan10\n!\n", 2),
    ("ip vrf management\n!\n", 0),
    ("ip vrf management\n description an interface\n!\n", 0),
    # Under another header, or under none.
    ("ip vrf management\n!\n interface management\n!\n", 0),
    ("policy-map type qos P\n interface management\n!\n", 0),
])
def test_the_line_is_one_row(stanza: str, lines: int) -> None:
    tree = get_codec("dell_os10").parse(_HEAD + stanza + _PORT)
    said = [r for r in tree.dropped_tier3_sections if r.startswith("ip vrf interface")]
    assert said == ([_ROW.format(lines)] if lines else [])
    assert [i.name for i in tree.interfaces] == ["mgmt1/1/1"]


@pytest.mark.parametrize("target", ["arista_eos", "aruba_aoscx", "cisco_iosxr", "cisco_nxos", "dell_os10"])
@pytest.mark.parametrize("under, status", [
    ("", "completed"), (" interface management\n", "partial"),
])
def test_the_row_holds_the_job(target: str, under: str, status: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("dell_os10"), get_codec(target),
        f"{_HEAD}ip vrf management\n{under}!\n{_PORT}", port_rename_map={},
    )
    assert job.status.value == status
