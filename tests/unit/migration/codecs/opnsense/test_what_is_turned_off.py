"""What an OPNsense config holds and does not run is left out, and said.

The parser read an account whose ``<disabled>`` is set, a DHCP zone
with no ``<enable>``, a static route whose ``<disabled>`` is set and a
disabled gateway as if each were in force -- or left the last two out
with nothing said.  A locked account came out as one anybody with its
password could log in with, on every target, in a job that said
``completed``; a DHCP zone OPNsense does not serve came out serving.

What OPNsense does was read in its own code (OPNsense core, tag 25.1):

* an account is locked where ``!empty($user['disabled'])``
  (``auth.inc``, ``local_user_set``): ``0`` and an empty element are
  not set, any other text is;
* a DHCPv4 zone is served only where ``isset($dhcpifconf['enable'])``
  (``dhcpd.inc``, ``dhcpd_dhcp4_configure``): presence, so
  ``<enable>0</enable>`` is enabled;
* a static route is deleted, and not installed, where
  ``!empty($rtent['disabled'])`` (``system.inc``,
  ``system_routing_configure``);
* a gateway's ``<disabled>`` is a boolean field of the gateways model
  (``Gateways.xml``), default ``0``: ``1`` is disabled.

Each of the four is left out, and is a row of ``left_out_row`` that
names a path and nothing of the element -- not the account's name, not
an address -- counted with the other statements the source holds and
does not run.  An account is so onto every other platform; onto OPNsense
it is written with its ``<disabled>``
(``tests/unit/migration/test_a_disabled_account_stays_disabled.py``), so
the parser puts it in the tree as an account that is disabled.  An
account whose ``<expires>`` holds a date is carried
(the tree has no expiry), and a row says so, since OPNsense locks it a
day after that date, which may already be past.

The rules above are typed here a second time (``_SET``, ``_ON``), and
the committed inputs are read by them, with what is off in each written
out by hand (``OFF_BY_HAND``); the parser's rows are held to both.
"""

from __future__ import annotations

import pytest
from defusedxml import ElementTree as DET

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, is_left_out_row
from netcanon.migration.codecs.opnsense import parse as pp
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()
OPNSENSE_CAPTURES = [path for codec, _, path in CAPTURES if codec == "opnsense"]

USER_ROW = (
    "disabled: system user (an account the source holds disabled, so no one logs "
    "in with it; not translated)"
)
ROUTE_ROW = (
    "disabled: staticroutes route (a route the source holds disabled, so it "
    "installs nothing; not translated)"
)
SNMPD_ROW = (
    "disabled: snmpd (the settings of an SNMP service the source does not run: it "
    "is not enabled, so it answers no one; not translated)"
)
GATEWAY_ROW = (
    "disabled: gateways gateway_item (a gateway the source holds disabled, so no "
    "route goes through it; not translated)"
)
EXPIRES_ROW = (
    "<system><user>: an account with a date in <expires>, carried with no expiry "
    "-- OPNsense locks it a day after that date, which may already be past"
)


def _zone_row(zone: str) -> str:
    return (
        f"disabled: dhcpd {zone} (the source's DHCP server is not enabled, so it "
        f"serves nothing; not translated)"
    )


def _set(element: object) -> bool:
    """PHP's ``!empty`` of an element, typed here: there, and holding an
    element or text other than ``""`` and ``"0"``."""
    if element is None:
        return False
    return len(element) > 0 or (element.text or "") not in ("", "0")


def _on(zone: object) -> bool:
    """PHP's ``isset`` of a zone's ``<enable>``, typed here."""
    return zone.find("enable") is not None


def _counted(row: str, count: int) -> str:
    """*row* as ``left_out_rows`` writes it for *count* statements."""
    return row if count == 1 else f"{row[:-1]}; {count} statements)"


_LAN = (
    "<interfaces><lan><if>igb1</if><enable/><ipaddr>192.0.2.1</ipaddr>"
    "<subnet>24</subnet></lan></interfaces>"
)


