"""``mgmt0`` is read in VRF ``management``, with or without the line.

Cisco's guide: "The mgmt 0 interface cannot be assigned to another VRF", and
NX-OS "creates the default and management VRFs by default".  Where a port
with no ``vrf member`` line is, the guide does not say: it is inferred.
"""
from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_text

_LINE = "  vrf member management\n"
_ADDRESS = "  ip address 192.0.2.5/24\n"
_CONTEXT = "vrf context management\n"
_ROUTE = "  ip route 0.0.0.0/0 192.0.2.1\n"


def _config(*port: str, ahead: str = "") -> str:
    return (
        f"hostname sw\n{ahead}interface mgmt0\n{''.join(port)}"
        "interface Ethernet1/1\n  no switchport\n  ip address 198.51.100.1/24\n"
    )


def _job(text: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec("cisco_nxos"), get_codec(target), text, port_rename_map={},
    )


@pytest.mark.parametrize("port, ahead, vrf, records", [
    ((_ADDRESS,), "", "management", ["management"]),
    (("  ip address dhcp\n",), "", "management", ["management"]),
    (("  ipv6 address 2001:db8::5/64\n",), "", "management", ["management"]),
    ((), _CONTEXT + _ROUTE, "management", ["management"]),
    ((_LINE, _ADDRESS), "", "management", ["management"]),
    ((_LINE,), "", "management", ["management"]),
    ((_LINE, _ADDRESS), _CONTEXT, "management", ["management"]),
    # Nothing says anything of the VRF.
    ((), "", "", []),
    (("  description spare\n",), "", "", []),
    # What the config states wins, whether or not a switch takes it.
    (("  vrf member OTHER\n", _ADDRESS), "", "OTHER", []),
])
def test_the_vrf_the_port_is_read_in(
    port: tuple[str, ...], ahead: str, vrf: str, records: list[str],
) -> None:
    tree = get_codec("cisco_nxos").parse(_config(*port, ahead=ahead))
    assert {i.name: i.vrf for i in tree.interfaces} == {"mgmt0": vrf, "Ethernet1/1": ""}
    assert [r.name for r in tree.routing_instances] == records


def test_a_port_written_in_another_case_is_the_port() -> None:
    text = f"hostname sw\ninterface Mgmt0\n{_ADDRESS}"
    assert [i.vrf for i in get_codec("cisco_nxos").parse(text).interfaces] == ["management"]


@pytest.mark.parametrize("port, unstated", [((_ADDRESS,), True), ((_LINE, _ADDRESS), False)])
def test_whether_a_line_named_the_vrf_is_kept(port: tuple[str, ...], unstated: bool) -> None:
    tree = get_codec("cisco_nxos").parse(_config(*port))
    assert tree.interfaces[0]._vrf_unstated is unstated


@pytest.mark.parametrize("target, declared, on_the_port", [
    ("arista_eos", "vrf instance management\n", "interface Management1\n   vrf management\n"),
    ("cisco_iosxr", "vrf management\n", "interface MgmtEth0/RP0/CPU0/0\n vrf management\n"),
    ("cisco_nxos", "vrf context management\n", "interface mgmt0\n  vrf member management\n"),
    ("dell_os10", "ip vrf management\n", " ip vrf forwarding management\n"),
])
@pytest.mark.parametrize("port", [(_ADDRESS,), (_LINE, _ADDRESS)])
def test_an_output_declares_the_vrf_its_port_names(
    target: str, declared: str, on_the_port: str, port: tuple[str, ...],
) -> None:
    job = _job(_config(*port), target)
    assert f"\n{declared}" in f"\n{job.rendered}"
    assert on_the_port in job.rendered.replace("  no shutdown\n", "").replace(" no shutdown\n", "")
    assert job.status.value == "completed"


@pytest.mark.parametrize("target", ["fortigate_cli", "opnsense"])
def test_a_target_with_no_vrf_has_the_loss_in_its_list(target: str) -> None:
    job = _job(_config(_ADDRESS), target)
    assert "/routing-instances/instance" in [u.path for u in job.validation.unsupported_paths]
    assert job.status.value == "partial"


def test_onto_aoscx_a_port_with_no_line_is_in_the_vrf_of_its_own() -> None:
    job = _job(_config(_ADDRESS, ahead=_CONTEXT + _ROUTE), "aruba_aoscx")
    assert "    ip static 192.0.2.5/24\n    default-gateway 192.0.2.1\n" in job.rendered
    assert "management" not in job.rendered and "review" not in job.rendered
    assert job.status.value == "completed"


def test_onto_aoscx_a_vrf_the_config_names_is_kept_and_said() -> None:
    job = _job(_config(_LINE, _ADDRESS), "aruba_aoscx")
    assert "    vrf attach management\n" in job.rendered
    assert "review: AOS-CX has a VRF of its own" in job.rendered
    assert job.status.value == "partial"


def test_onto_aoscx_a_vrf_that_holds_more_does_not_move() -> None:
    text = _config(_ADDRESS).replace("  no switchport\n", "  no switchport\n  vrf member management\n")
    job = _job(text, "aruba_aoscx")
    assert job.rendered.count("    vrf attach management\n") == 2
    assert job.status.value == "partial"


class TestTheSanitiser:
    @pytest.mark.parametrize("port", [(_ADDRESS,), (_LINE, _ADDRESS)])
    @pytest.mark.parametrize("ahead", ["", _CONTEXT, _CONTEXT + _ROUTE])
    def test_the_platforms_name_stays(self, port: tuple[str, ...], ahead: str) -> None:
        text = _config(*port, ahead="vrf context Tenant_A\n" + ahead)
        given = sanitize_text(text, "cisco_nxos")
        assert not [s for s in given.substitutions if s.original == "management"]
        assert "Tenant_A" not in given.sanitized_text
        lines = given.sanitized_text.splitlines()
        assert [line for line in lines if line.startswith("vrf context")] == [
            "vrf context vrf-1", "vrf context management",
        ]
        stanza = given.sanitized_text.split("interface mgmt0\n")[1].split("interface ")[0]
        assert "  vrf member management\n" in stanza

    @pytest.mark.parametrize("name", ["management-Tenant_A", "Tenant_A-management", "management2"])
    def test_a_name_that_holds_it_is_the_operators(self, name: str) -> None:
        text = _config(_ADDRESS).replace("  no switchport\n", f"  no switchport\n  vrf member {name}\n")
        given = sanitize_text(f"vrf context {name}\n{text}", "cisco_nxos").sanitized_text
        assert name not in given
        assert "vrf context vrf-1\n" in given and "  vrf member vrf-1\n" in given

    def test_the_same_name_on_eos_is_the_operators(self) -> None:
        given = sanitize_text(
            "hostname sw\n!\nvrf instance management\n!\ninterface Management1\n"
            "   vrf management\n   ip address 192.0.2.5/24\n!\nend\n", "arista_eos",
        ).sanitized_text
        assert "   vrf vrf-1\n" in given and "vrf management" not in given


def test_onto_aoss_the_port_is_apart_without_it() -> None:
    # Alone: AOS-S has no name for ``Ethernet1/1``, which is another reason.
    text = f"hostname sw\ninterface mgmt0\n{_ADDRESS}"
    assert _job(text, "aruba_aoss").status.value == "completed"
