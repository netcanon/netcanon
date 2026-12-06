"""An AOS-CX VRRP group is read, and one the switch does not run is said.

AOS-CX prints a VRRP group as a block under its interface: ``vrrp
<VRID> address-family ipv4|ipv6``, the group's statements one level
deeper, then ``exit``; and the switch runs VRRP only under ``router vrrp
enable`` at the top.  (Every group of the running-configs in HPE's
validated reference design for AOS-CX VRRP has that shape, on
TL.10.03.0001CP.)  No group was read: from an AOS-CX source each
interface that held one was named in a row, and nothing reached any
target.

Read now: ``address <ip> [primary|secondary]`` (the primary first),
``priority <n>`` and ``shutdown`` / ``no shutdown``.  A family is down
until its block says ``no shutdown`` -- every group of HPE's reference
design that is in use states it, which is evidence of the default and
not HPE's sentence -- and a family that is down, or of a switch with no
``router vrrp enable``, is left out and said in a left-out row.  Any
other statement of a block is named in a row by its keyword, never its
value, and the group is translated without it.

Held here: the tree, with what each line means typed by hand; the rows;
and every public codec as a target, its output read back with its own
parser and each group looked for on the interface that holds the
interface's own address: a job that gives a group back less than whole
is not ``completed``.  Which targets give every group back is pinned by
name, and so is the one whose parser cannot read back what its renderer
wrote (the Junos parser folds an IRB unit that holds a group onto its
VLAN, and the group with it; its output is read as text instead).
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.aruba_aoscx import parse as aoscx_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

AOSCX = get_codec("aruba_aoscx")

TEXT = "\n".join([
    "!Version ArubaOS-CX FL.10.13.1000",
    "hostname sw1",
    "router vrrp enable",
    "vlan 101",
    "vlan 102",
    "vlan 103",
    "vlan 104",
    "interface vlan101",
    "    ip address 10.1.0.2/16",
    "    vrrp 101 address-family ipv4",
    "        address 10.1.0.1 primary",
    "        priority 120",
    "        no shutdown",
    "        exit",
    "interface vlan102",
    "    ip address 10.2.0.2/16",
    "    ipv6 address 2001:db8:2::2/64",
    "    vrrp 12 address-family ipv6",
    "        address 2001:db8:2::1",
    "        address fe80::1 primary",
    "        no shutdown",
    "        exit",
    "interface vlan103",
    "    ip address 10.3.0.2/16",
    "    vrrp 103 address-family ipv4",
    "        address 10.3.0.1 primary",
    "        shutdown",
    "        exit",
    "interface vlan104",
    "    ip address 10.4.0.2/16",
    "    vrrp 104 address-family ipv4",
    "        address 10.4.0.1 primary",
    "        exit",
    "",
])

#: What each group of :data:`TEXT` is, by the interface's own address:
#: (VRID, its IPv4 addresses, its IPv6 addresses, its priority).  The
#: groups of ``vlan103`` (``shutdown``) and ``vlan104`` (no ``no
#: shutdown``) back up nothing.
GROUPS = {
    "10.1.0.2": (101, ("10.1.0.1",), (), 120),
    "10.2.0.2": (12, (), ("fe80::1", "2001:db8:2::1"), 100),
}

_REASON_DOWN = (
    "a VRRP instance the source holds disabled, so it backs up no address; not translated"
)
_REASON_OFF = (
    "a VRRP group of a source that does not run VRRP (no `router vrrp enable`), "
    "so it backs up no address; not translated"
)


def _left_out(name: str, gid: int, af: str, reason: str) -> str:
    return f"disabled: interface {name} vrrp {gid} address-family {af} ({reason})"


def _groups(text: str) -> dict[str, list[tuple]]:
    return {
        i.name: [
            (g.group_id, tuple(g.virtual_ips), tuple(g.virtual_ipv6s), g.priority)
            for g in i.vrrp_groups
        ]
        for i in AOSCX.parse(text).interfaces
        if i.vrrp_groups
    }


def _rows(text: str) -> list[str]:
    return AOSCX.parse(text).dropped_tier3_sections


class TestTheParser:
    def test_the_groups(self) -> None:
        assert _groups(TEXT) == {
            "vlan101": [(101, ("10.1.0.1",), (), 120)],
            # The primary first.
            "vlan102": [(12, (), ("fe80::1", "2001:db8:2::1"), 100)],
        }

    def test_a_group_that_is_down_is_left_out_and_said(self) -> None:
        rows = _rows(TEXT)
        assert rows == [
            _left_out("vlan103", 103, "ipv4", _REASON_DOWN),
            _left_out("vlan104", 104, "ipv4", _REASON_DOWN),
        ]
        assert all(is_left_out_row(r) for r in rows)

    def test_with_no_router_vrrp_enable_every_group_is_left_out(self) -> None:
        text = TEXT.replace("router vrrp enable\n", "")
        assert _groups(text) == {}
        assert _rows(text) == [
            _left_out("vlan101", 101, "ipv4", _REASON_OFF),
            _left_out("vlan102", 12, "ipv6", _REASON_OFF),
            _left_out("vlan103", 103, "ipv4", _REASON_OFF),
            _left_out("vlan104", 104, "ipv4", _REASON_OFF),
        ]

    def test_router_vrrp_enable_is_read(self) -> None:
        # It was a row of the top level ("router vrrp").
        assert not any("router" in r for r in _rows(TEXT))

    def test_a_statement_not_read_is_named_and_the_group_kept(self) -> None:
        text = TEXT.replace(
            "        priority 120\n",
            "        priority 120\n        preempt delay minimum 30\n"
            "        timers advertise 5\n        no preempt\n",
        )
        assert _groups(text)["vlan101"] == [(101, ("10.1.0.1",), (), 120)]
        assert _rows(text)[0] == (
            "interface vrrp address-family preempt, timers, no preempt: a statement "
            "of the VRRP groups of 1 interface(s) (vlan101) is not translated; the "
            "group is, without it"
        )
        assert not is_left_out_row(_rows(text)[0])

    @pytest.mark.parametrize("line", [
        "address 10.1.0.300 primary",
        "address 10.1.0.9/24 primary",
        "address 2001:db8::9 primary",
        "address 10.1.0.9 tertiary",
        "priority 256",
        "priority high",
    ])
    def test_a_statement_read_for_its_value_is_said_where_the_value_is_not_one(
        self, line: str,
    ) -> None:
        text = TEXT.replace("        no shutdown\n        exit\ninterface vlan102", (
            f"        {line}\n        no shutdown\n        exit\ninterface vlan102"
        ))
        rows = _rows(text)
        word = line.split()[0]
        assert rows[0].startswith(f"interface vrrp address-family {word}: ")
        # The row names the keyword, never the value.
        assert line.split()[1] not in rows[0]
        assert _groups(text)["vlan101"] == [(101, ("10.1.0.1",), (), 120)]

    def test_a_word_that_is_no_keyword_is_not_quoted(self) -> None:
        text = TEXT.replace("        priority 120\n", "        priority 120\n        S3cr3t!\n")
        assert _rows(text)[0].startswith("interface vrrp address-family a statement: ")
        assert "S3cr3t" not in "".join(_rows(text))

    def test_a_comment_line_is_no_statement(self) -> None:
        text = TEXT.replace("        priority 120\n", "        priority 120\n        ! a comment\n")
        assert _rows(text) == _rows(TEXT)

    def test_the_two_families_of_a_group_are_one_group(self) -> None:
        text = TEXT.replace(
            "    vrrp 12 address-family ipv6\n",
            "    vrrp 12 address-family ipv4\n        address 10.2.0.1 primary\n"
            "        priority 90\n        no shutdown\n        exit\n"
            "    vrrp 12 address-family ipv6\n",
        )
        assert _groups(text)["vlan102"] == [
            # The ipv4 family's priority, said in a row.
            (12, ("10.2.0.1",), ("fe80::1", "2001:db8:2::1"), 90),
        ]
        assert _rows(text)[0] == (
            "interface vrrp address-family priority: the ipv4 and ipv6 families of "
            "a VRRP group of 1 interface(s) (vlan102) state it differently; the "
            "tree holds one group, with the ipv4 family's"
        )

    def test_a_family_that_is_down_leaves_the_other(self) -> None:
        text = TEXT.replace(
            "    vrrp 12 address-family ipv6\n",
            "    vrrp 12 address-family ipv4\n        address 10.2.0.1 primary\n"
            "        shutdown\n        exit\n"
            "    vrrp 12 address-family ipv6\n",
        )
        assert _groups(text)["vlan102"] == [(12, (), ("fe80::1", "2001:db8:2::1"), 100)]
        assert _left_out("vlan102", 12, "ipv4", _REASON_DOWN) in _rows(text)

    def test_the_last_state_of_a_family_stands(self) -> None:
        text = TEXT.replace(
            "        address 10.3.0.1 primary\n        shutdown\n",
            "        address 10.3.0.1 primary\n        shutdown\n        no shutdown\n",
        )
        assert _groups(text)["vlan103"] == [(103, ("10.3.0.1",), (), 100)]

    def test_the_primary_is_first_wherever_it_is_stated(self) -> None:
        text = TEXT.replace(
            "        address 10.1.0.1 primary\n",
            "        address 10.1.0.7 secondary\n        address 10.1.0.1 primary\n",
        )
        assert _groups(text)["vlan101"] == [(101, ("10.1.0.1", "10.1.0.7"), (), 120)]

    @pytest.mark.parametrize("header", [
        "vrrp 0 address-family ipv4",
        "vrrp 256 address-family ipv4",
        "vrrp 101 address-family ipv4 extra",
    ])
    def test_a_block_of_another_form_is_a_row(self, header: str) -> None:
        text = TEXT.replace("    vrrp 101 address-family ipv4\n", f"    {header}\n")
        assert "vlan101" not in _groups(text)
        assert any(
            r.startswith("interface vrrp: the VRRP groups of 1 interface(s) (vlan101)")
            for r in _rows(text)
        )

    def test_the_groups_shutdown_is_not_the_interfaces(self) -> None:
        tree = AOSCX.parse(TEXT)
        states = {i.name: i.enabled for i in tree.interfaces}
        assert states["vlan103"] is True


def _the_own_addresses(tree) -> dict[str, list]:
    """Each IPv4 address of the tree, with the VRRP groups of the
    interface that holds it."""
    held: dict[str, list] = {}
    for iface in tree.interfaces:
        for address in iface.ipv4_addresses:
            held[address.ip] = iface.vrrp_groups
    return held


def _not_given_back(target: str, rendered: str) -> set[str]:
    """The interfaces' own addresses of :data:`GROUPS` whose group the
    target's parser does not give back whole from *rendered*."""
    held = _the_own_addresses(get_codec(target).parse(rendered))
    missing = set()
    for own, (gid, v4, v6, priority) in GROUPS.items():
        groups = [g for g in held.get(own, []) if g.group_id == gid]
        if not any(
            set(g.virtual_ips) == set(v4)
            and set(g.virtual_ipv6s) == set(v6)
            and g.priority == priority
            for g in groups
        ):
            missing.add(own)
    return missing