def _doc(body: str) -> str:
    return f"<opnsense><system><hostname>fw1</hostname>{body}</system>{_LAN}</opnsense>"


def _parse(text: str):
    return get_codec("opnsense").parse(text)


# ---------------------------------------------------------------------------
# An account
# ---------------------------------------------------------------------------


_USER = "<user><name>fakeLocked</name><password>$2y$10$fakeHashValue</password>{}</user>"


@pytest.mark.parametrize(
    ("disabled", "locked"),
    [
        ("<disabled>1</disabled>", True),
        ("<disabled>yes</disabled>", True),
        ("<disabled> </disabled>", True),
        ("<disabled><item/></disabled>", True),
        ("<disabled>0</disabled>", False),
        ("<disabled/>", False),
        ("<disabled></disabled>", False),
        ("", False),
    ],
    ids=["one", "yes", "space", "element", "zero", "empty", "open-close", "absent"],
)
def test_an_account_is_disabled_where_disabled_is_set(disabled: str, locked: bool) -> None:
    """``!empty``: an account is locked where its ``<disabled>`` holds
    anything but ``0``, and is in the tree as an account that is."""
    tree = _parse(_doc(_USER.format(disabled)))
    assert [(user.name, user.disabled) for user in tree.local_users] == [("fakeLocked", locked)]
    assert tree.dropped_tier3_sections == []


@pytest.mark.parametrize("target", [name for name in PUBLIC if name != "opnsense"])
def test_a_locked_account_is_in_no_other_output(target: str) -> None:
    """Onto every public codec of another platform: the account beside it
    is written, and the locked one is not, nor its hash; the row, which
    names no account, is in the job."""
    text = _doc(
        _USER.format("<disabled>1</disabled>")
        + "<user><name>fakeOpen</name><password>$2y$10$fakeOtherHash</password>"
        "<groupname>admins</groupname></user>"
    )
    job = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, job.error
    assert "fakeLocked" not in job.rendered
    assert "fakeHashValue" not in job.rendered
    assert USER_ROW in job.dropped_tier3_sections


@pytest.mark.parametrize(
    ("expires", "said"),
    [
        ("<expires>01/01/2000</expires>", True),
        ("<expires>12/31/2099</expires>", True),
        ("<expires>fakeDate</expires>", True),
        ("<expires>0</expires>", False),
        ("<expires/>", False),
        ("", False),
    ],
    ids=["past", "future", "not-a-date", "zero", "empty", "absent"],
)
def test_an_account_that_expires_is_carried_and_said(expires: str, said: bool) -> None:
    """An account with a date in ``<expires>`` is carried with no expiry,
    and the row says so -- the date may be past, and OPNsense takes text
    it cannot read as a date for one long past -- naming neither the
    account nor the date."""
    tree = _parse(_doc(_USER.format(expires)))
    assert [user.name for user in tree.local_users] == ["fakeLocked"]
    assert tree.dropped_tier3_sections == ([EXPIRES_ROW] if said else [])


def test_a_locked_account_that_expires_is_one_row() -> None:
    """Locked, it is left out: the expiry of an account that is not
    carried is not said.  Onto OPNsense the account is written, and its
    expiry is not."""
    text = _doc(_USER.format("<disabled>1</disabled><expires>01/01/2000</expires>"))
    rows = {
        target: run_plan_with_checked_names(
            get_codec("opnsense"), get_codec(target), text, port_rename_map={},
        ).dropped_tier3_sections
        for target in ("juniper_junos", "opnsense")
    }
    assert rows["juniper_junos"] == [USER_ROW]
    assert rows["opnsense"] == [
        "disabled: system user expires (part of an account the source holds "
        "disabled; not translated)"
    ]


def test_a_locked_account_with_no_name_is_a_row() -> None:
    """There is no account to put in the tree, whatever the target."""
    tree = _parse(_doc("<user><disabled>1</disabled><descr>fakeDescr</descr></user>"))
    assert tree.local_users == []
    assert tree.dropped_tier3_sections == [USER_ROW]


