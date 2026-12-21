"""A BGP AS the IOS XR renderer makes up is said.

IOS XR keeps a VRF's route distinguisher under ``router bgp <asn> /
vrf <name> / rd <rd>``, so the renderer writes a ``router bgp`` block
to carry it.  The tree holds no BGP AS number: the block's AS is the
first RD administrator that is an AS number, and where every RD is
IP-based (``10.254.1.1:65102``, as on the committed vpnv4 PEs) it is
``65000``, a number the source never stated.  Up to 0.8.2 nothing said
so, and the job was ``completed``, from IOS XR onto IOS XR as well.  A
review line ahead of the block says it is a placeholder now, and the
job is ``partial``.  Each check is also handed the defect it is for.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.cisco_iosxr import render as xr_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

XR = "cisco_iosxr"

_IOS_XR = """hostname pe1
vrf CUST
 address-family ipv4 unicast
  import route-target
   65001:10
  !
  export route-target
   65001:10
  !
 !
!
interface GigabitEthernet0/0/0/1
 vrf CUST
 ipv4 address 10.1.0.1 255.255.255.0
!
router bgp 65001
 vrf CUST
  rd {rd}
  address-family ipv4 unicast
  !
 !
!
end
"""

#: The review line, typed by hand.
_SAID = (
    "! review: no route distinguisher names an AS number, and the tree "
    "holds none: the AS of router bgp 65000 is a placeholder, to be "
    "replaced with the router's own"
)

_JUNOS = """set system host-name pe1
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24
set routing-instances CUST instance-type vrf
set routing-instances CUST interface ge-0/0/1.0
set routing-instances CUST route-distinguisher {rd}
"""


def _job(source: str, text: str, rd: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(XR), text.format(rd=rd), port_rename_map={},
    )


def _block(rendered: str) -> list[str]:
    """The line before ``router bgp`` and the ``router bgp`` line."""
    lines = rendered.splitlines()
    at = next(n for n, line in enumerate(lines) if line.startswith("router bgp "))
    return lines[max(at - 1, 0):at + 1]


class TestAnIPBasedRD:
    @pytest.mark.parametrize(("source", "text"), [(XR, _IOS_XR), ("juniper_junos", _JUNOS)])
    def test_the_placeholder_is_said(self, source: str, text: str) -> None:
        job = _job(source, text, "10.254.1.1:65102")
        assert _block(job.rendered) == [_SAID, "router bgp 65000"]
        assert job.status == MigrationJobStatus.partial
        why = _SAID.split("review: ", 1)[1]
        assert f"Review: router bgp -- {why}." in job.warnings

    def test_the_rd_itself_is_written(self) -> None:
        job = _job(XR, _IOS_XR, "10.254.1.1:65102")
        assert "  rd 10.254.1.1:65102" in job.rendered.splitlines()


class TestAnASBasedRD:
    @pytest.mark.parametrize(("source", "text"), [(XR, _IOS_XR), ("juniper_junos", _JUNOS)])
    def test_the_rds_as_is_written_and_nothing_is_said(self, source: str, text: str) -> None:
        job = _job(source, text, "65001:10")
        assert _block(job.rendered)[-1] == "router bgp 65001"
        assert "placeholder" not in job.rendered
        assert job.status == MigrationJobStatus.completed

    def test_an_rd_of_65000_is_no_placeholder(self) -> None:
        job = _job(XR, _IOS_XR, "65000:10")
        assert _block(job.rendered)[-1] == "router bgp 65000"
        assert "placeholder" not in job.rendered
        assert job.status == MigrationJobStatus.completed


class TestTheChecksCanFail:
    def test_a_renderer_that_says_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(xr_render, "review", lambda why, where="": why)
        job = _job(XR, _IOS_XR, "10.254.1.1:65102")
        assert job.status == MigrationJobStatus.completed
        assert not any("placeholder" in warning for warning in job.warnings)

    def test_a_renderer_that_writes_a_placeholder_for_every_rd(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(xr_render, "_derive_bgp_asn", lambda _instances: "")
        job = _job(XR, _IOS_XR, "65001:10")
        assert _block(job.rendered) == [_SAID, "router bgp 65000"]