#: The text of a Junos output that gives a group back, for the one
#: parser that cannot read it (``JUNOS_PARSER_FOLDS_THE_UNIT``).
_JUNOS_LINES = {
    "10.1.0.2": (
        "set interfaces irb unit 101 family inet address 10.1.0.2/16 vrrp-group 101 "
        "virtual-address 10.1.0.1",
        "set interfaces irb unit 101 family inet address 10.1.0.2/16 vrrp-group 101 "
        "priority 120",
    ),
    "10.2.0.2": (
        "set interfaces irb unit 102 family inet6 address 2001:db8:2::2/64 "
        "vrrp-inet6-group 12 virtual-inet6-address 2001:db8:2::1",
        "set interfaces irb unit 102 family inet6 address 2001:db8:2::2/64 "
        "vrrp-inet6-group 12 virtual-link-local-address fe80::1",
    ),
}

#: The targets whose parser cannot read back a group their renderer
#: wrote: the Junos parser folds an IRB unit bound to a VLAN onto the
#: VLAN where nothing it counts as the unit's own is on it, and a VRRP
#: group is not counted, so the group is gone from the tree parsed again.
#: The change that mends the fold empties this.
JUNOS_PARSER_FOLDS_THE_UNIT = {"juniper_junos"}

#: The targets that give every group of :data:`TEXT` back, measured.
#: The others write no VLAN interface from an AOS-CX source (IOS XR,
#: VyOS), write no VRRP group (AOS-CX, OPNsense, which writes CARP),
#: write HSRP only (NX-OS), or write no IPv6 virtual address (AOS-S,
#: OS10, FortiOS) -- each in a job that is not ``completed``
#: (:func:`test_no_completed_job_hides_a_group`).
GIVES_EVERY_GROUP_BACK = {
    "arista_eos", "cisco_iosxe", "cisco_iosxe_cli", "juniper_junos", "mikrotik_routeros",
}