# ---------------------------------------------------------------------------
# A DHCP zone
# ---------------------------------------------------------------------------


_RANGE = "<range><from>192.0.2.100</from><to>192.0.2.199</to></range>"


@pytest.mark.parametrize(
    ("enable", "served"),
    [
        ("<enable/>", True),
        ("<enable>1</enable>", True),
        ("<enable>0</enable>", True),
        ("", False),
    ],
    ids=["empty", "one", "zero", "absent"],
)
def test_a_dhcp_zone_is_served_where_enable_is_there(enable: str, served: bool) -> None:
    """``isset``: a zone is served where it has an ``<enable>``, whatever
    that holds, and is otherwise left out with a row naming its zone."""
    tree = _parse(_doc("").replace(
        "</opnsense>", f"<dhcpd><lan>{enable}{_RANGE}</lan></dhcpd></opnsense>",
    ))
    if served:
        assert [(pool.interface, pool.start_ip) for pool in tree.dhcp_servers] == [
            ("igb1", "192.0.2.100"),
        ]
        assert tree.dropped_tier3_sections == []
    else:
        assert tree.dhcp_servers == []
        assert tree.dropped_tier3_sections == [_zone_row("lan")]


def test_a_zone_that_holds_nothing_is_no_row() -> None:
    """An empty zone, as a template writes one, states nothing."""
    tree = _parse(_doc("").replace("</opnsense>", "<dhcpd><opt1/><opt2></opt2></dhcpd></opnsense>"))
    assert tree.dropped_tier3_sections == []


def test_a_zone_left_out_is_said_before_it_has_no_interface() -> None:
    """A zone with no ``<enable>`` on a zone ``<interfaces>`` does not
    have is left out for the first: OPNsense serves it for neither."""
    tree = _parse(_doc("").replace("</opnsense>", f"<dhcpd><opt9>{_RANGE}</opt9></dhcpd></opnsense>"))
    assert tree.dropped_tier3_sections == [_zone_row("opt9")]


@pytest.mark.parametrize("target", PUBLIC)
def test_a_zone_not_served_is_in_no_output(target: str) -> None:
    """Onto every public codec, no pool of a zone OPNsense does not
    serve: neither end of its range is in the output."""
    text = _doc("").replace("</opnsense>", f"<dhcpd><lan>{_RANGE}</lan></dhcpd></opnsense>")
    job = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, job.error
    assert "192.0.2.100" not in job.rendered
    assert "192.0.2.199" not in job.rendered
    assert _zone_row("lan") in job.dropped_tier3_sections


# ---------------------------------------------------------------------------
# A static route and a gateway
# ---------------------------------------------------------------------------


def _routes(route_disabled: str = "", gateway_disabled: str = "") -> str:
    return _doc("").replace(
        "</opnsense>",
        "<gateways><gateway_item><name>GW</name><gateway>192.0.2.254</gateway>"
        f"<defaultgw>1</defaultgw>{gateway_disabled}</gateway_item></gateways>"
        "<staticroutes><route><network>198.51.100.0/24</network>"
        f"<gateway>192.0.2.9</gateway>{route_disabled}</route></staticroutes></opnsense>",
    )


@pytest.mark.parametrize(
    ("disabled", "installed"),
    [
        ("<disabled>1</disabled>", False),
        ("<disabled>yes</disabled>", False),
        ("<disabled>0</disabled>", True),
        ("<disabled/>", True),
        ("", True),
    ],
    ids=["one", "yes", "zero", "empty", "absent"],
)
def test_a_route_is_left_out_where_disabled_is_set(disabled: str, installed: bool) -> None:
    """``!empty``, as for an account."""
    tree = _parse(_routes(route_disabled=disabled))
    destinations = [route.destination for route in tree.static_routes]
    if installed:
        assert "198.51.100.0/24" in destinations
        assert ROUTE_ROW not in tree.dropped_tier3_sections
    else:
        assert "198.51.100.0/24" not in destinations
        assert ROUTE_ROW in tree.dropped_tier3_sections


