"""An SNMP service OPNsense does not run gives a target no community.

OPNsense and pfSense keep the settings of a service whether it runs or
not.  The parser read ``<snmpd>`` with no look at its ``<enable>``, so
the two configs of OPNsense's own CARP guide -- ``<rocommunity>public``
and no ``<enable>``, SNMP off -- came out on every target as a
community ``public``: a switch that answered anyone who sends that word,
from a firewall that answered no one.  And it did not read
``<OPNsense><netsnmp>``, where OPNsense 19.1 and later keep SNMP (the
plugin ``os-net-snmp``), so of a firewall that does run it nothing was
carried.

Now the settings of the service that runs are read, and those of one
that does not are a row that says so, and no value of them.  The row is
one of :func:`.._tier3_detection.is_left_out_row`: a config that is
nothing else is not ``completed``.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import CanonicalSNMP, CanonicalSNMPCommunity
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

_OLD = (
    "<snmpd>{enable}<rocommunity>fakeOld</rocommunity><syslocation>fakeOldRoom</syslocation>"
    "<syscontact>fakeOldContact</syscontact><traphost>192.0.2.162</traphost></snmpd>"
)
_NEW = (
    "<OPNsense><netsnmp><general><enabled>{enabled}</enabled><community>fakeNew</community>"
    "<syslocation>fakeNewRoom</syslocation><syscontact>fakeNewContact</syscontact>"
    "</general></netsnmp></OPNsense>"
)
_OFF = "it is not enabled, so it answers no one"
_REPLACED = "which is its os-net-snmp plugin"


def _parsed(body: str) -> tuple[CanonicalSNMP | None, list[str]]:
    tree = get_codec("opnsense").parse(
        f"<opnsense><system><hostname>fw1</hostname></system>{body}</opnsense>",
    )
    return tree.snmp, tree.dropped_tier3_sections


def _read(snmp: CanonicalSNMP | None) -> tuple[list[str], str, str, list[str]] | None:
    if snmp is None:
        return None
    return (
        [community.community for community in snmp.communities], snmp.location, snmp.contact,
        [host.address for host in snmp.trap_hosts],
    )


_IS_OLD = (["fakeOld"], "fakeOldRoom", "fakeOldContact", ["192.0.2.162"])
_IS_NEW = (["fakeNew"], "fakeNewRoom", "fakeNewContact", [])


@pytest.mark.parametrize(
    ("body", "read", "said"),
    [
        (_OLD.format(enable="<enable/>"), _IS_OLD, []),
        (_OLD.format(enable="<enable>1</enable>"), _IS_OLD, []),
        # A flag of its presence, as a <dhcpd> zone's is.
        (_OLD.format(enable="<enable>0</enable>"), _IS_OLD, []),
        (_OLD.format(enable=""), None, [("disabled: snmpd", _OFF)]),
        (_NEW.format(enabled="1"), _IS_NEW, []),
        (_NEW.format(enabled="0"), None, [("disabled: OPNsense netsnmp general", _OFF)]),
        (_NEW.format(enabled=""), None, [("disabled: OPNsense netsnmp general", _OFF)]),
        (
            _NEW.format(enabled="1") + _OLD.format(enable="<enable/>"),
            _IS_NEW, [("disabled: snmpd", _REPLACED)],
        ),
        (
            _NEW.format(enabled="1") + _OLD.format(enable=""),
            _IS_NEW, [("disabled: snmpd", _REPLACED)],
        ),
        (
            _NEW.format(enabled="0") + _OLD.format(enable="<enable/>"),
            _IS_OLD, [("disabled: OPNsense netsnmp general", _OFF)],
        ),
        (
            _NEW.format(enabled="0") + _OLD.format(enable=""),
            None, [("disabled: OPNsense netsnmp general", _OFF), ("disabled: snmpd", _OFF)],
        ),
        # Nothing stated, nothing said.
        ("<snmpd><rocommunity/><syslocation/></snmpd>", None, []),
        ("<snmpd/>", None, []),
        ("<OPNsense><netsnmp><general><enabled>0</enabled></general></netsnmp></OPNsense>", None, []),
        ("<OPNsense><netsnmp><general><enabled>1</enabled></general></netsnmp></OPNsense>", None, []),
        ("<OPNsense><netsnmp/></OPNsense>", None, []),
    ],
    ids=[
        "old on", "old on, a 1", "old on, a 0", "old off", "new on", "new off", "new, no word",
        "both on", "new on, old off", "new off, old on", "both off", "old empty", "old bare",
        "new off and empty", "new on and empty", "new bare",
    ],
)
def test_the_settings_are_those_of_the_service_that_runs(
    body: str, read: tuple[list[str], str, str, list[str]] | None, said: list[tuple[str, str]],
) -> None:
    snmp, rows = _parsed(body)
    assert _read(snmp) == read
    assert len(rows) == len(said), rows
    for row, (path, why) in zip(rows, said, strict=True):
        assert row.startswith(f"{path} (") and why in row
        assert is_left_out_row(row)
        assert "fake" not in row and "192.0.2" not in row


def test_a_users_element_and_a_setting_not_read_are_rows() -> None:
    """The plugin's SNMPv3 users, and a setting of it nothing reads, are
    rows by their path, and no value of theirs is in one."""
    snmp, rows = _parsed(
        "<OPNsense><netsnmp><general><enabled>1</enabled><community>fakeNew</community>"
        "<listen>192.0.2.9</listen></general>"
        "<user><users><user><username>fakeV3</username><password>fakeV3Key</password>"
        "</user></users></user></netsnmp></OPNsense>",
    )
    assert _read(snmp) == (["fakeNew"], "", "", [])
    assert rows == ["<OPNsense><netsnmp><user>", "<OPNsense><netsnmp><general><listen>"]


def _snmpd_text(path) -> str:
    text = path.read_text(encoding="utf-8")
    return text[text.index("  <snmpd>"):text.index("</snmpd>")] if "  <snmpd>" in text else ""


_WITH_SNMPD = [path for codec, _, path in CAPTURES if codec == "opnsense" and _snmpd_text(path)]
_OFF_INPUTS = [path for path in _WITH_SNMPD if "<enable" not in _snmpd_text(path)]


def test_the_committed_inputs_with_snmp_off_are_two() -> None:
    """The check below is not run on nothing, and each of the inputs
    states a community and no ``<enable>``, by its text; the one other
    input with the element is the synthetic one, and it is enabled."""
    assert len(_OFF_INPUTS) == 2
    for path in _OFF_INPUTS:
        assert "<rocommunity>public</rocommunity>" in _snmpd_text(path)
    assert {path.name for path in _WITH_SNMPD} - {path.name for path in _OFF_INPUTS} == {
        "kitchen_sink.xml",
    }


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
@pytest.mark.parametrize("path", _OFF_INPUTS, ids=lambda path: path.stem)
def test_no_target_is_given_a_community_of_a_service_that_is_off(path, target: str) -> None:
    """The word ``public`` is in no line of the output, and the job says
    the settings were left out."""
    job = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target), path.read_text(encoding="utf-8"),
    )
    assert job.rendered
    assert "public" not in job.rendered
    assert any(
        row.startswith("disabled: snmpd (") for row in job.dropped_tier3_sections
    ), job.dropped_tier3_sections


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_service_that_runs_reaches_the_target(target: str) -> None:
    """The control: with the plugin enabled, the community and the
    location are in the output of every target that has SNMP."""
    codec = get_codec(target)
    job = run_plan_with_checked_names(
        get_codec("opnsense"), codec,
        "<opnsense><system><hostname>fw1</hostname></system>"
        "<interfaces><lan><if>igb1</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr>"
        f"<subnet>24</subnet></lan></interfaces>{_NEW.format(enabled='1')}</opnsense>",
    )
    assert "fakeNew" in job.rendered
    assert "fakeNewRoom" in job.rendered


def test_its_own_output_is_read_back() -> None:
    """What the renderer writes is the service that runs."""
    codec = get_codec("opnsense")
    tree = codec.parse("<opnsense><system><hostname>fw1</hostname></system></opnsense>")
    tree.snmp = CanonicalSNMP(
        communities=[CanonicalSNMPCommunity(community="fakeNew")], location="fakeNewRoom",
        contact="fakeNewContact",
    )
    assert _read(codec.parse(codec.render(tree)).snmp) == _IS_NEW
