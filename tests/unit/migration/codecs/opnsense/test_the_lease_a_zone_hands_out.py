"""The lease an OPNsense zone hands out is the lease of its pool.

OPNsense writes ``default-lease-time 7200;`` and ``max-lease-time
86400;`` at the top of its ``dhcpd.conf``, and a zone's own lines only
from a ``<defaultleasetime>`` or ``<maxleasetime>`` that is not empty
(``dhcpd_dhcp4_configure``, ``dhcpd.inc``); ISC dhcpd gives no lease
longer than the maximum in force.  Two defects followed.  The renderer
wrote a pool's lease as ``<defaultleasetime>`` alone, so a lease over a
day (a week, a lease that does not end) was a day on OPNsense; and the
parser read a zone that states no default lease as a day, where
OPNsense gives two hours.

And ISC dhcpd has no lease that does not end: it ends a lease of
0xffffffff seconds at ``MAX_TIME`` (``ack_lease()``, ``server/dhcp.c``,
4.4), on 2038-01-19, and tells the client the seconds until then.  The
output writes that number, the closest form there is, and says so.

What a zone hands out is read here from the XML by hand, with
OPNsense's two numbers typed out, not through the codec's parser.
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs import get_codec
from netcanon.migration.codecs.opnsense import OPNsenseCodec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: The top of OPNsense's ``dhcpd.conf``, typed by hand.
_OPNSENSE_DEFAULT = 7200
_OPNSENSE_LONGEST = 86400

_A_DAY = 86400
_FOREVER = 4294967295


def _handed_out(zone: ET.Element) -> int:
    """What the zone gives a client that asks for no lease: its
    default, or OPNsense's, no longer than its maximum, or OPNsense's.
    An empty element, or a ``0``, is not written by OPNsense."""

    def seconds(tag: str) -> int | None:
        text = (zone.findtext(tag) or "").strip()
        return int(text) if text.isdigit() and int(text) else None

    default = seconds("defaultleasetime") or _OPNSENSE_DEFAULT
    longest = seconds("maxleasetime") or _OPNSENSE_LONGEST
    return min(default, longest)


def _tree(lease: int) -> CanonicalIntent:
    return CanonicalIntent(
        source_vendor="test", source_format="test", hostname="r1",
        interfaces=[CanonicalInterface(
            name="igb1",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)],
        )],
        dhcp_servers=[CanonicalDHCPPool(
            interface="igb1", network="192.0.2.0/24", gateway="192.0.2.1",
            start_ip="192.0.2.100", end_ip="192.0.2.199", lease_time=lease,
        )],
    )


def _zone(text: str) -> ET.Element:
    """The one zone of *text*'s ``<dhcpd>``, its comments kept."""
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    dhcpd = ET.fromstring(text, parser=parser).find("dhcpd")
    assert dhcpd is not None
    (zone,) = [child for child in dhcpd if child.tag is not ET.Comment]
    return zone


def _comments(zone: ET.Element) -> list[str]:
    return [child.text.strip() for child in zone if child.tag is ET.Comment]


class TestTheOutput:

    @pytest.mark.parametrize("lease", [3600, _A_DAY, 7 * _A_DAY, _FOREVER])
    def test_the_zone_hands_out_the_pools_lease(self, lease: int) -> None:
        codec = OPNsenseCodec()
        tree = _tree(lease)
        text = codec.render(tree)
        zone = _zone(text)
        assert _handed_out(zone) == lease, ET.tostring(zone, encoding="unicode")
        said = [c for c in _comments(zone) if "OPNsense's own maximum" in c]
        warned = [w for w in codec.render_warnings(tree) if "OPNsense's own maximum" in w]
        # The comment is for the next save of the zone's page: the
        # output hands out the lease, and no warning holds the job.
        assert warned == []
        if lease > _A_DAY:
            assert zone.findtext("maxleasetime") == str(lease)
            assert zone.findtext("defaultleasetime") == str(lease)
            (comment,) = said
            assert comment.startswith("review:")
            assert "higher than the default lease time" in comment
        else:
            assert zone.find("maxleasetime") is None
            assert said == []
        # And it reads back as it was written, with no row of its own.
        intent = codec.parse(text)
        assert [p.lease_time for p in intent.dhcp_servers] == [lease]
        assert not any("leasetime" in row for row in intent.dropped_tier3_sections)