@pytest.mark.parametrize(
    ("disabled", "used"),
    [
        ("<disabled>1</disabled>", False),
        ("<disabled>0</disabled>", True),
        ("<disabled/>", True),
        ("", True),
    ],
    ids=["one", "zero", "empty", "absent"],
)
def test_a_gateway_is_left_out_where_disabled_is_one(disabled: str, used: bool) -> None:
    """A boolean field: ``1`` is disabled, and such a gateway gives no
    default route."""
    tree = _parse(_routes(gateway_disabled=disabled))
    destinations = [route.destination for route in tree.static_routes]
    assert ("0.0.0.0/0" in destinations) == used
    assert (GATEWAY_ROW in tree.dropped_tier3_sections) == (not used)


@pytest.mark.parametrize("target", PUBLIC)
def test_a_route_and_a_gateway_turned_off_are_in_no_output(target: str) -> None:
    """Onto every public codec: neither the route's destination nor the
    gateway's address is in the output."""
    text = _routes("<disabled>1</disabled>", "<disabled>1</disabled>")
    job = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, job.error
    assert "198.51.100.0" not in job.rendered
    assert "192.0.2.254" not in job.rendered
    assert ROUTE_ROW in job.dropped_tier3_sections
    assert GATEWAY_ROW in job.dropped_tier3_sections


# ---------------------------------------------------------------------------
# Counted with the other statements not in force
# ---------------------------------------------------------------------------


def test_the_rows_are_counted_and_in_order() -> None:
    """Statements whose rows read alike share one, which counts them:
    zones, routes and gateways, in the order the readers read them,
    after the readers' own rows; and the accounts last, whose row is
    made where the target is known."""
    text = (
        "<opnsense><system>"
        + "".join(
            _USER.format("<disabled>1</disabled>").replace("fakeLocked", f"fakeLocked{n}")
            for n in range(3)
        )
        + "<user><name>fakeOpen</name><expires>01/01/2000</expires></user>"
        "</system>" + _LAN
        + f"<dhcpd><opt1>{_RANGE}</opt1><opt2>{_RANGE}</opt2></dhcpd>"
        "<gateways>"
        + "<gateway_item><name>G</name><gateway>192.0.2.9</gateway><disabled>1</disabled>"
        "</gateway_item>" * 2
        + "</gateways><staticroutes>"
        + "<route><network>198.51.100.0/24</network><gateway>192.0.2.9</gateway>"
        "<disabled>1</disabled></route>" * 4
        + "</staticroutes></opnsense>"
    )
    read = _parse(text).dropped_tier3_sections
    rows = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec("juniper_junos"), text, port_rename_map={},
    ).dropped_tier3_sections
    assert rows == [
        EXPIRES_ROW,
        _zone_row("opt1"),
        _zone_row("opt2"),
        _counted(ROUTE_ROW, 4),
        _counted(GATEWAY_ROW, 2),
        _counted(USER_ROW, 3),
    ]
    assert read == rows[:-1]
    assert all(is_left_out_row(row) for row in rows[1:])
    assert not is_left_out_row(EXPIRES_ROW)


def test_the_rows_are_bounded() -> None:
    """Past ``LEFT_OUT_ROWS_SHOWN`` rows one last row counts the rest."""
    zones = "".join(f"<opt{n}>{_RANGE}</opt{n}>" for n in range(LEFT_OUT_ROWS_SHOWN + 50))
    rows = _parse(_doc("").replace("</opnsense>", f"<dhcpd>{zones}</dhcpd></opnsense>")).dropped_tier3_sections
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert rows[0] == _zone_row("opt0")
    assert rows[-1] == "disabled: ... (50 more statements left out; not listed)"


def test_a_config_all_turned_off_is_not_completed() -> None:
    """A config that holds only what the source does not run translates
    nothing: its job is not ``completed``."""
    text = (
        "<opnsense><system>" + _USER.format("<disabled>1</disabled>") + "</system>"
        "<staticroutes><route><network>198.51.100.0/24</network><gateway>192.0.2.9</gateway>"
        "<disabled>1</disabled></route></staticroutes></opnsense>"
    )
    job = run_plan_with_checked_names(
        get_codec("opnsense"), get_codec("juniper_junos"), text, port_rename_map={},
    )
    assert job.status != MigrationJobStatus.completed
    assert job.dropped_tier3_sections == [ROUTE_ROW, USER_ROW]