def _job(target: str, text: str = TEXT):
    return run_plan_with_checked_names(
        AOSCX, get_codec(target), text, port_rename_map={},
    )


def _missing(target: str, rendered: str) -> set[str]:
    if target in JUNOS_PARSER_FOLDS_THE_UNIT:
        return {
            own for own, lines in _JUNOS_LINES.items()
            if not all(line in rendered.splitlines() for line in lines)
        }
    return _not_given_back(target, rendered)


@pytest.mark.parametrize("target", list_public_codecs())
def test_no_completed_job_hides_a_group(target: str) -> None:
    job = _job(target)
    missing = _missing(target, job.rendered)
    if missing:
        assert job.status.value != "completed", (target, sorted(missing))
    assert (not missing) == (target in GIVES_EVERY_GROUP_BACK), (target, sorted(missing))


def test_the_junos_pin_is_what_the_parser_does() -> None:
    # Read back by its parser, the Junos output loses the IPv4 group;
    # when that is mended, this fails and the pin goes.
    rendered = _job("juniper_junos").rendered
    assert _not_given_back("juniper_junos", rendered) == {"10.1.0.2"}
    assert _missing("juniper_junos", rendered) == set()


def test_a_group_left_out_reaches_no_target() -> None:
    for target in GIVES_EVERY_GROUP_BACK:
        rendered = _job(target).rendered
        for vip in ("10.3.0.1", "10.4.0.1"):
            assert vip not in rendered, (target, vip)


class TestTheChecksCanFail:
    def test_a_group_lost_in_the_parse_is_found(self, monkeypatch) -> None:
        monkeypatch.setattr(aoscx_parse._VrrpRead, "groups", lambda self, scratch: [])
        for target in sorted(GIVES_EVERY_GROUP_BACK):
            assert _missing(target, _job(target).rendered) == set(GROUPS), target

    def test_a_priority_lost_is_found(self) -> None:
        rendered = _job("arista_eos").rendered
        assert "priority 120" in rendered or "priority-level 120" in rendered
        broken = rendered.replace("priority-level 120", "priority-level 100").replace(
            "priority 120", "priority 100",
        )
        assert _not_given_back("arista_eos", broken) == {"10.1.0.2"}

    def test_a_completed_job_with_a_loss_fails(self, monkeypatch) -> None:
        monkeypatch.setattr(aoscx_parse._VrrpRead, "groups", lambda self, scratch: [])
        job = _job("arista_eos")
        assert job.status.value == "completed"
        assert _missing("arista_eos", job.rendered)