class TestALeaseThatDoesNotEnd:

    @pytest.mark.parametrize("lease", [3600, 7 * _A_DAY, _FOREVER - 1, _FOREVER])
    def test_the_output_says_what_dhcpd_makes_of_it(self, lease: int) -> None:
        codec = OPNsenseCodec()
        tree = _tree(lease)
        zone = _zone(codec.render(tree))
        said = [c for c in _comments(zone) if "2038-01-19" in c]
        warned = [w for w in codec.render_warnings(tree) if "2038-01-19" in w]
        if lease == _FOREVER:
            (comment,) = said
            assert comment.startswith("review: the lease of this pool does not end;")
            assert "has no lease that does not end" in comment
            (warning,) = warned
            assert warning.startswith("OPNsense DHCP pool igb1: its lease does not end;")
            assert warning.endswith("a review line in the output says so.")
        else:
            assert said == [] and warned == []
        # Written all the same, as the closest form there is.
        assert zone.findtext("defaultleasetime") == str(lease)

    def test_the_job_says_it(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec("opnsense"),
            _IOSXE.format(lease="infinite"), port_rename_map={}, force=True,
        )
        assert job.rendered is not None, job.error
        assert [w for w in job.warnings if "2038-01-19" in w], job.warnings


def _source(default: str | None, longest: str | None) -> str:
    """An OPNsense config of one zone whose lease elements are as given
    (``None``: no element)."""
    root = ET.fromstring(OPNsenseCodec().render(_tree(600)))
    zone = root.find("dhcpd")[0]
    for tag in ("defaultleasetime", "maxleasetime"):
        for element in zone.findall(tag):
            zone.remove(element)
    for tag, value in (("defaultleasetime", default), ("maxleasetime", longest)):
        if value is not None:
            ET.SubElement(zone, tag).text = value
    return ET.tostring(root, encoding="unicode")


class TestTheInput:

    @pytest.mark.parametrize(
        ("default", "longest", "row"),
        [
            (None, None, False),
            ("", "", False),
            ("0", None, False),
            ("600", None, False),
            (str(7 * _A_DAY), None, False),
            (str(7 * _A_DAY), str(7 * _A_DAY), False),
            ("7200", "86400", True),
            ("7200", "3600", False),
        ],
    )
    def test_the_pool_has_the_lease_the_zone_hands_out(
        self, default: str | None, longest: str | None, row: bool,
    ) -> None:
        text = _source(default, longest)
        intent = OPNsenseCodec().parse(text)
        (pool,) = intent.dhcp_servers
        assert pool.lease_time == _handed_out(_zone(text))
        # A maximum longer than the lease is the longest a client may
        # ask for, which the tree has no field for: its row says so.
        rows = [r for r in intent.dropped_tier3_sections if "<maxleasetime>" in r]
        assert bool(rows) is row, intent.dropped_tier3_sections


_IOSXE = """hostname r1
!
interface GigabitEthernet0/0/1
 ip address 192.0.2.1 255.255.255.0
!
ip dhcp pool users
 network 192.0.2.0 255.255.255.0
 default-router 192.0.2.1
 lease {lease}
!
end
"""


class TestThroughThePlan:

    @pytest.mark.parametrize(
        ("lease", "seconds"), [("7", 7 * _A_DAY), ("infinite", _FOREVER)],
    )
    def test_a_lease_over_a_day_onto_opnsense(self, lease: str, seconds: int) -> None:
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec("opnsense"),
            _IOSXE.format(lease=lease), port_rename_map={}, force=True,
        )
        assert job.rendered is not None, job.error
        assert _handed_out(_zone(job.rendered)) == seconds, job.rendered

    def test_a_zone_that_states_no_lease_onto_iosxe(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("opnsense"), get_codec("cisco_iosxe_cli"),
            _source(None, None), port_rename_map={}, force=True,
        )
        assert job.rendered is not None, job.error
        (pool,) = get_codec("cisco_iosxe_cli").parse(job.rendered).dhcp_servers
        assert pool.lease_time == _OPNSENSE_DEFAULT, job.rendered
