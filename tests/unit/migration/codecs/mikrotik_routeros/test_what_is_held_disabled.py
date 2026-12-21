"""A RouterOS address or VRRP instance held disabled is not translated,
and a VRRP instance's scripts are named.

RouterOS holds an entry of ``disabled=yes`` and does not run it.  Up to
0.8.2 the parser did not read the flag on ``/ip address``, ``/ipv6
address`` or ``/interface vrrp``: a disabled address came out live on
every target, and a disabled VRRP instance came out backing up its
address, in jobs that said ``completed``.  And the ``on-master`` /
``on-backup`` scripts of an instance were dropped with nothing said,
though the vendor page said a comment line would say it.

Each such statement is now left out and said in a row of
``dropped_tier3_sections`` (``disabled: ...``), and the scripts in one
row that names their keys and never their text.

The output is read as TEXT, for the addresses themselves, over every
public codec; and the check is handed the defect: the same text with
each flag taken out has to put those addresses into the output of the
targets that write addresses at all.
"""

from __future__ import annotations

import pytest

import netcanon.migration  # noqa: F401  (registers the codecs)
from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

#: What the source holds disabled: each address, as the output would
#: write it were it translated.
_HELD = ("192.0.2.253", "198.51.100.9", "2001:db8::9")

#: What the source runs: the output of a target that writes addresses
#: has each.
_RUN = ("192.0.2.1", "192.0.2.254")

#: The text of a script, which no row may show.
_SCRIPT_TEXT = "/log info"

_TEXT = """\
/interface vrrp
add interface=ether2 name=vrrp1 vrid=10 priority=200 on-master="/log info up" on-backup="/log info down"
add interface=ether2 name=vrrp2 vrid=20 priority=150 disabled=yes
/ip address
add address=192.0.2.1/24 interface=ether2
add address=192.0.2.254/24 interface=vrrp1
add address=192.0.2.253/24 interface=vrrp2
add address=198.51.100.9/24 interface=ether3 disabled=yes
/ipv6 address
add address=2001:db8::9/64 interface=ether3 disabled=yes
/system identity
set name=r1
"""

#: The rows the job lists for what is held disabled.
_ROWS = [
    "disabled: interface vrrp vrrp2 (a VRRP instance the source holds "
    "disabled, so it backs up no address; not translated)",
    "disabled: ip address 198.51.100.9/24 (an address the source holds "
    "disabled, so no interface answers on it; not translated)",
    "disabled: ipv6 address 2001:db8::9/64 (an address the source holds "
    "disabled, so no interface answers on it; not translated)",
]

_SCRIPT_ROW = (
    "/interface vrrp: 1 instance(s) with a script run on a change of "
    "state (on-backup, on-master); not translated, re-create them on the "
    "target"
)


def _flags_taken_out(text: str) -> str:
    """*text* with every ``disabled=yes`` taken out: the defect."""
    return text.replace(" disabled=yes", "")


def _rendered(text: str, target: str) -> str:
    job = run_plan(get_codec("mikrotik_routeros"), get_codec(target), text)
    return job.rendered or ""


def _targets() -> list[str]:
    return list_public_codecs()


def _found(output: str, addresses: tuple[str, ...]) -> list[str]:
    return [address for address in addresses if address in output]


class TestTheSourceTree:
    def test_each_held_statement_has_its_row(self) -> None:
        tree = get_codec("mikrotik_routeros").parse(_TEXT)
        rows = tree.dropped_tier3_sections
        for row in _ROWS:
            assert row in rows
            assert is_left_out_row(row)

    def test_the_scripts_are_named_by_key_and_never_shown(self) -> None:
        tree = get_codec("mikrotik_routeros").parse(_TEXT)
        rows = tree.dropped_tier3_sections
        assert _SCRIPT_ROW in rows
        assert not is_left_out_row(_SCRIPT_ROW)
        assert not [row for row in rows if _SCRIPT_TEXT in row]

    def test_the_instance_in_force_keeps_its_group(self) -> None:
        tree = get_codec("mikrotik_routeros").parse(_TEXT)
        groups = [g for i in tree.interfaces for g in i.vrrp_groups]
        assert [(g.group_id, g.virtual_ips) for g in groups] == [(10, ["192.0.2.254"])]

    def test_no_interface_is_made_of_a_held_instance(self) -> None:
        """Its address goes with it, and not onto an interface of its
        name."""
        tree = get_codec("mikrotik_routeros").parse(_TEXT)
        assert "vrrp2" not in [i.name for i in tree.interfaces]

    def test_a_disabled_instance_does_not_draw_the_script_row(self) -> None:
        text = (
            "/interface vrrp\n"
            'add interface=ether2 name=vrrp2 vrid=20 on-master="/log info up" disabled=yes\n'
            "/ip address\nadd address=192.0.2.1/24 interface=ether2\n"
        )
        rows = get_codec("mikrotik_routeros").parse(text).dropped_tier3_sections
        assert not [row for row in rows if row.startswith("/interface vrrp:")]


@pytest.mark.parametrize("target", _targets())
def test_nothing_held_disabled_is_in_the_output(target: str) -> None:
    """Over every public codec, the output has no address the source
    holds disabled, and every address it runs that the same target
    writes when nothing is held."""
    output = _rendered(_TEXT, target)
    assert _found(output, _HELD) == []
    control = _rendered(_flags_taken_out(_TEXT), target)
    assert _found(output, _RUN) == _found(control, _RUN)


def test_the_check_is_handed_the_defect() -> None:
    """With each flag taken out, the held addresses are in the output
    of the targets that write addresses: so the check above can fail.
    Every one of them reaches more than one target."""
    reached = dict.fromkeys(_HELD, 0)
    for target in _targets():
        for address in _found(_rendered(_flags_taken_out(_TEXT), target), _HELD):
            reached[address] += 1
    assert all(count > 1 for count in reached.values()), reached


def test_a_text_all_held_disabled_is_not_completed() -> None:
    text = (
        "/ip address\nadd address=198.51.100.9/24 interface=ether3 disabled=yes\n"
        "/interface vrrp\nadd interface=ether2 name=vrrp2 vrid=20 disabled=yes\n"
    )
    job = run_plan(get_codec("mikrotik_routeros"), get_codec("cisco_iosxe_cli"), text)
    assert job.status is not MigrationJobStatus.completed