# ---------------------------------------------------------------------------
# The committed inputs
# ---------------------------------------------------------------------------


#: What is turned off in each committed OPNsense input, read by hand:
#: the accounts whose ``<disabled>`` is set, the accounts whose
#: ``<expires>`` is, the DHCP zones (holding something) with no
#: ``<enable>``, the static routes and gateways that are disabled, and
#: whether ``<snmpd>`` holds something and no ``<enable>``.  SNMP is off
#: in the two configs of OPNsense's CARP guide, and nothing else is off
#: in any of them.  One states ``<disabled>0</disabled>``
#: and an empty ``<expires/>`` for both its accounts and ``0`` for its
#: gateway; another ``0`` for both its static routes; and each DHCP zone
#: that holds something has an ``<enable>``.  Each of those is carried.
OFF_BY_HAND: dict[str, dict[str, object]] = {
    name: {
        "users": 0, "expires": 0, "zones": [], "routes": 0, "gateways": 0,
        "snmpd": name.startswith("opnsense_docs_carp_ha_"),
    }
    for name in (
        "opnsense_acl_test_config.xml",
        "opnsense_core_default.xml",
        "opnsense_docs_carp_ha_backup.xml",
        "opnsense_docs_carp_ha_master.xml",
        "opnsense_paramiko_shell_capture.xml",
        "opnsense_service_test_config.xml",
        "user_contrib_supergate_opn25.xml",
        "kitchen_sink.xml",
        "config_simple.xml",
    )
}

#: What the hand read counted as stated, so that the table above is not
#: true only of inputs that state nothing: (accounts with
#: ``<disabled>``, accounts with ``<expires>``, DHCP zones with
#: ``<enable>``, static routes with ``<disabled>``, gateways with
#: ``<disabled>``).  An input not listed states none of them.
STATED_BY_HAND = {
    "user_contrib_supergate_opn25.xml": (2, 2, 0, 0, 1),
    "opnsense_docs_carp_ha_backup.xml": (0, 0, 1, 0, 0),
    "opnsense_docs_carp_ha_master.xml": (0, 0, 1, 0, 0),
    "opnsense_acl_test_config.xml": (0, 0, 1, 0, 0),
    "kitchen_sink.xml": (0, 0, 1, 2, 0),
}


def _document(path: object) -> object:
    text = path.read_text(encoding="utf-8")
    start = text.index("<opnsense")
    end = text.rindex("</opnsense>") + len("</opnsense>")
    return DET.fromstring(text[start:end])


def _tagged(root: object, tag: str) -> list[object]:
    """Every element of *root* whose tag is *tag*, in any letter case
    (one committed input writes ``<Gateways>``)."""
    return [el for el in root.iter() if isinstance(el.tag, str) and el.tag.lower() == tag]


def _routes_of(root: object) -> list[object]:
    return [
        child for parent in _tagged(root, "staticroutes") for child in parent
        if isinstance(child.tag, str) and child.tag.lower() == "route"
    ]


def _off(root: object) -> dict[str, object]:
    """What is off in *root*, by the rules typed here."""
    users = root.findall("system/user")
    dhcpd = root.find("dhcpd")
    zones = list(dhcpd) if dhcpd is not None else []
    return {
        "users": sum(1 for user in users if _set(user.find("disabled"))),
        "expires": sum(
            1 for user in users
            if _set(user.find("expires")) and not _set(user.find("disabled"))
        ),
        "zones": [
            zone.tag for zone in zones
            if not _on(zone) and (len(zone) or (zone.text or "").strip())
        ],
        "routes": sum(1 for route in _routes_of(root) if _set(route.find("disabled"))),
        "gateways": sum(
            1 for item in _tagged(root, "gateway_item")
            if (item.findtext("disabled") or "").strip() == "1"
        ),
        "snmpd": any(
            len(snmpd) > 0 and snmpd.find("enable") is None for snmpd in root.findall("snmpd")
        ),
    }


