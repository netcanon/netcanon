"""Where a translation's output is stored: under the device type of the
shipped device definition of its platform, with that definition's
extension, so that it sits beside such a device's backups and can be
compared with one.

The table in ``netcanon/api/routes/configs.py`` (``STORED_AS``) is held
to an account typed here by hand -- the definition file of each
platform -- and to those files as YAML, so that neither the table nor
this test is the other's oracle.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from netcanon.api.routes.configs import STORED_AS
from netcanon.migration.codecs.registry import get_codec, list_public_codecs

pytestmark = pytest.mark.unit

LIBRARY = Path(__file__).resolve().parents[3] / "netcanon" / "definitions" / "library"

#: The definition whose backups each adapter's output is the same kind of text as.
DEFINITION_OF = {
    "arista_eos": "arista/eos/4.32.yaml",
    "aruba_aoscx": "aruba/aos-cx/10.x.yaml",
    "aruba_aoss": "aruba/aos-s/16.x.yaml",
    "cisco_iosxe_cli": "cisco/ios-xe/17.x.yaml",
    "cisco_iosxr": "cisco/ios-xr/7.x.yaml",
    "cisco_nxos": "cisco/nx-os/10.x.yaml",
    "fortigate_cli": "fortigate/fortios/7.x.yaml",
    "juniper_junos": "juniper/junos/22.x.yaml",
    "mikrotik_routeros": "mikrotik/routeros/7.x.yaml",
    "opnsense": "opnsense/opnsense/25.x.yaml",
    "vyos": "vyos/vyos/1.x.yaml",
}

#: The adapters whose output is refused, and why.
NOT_STORED = {
    "cisco_iosxe": "it writes NETCONF XML; the Cisco definition backs up CLI text",
    "dell_os10": "no Dell OS10 device definition ships",
}


def _definition(codec: str) -> dict:
    return yaml.safe_load((LIBRARY / DEFINITION_OF[codec]).read_text(encoding="utf-8"))


def test_every_public_adapter_is_stored_or_named() -> None:
    assert set(STORED_AS) == set(DEFINITION_OF)
    assert not set(STORED_AS) & set(NOT_STORED)
    assert set(STORED_AS) | set(NOT_STORED) == set(list_public_codecs())


@pytest.mark.parametrize("codec", sorted(DEFINITION_OF))
def test_the_device_type_and_extension_are_the_definitions(codec: str) -> None:
    definition = _definition(codec)
    assert STORED_AS[codec] == (definition["type_key"], definition["file_extension"])


def test_the_extension_is_the_backups_where_the_download_differs() -> None:
    differ = {
        codec for codec in DEFINITION_OF
        if get_codec(codec).output_extension != _definition(codec)["file_extension"]
    }
    assert differ == {"fortigate_cli", "juniper_junos"}


def test_what_is_refused_has_no_definition_of_its_kind() -> None:
    assert not (LIBRARY / "dell").exists()
    assert not any(
        "os10" in path.as_posix().lower()
        for path in LIBRARY.rglob("*.yaml")
        if "model_families" not in path.parts and "target_profiles" not in path.parts
    )
    cisco = _definition("cisco_iosxe_cli")
    assert get_codec("cisco_iosxe").output_extension != cisco["file_extension"]