def _stated(root: object) -> tuple[int, int, int, int, int]:
    users = root.findall("system/user")
    dhcpd = root.find("dhcpd")
    return (
        sum(1 for user in users if user.find("disabled") is not None),
        sum(1 for user in users if user.find("expires") is not None),
        sum(1 for zone in (list(dhcpd) if dhcpd is not None else []) if _on(zone)),
        sum(1 for route in _routes_of(root) if route.find("disabled") is not None),
        sum(1 for item in _tagged(root, "gateway_item") if item.find("disabled") is not None),
    )


def test_the_table_has_every_committed_input() -> None:
    assert OPNSENSE_CAPTURES
    assert {path.name for path in OPNSENSE_CAPTURES} == set(OFF_BY_HAND)


@pytest.mark.parametrize(
    "path", OPNSENSE_CAPTURES, ids=[path.name for path in OPNSENSE_CAPTURES],
)
def test_a_committed_input_is_off_where_the_hand_says(path: object) -> None:
    """The rules typed here find in each committed input what the hand
    found, and what each states is what the hand counted; the parser's
    rows of what is off are those the hand's count gives."""
    root = _document(path)
    assert _off(root) == OFF_BY_HAND[path.name]
    assert _stated(root) == STATED_BY_HAND.get(path.name, (0, 0, 0, 0, 0))
    rows = _parse(path.read_text(encoding="utf-8")).dropped_tier3_sections
    hand = OFF_BY_HAND[path.name]
    expected = (
        [_zone_row(zone) for zone in hand["zones"]]
        + ([SNMPD_ROW] if hand["snmpd"] else [])
        + ([_counted(ROUTE_ROW, hand["routes"])] if hand["routes"] else [])
        + ([_counted(GATEWAY_ROW, hand["gateways"])] if hand["gateways"] else [])
    )
    assert [row for row in rows if row.startswith("disabled: ")] == expected
    assert rows.count(EXPIRES_ROW) == (1 if hand["expires"] else 0)
    users = _parse(path.read_text(encoding="utf-8")).local_users
    assert sum(1 for user in users if user.disabled) == hand["users"]


# ---------------------------------------------------------------------------
# The checks can fail
# ---------------------------------------------------------------------------


def test_the_account_check_fails_where_disabled_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Were ``<disabled>`` not read, the locked account would be carried,
    and the check of it and of every output would fail."""
    monkeypatch.setattr(pp, "_set", lambda element: False)
    with pytest.raises(AssertionError):
        test_an_account_is_disabled_where_disabled_is_set("<disabled>1</disabled>", True)
    with pytest.raises(AssertionError):
        test_a_locked_account_is_in_no_other_output("juniper_junos")


def test_the_zone_check_fails_where_enable_is_read_by_its_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Were ``<enable>0</enable>`` read as off -- by its value, not by
    its presence -- the check of a zone would fail."""
    real = pp._parse_opnsense_dhcp_zone

    def by_value(zone_el, *args):
        if (zone_el.findtext("enable") or "").strip() == "0":
            return None
        return real(zone_el, *args)

    monkeypatch.setattr(pp, "_parse_opnsense_dhcp_zone", by_value)
    with pytest.raises(AssertionError):
        test_a_dhcp_zone_is_served_where_enable_is_there("<enable>0</enable>", True)


def test_the_hand_read_fails_for_an_input_that_has_something_off(
    tmp_path: object,
) -> None:
    """The check of a committed input is not true of every text: one with
    a locked account is not what the hand found."""
    path = tmp_path / "kitchen_sink.xml"
    path.write_text(_doc(_USER.format("<disabled>1</disabled>")), encoding="utf-8")
    with pytest.raises(AssertionError):
        test_a_committed_input_is_off_where_the_hand_says(path)
