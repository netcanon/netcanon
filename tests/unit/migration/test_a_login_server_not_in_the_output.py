"""A RADIUS, TACACS+ or LDAP server that no output has holds the job.

Such a server says who can log in.  Up to 0.9.0 its statement was a plain
row (``tacacs-server host``), or on VyOS none, in a job that could say
``completed``.  Each source is translated onto itself here: the rest of its
config is all in the output, so what the status says is said of the server.
"""

from __future__ import annotations

import pytest

from netcanon.migration._login_servers import (
    LOGIN_ROW_HEADS,
    LOGIN_SERVER_ROWS,
    login_servers_row,
)
from netcanon.migration._tier3_detection import holds_the_job, row_that_holds_the_job
from netcanon.migration.codecs._server_groups import rows_of_server_groups
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_KEY = "notASecret1"
_ONE = "192.0.2.77"
_TWO = "192.0.2.78"
_SIX = "2001:db8::7"

#: A config of each source that is translated onto itself with nothing to
#: say, and the place in it for a statement.
_CONFIG = {
    "arista_eos": (
        "hostname a\n!\n{}interface Ethernet1\n   no switchport\n"
        "   ip address 192.0.2.5/24\n!\nend\n"
    ),
    "aruba_aoscx": (
        "hostname a\n{}interface 1/1/1\n    no shutdown\n    routing\n"
        "    ip address 192.0.2.5/24\n"
    ),
    "aruba_aoss": (
        'hostname "a"\n{}vlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-24\n'
        "   ip address 192.0.2.5 255.255.255.0\n   exit\n"
    ),
    "cisco_iosxe_cli": (
        "hostname a\n!\n{}interface GigabitEthernet1/0/1\n no switchport\n"
        " ip address 192.0.2.5 255.255.255.0\n!\nend\n"
    ),
    "cisco_iosxr": (
        "hostname a\n{}interface GigabitEthernet0/0/0/1\n"
        " ipv4 address 192.0.2.5 255.255.255.0\n!\nend\n"
    ),
    "cisco_nxos": (
        "hostname a\n{}interface Ethernet1/1\n  no switchport\n"
        "  ip address 192.0.2.5/24\n  no shutdown\n"
    ),
    "dell_os10": (
        "hostname a\n{}interface ethernet1/1/1\n no shutdown\n no switchport\n"
        " ip address 192.0.2.5/24\n!\n"
    ),
    "fortigate_cli": (
        'config system global\n    set hostname "a"\nend\n{}config system interface\n'
        '    edit "port1"\n        set ip 192.0.2.5 255.255.255.0\n    next\nend\n'
    ),
    "juniper_junos": (
        "set system host-name a\n{}set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.5/24\n"
    ),
    "mikrotik_routeros": (
        "/system identity\nset name=a\n{}/ip address\nadd address=192.0.2.5/24 interface=ether1\n"
    ),
    "opnsense": (
        "<opnsense><system><hostname>a</hostname>{}</system><interfaces><lan>"
        "<if>igb0</if><enable>1</enable><ipaddr>192.0.2.5</ipaddr><subnet>24</subnet>"
        "</lan></interfaces></opnsense>"
    ),
    "vyos": (
        "system {{\n    host-name a\n{}}}\ninterfaces {{\n    ethernet eth1 {{\n"
        "        address 192.0.2.5/24\n    }}\n}}\n"
    ),
}


def _job(source: str, statement: str, target: str = "") -> MigrationJob:
    """The job of *source*'s config with *statement* in it, onto itself."""
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target or source),
        _CONFIG[source].format(statement), port_rename_map={},
    )


def _said(job: MigrationJob) -> list[str]:
    """The rows that hold *job* for a login server."""
    return [row for row in job.dropped_tier3_sections if row.startswith("login servers: ")]


def _authserver(kind: str) -> str:
    return (
        f"<authserver><type>{kind}</type><name>S</name><host>{_ONE}</host>"
        f"<ldap_bindpw>{_KEY}</ldap_bindpw></authserver>"
    )


def _vyos(kind: str, *servers: str) -> str:
    return f"    login {{\n        {kind} {{\n{''.join(servers)}        }}\n    }}\n"


def _vyos_server(address: str, *more: str) -> str:
    lines = "".join(f"                {line}\n" for line in (f"key {_KEY}", *more))
    return f"            server {address} {{\n{lines}            }}\n"


#: One statement for each row that stands for a login server, by the parser
#: that makes the row.
_BY_ROW = [
    ("radius-server host", "aruba_aoscx", f"radius-server host {_ONE} key ciphertext {_KEY}\n"),
    ("radius-server host", "cisco_iosxr",
     f"radius-server host {_ONE} auth-port 1812 acct-port 1813\n key 7 {_KEY}\n!\n"),
    ("radius-server host", "cisco_nxos", f'radius-server host {_ONE} key 7 "{_KEY}"\n'),
    ("radius-server host", "dell_os10", f"radius-server host {_ONE} key 9 {_KEY}\n"),
    ("radius-server host", "arista_eos", f"radius-server host {_SIX} key 7 {_KEY}\n"),
    ("radius-server host", "arista_eos", f"radius-server host rad.example.com key 7 {_KEY}\n"),
    ("radius-server host", "aruba_aoss", f'radius-server host {_SIX} key "{_KEY}"\n'),
    ("radius-server host", "cisco_iosxe_cli", f"radius-server host {_SIX} key {_KEY}\n"),
    ("tacacs-server host", "arista_eos", f"tacacs-server host {_ONE} key 7 {_KEY}\n"),
    ("tacacs-server host", "aruba_aoscx", f"tacacs-server host {_ONE} key ciphertext {_KEY}\n"),
    ("tacacs-server host", "aruba_aoss", f'tacacs-server host {_ONE} key "{_KEY}"\n'),
    ("tacacs-server host", "cisco_iosxe_cli", f"tacacs-server host {_ONE} key {_KEY}\n"),
    ("tacacs-server host", "cisco_iosxr",
     f"tacacs-server host {_ONE} port 49\n key 7 {_KEY}\n!\n"),
    ("tacacs-server host", "cisco_nxos",
     f'feature tacacs+\ntacacs-server host {_ONE} key 7 "{_KEY}"\n'),
    ("tacacs-server host", "dell_os10", f"tacacs-server host {_ONE} key 9 {_KEY}\n"),
    ("tacacs server", "cisco_iosxe_cli",
     f"tacacs server T1\n address ipv4 {_ONE}\n key 7 {_KEY}\n!\n"),
    ("set access radius-server", "juniper_junos",
     f'set access radius-server {_ONE} secret "{_KEY}"\n'),
    ("set system radius-server", "juniper_junos",
     f'set system radius-server {_ONE} secret "{_KEY}"\n'),
    ("set system tacplus-server", "juniper_junos",
     f'set system tacplus-server {_ONE} secret "{_KEY}"\n'),
    ("config user ldap", "fortigate_cli",
     f'config user ldap\n    edit "L"\n        set server "{_ONE}"\n'
     f"        set password {_KEY}\n    next\nend\n"),
    ("config user tacacs+", "fortigate_cli",
     f'config user tacacs+\n    edit "T"\n        set server "{_ONE}"\n'
     f"        set key {_KEY}\n    next\nend\n"),
    ("<system><authserver>: a server of type ldap, not translated", "opnsense",
     _authserver("ldap")),
    ("<system><authserver>: a server of type ldap-totp, not translated", "opnsense",
     _authserver("ldap-totp")),
    ("system login radius server", "vyos", _vyos("radius", _vyos_server(_ONE))),
    ("system login tacacs server", "vyos", _vyos("tacacs", _vyos_server(_ONE))),
]

_EOS_GROUP = f"aaa group server tacacs+ G\n   server {_ONE}\n!\n"
#: The same for the rows a parser words by what the config holds: how the
#: row begins, and the whole of it.
_BY_HEAD = [
    ("aaa group server radius", "cisco_iosxe_cli",
     f"aaa group server radius G\n server-private {_ONE} auth-port 1812 acct-port 1813 key {_KEY}\n!\n",
     "aaa group server radius: G (1 of its own); not translated"),
    ("aaa group server radius", "cisco_iosxr",
     f"aaa group server radius G\n server-private {_ONE} auth-port 1812 acct-port 1813\n"
     f"  key 7 {_KEY}\n !\n!\n",
     "aaa group server radius: G (1 of its own); not translated"),
    ("aaa group server radius", "arista_eos", f"aaa group server radius G\n   server {_ONE}\n!\n",
     "aaa group server radius: G (not defined in the config: 1 by address); not translated"),
    ("aaa group server radius", "cisco_iosxe_cli",
     "aaa group server radius G\n server name R9\n!\n",
     "aaa group server radius: G (not defined in the config: R9); not translated"),
    ("aaa group server tacacs+", "arista_eos", _EOS_GROUP,
     "aaa group server tacacs+: G (not defined in the config: 1 by address); not translated"),
    ("aaa group server tacacs+", "aruba_aoscx", f"aaa group server tacacs G\n    server {_ONE}\n",
     "aaa group server tacacs+: G (not defined in the config: 1 by address); not translated"),
    ("aaa group server tacacs+", "cisco_nxos",
     f"aaa group server tacacs+ G\n  server {_ONE}\n  use-vrf management\n",
     "aaa group server tacacs+: G (not defined in the config: 1 by address); not translated"),
    ("aaa group server tacacs+", "cisco_iosxe_cli",
     f"tacacs server T1\n address ipv4 {_ONE}\n key 7 {_KEY}\n!\n"
     "aaa group server tacacs+ G\n server name T1\n server name T9\n"
     f" server-private {_TWO} key 7 {_KEY}\n!\n",
     "aaa group server tacacs+: G (servers: T1; not defined in the config: T9; 1 of its own); "
     "not translated"),
    ("aaa server-group radius", "aruba_aoss", f'aaa server-group radius "G" host {_ONE}\n',
     "aaa server-group radius: G (not defined in the config: 1 by address); not translated"),
    ("radius server", "cisco_iosxe_cli",
     f"radius server R1\n address ipv6 {_SIX} auth-port 1812 acct-port 1813\n key 7 {_KEY}\n!\n",
     "radius server: R1 (its address is not IPv4); not translated"),
    ("radius server", "cisco_iosxe_cli", f"radius server R1\n key 7 {_KEY}\n!\n",
     "radius server: R1 (it states no address); not translated"),
]


@pytest.mark.parametrize("source", sorted(_CONFIG))
def test_the_config_without_a_server_is_completed(source: str) -> None:
    """Else a ``partial`` below would say nothing of the server."""
    job = _job(source, "")
    assert job.status.value == "completed", (job.error, job.dropped_tier3_sections)


def test_each_row_of_the_table_is_made_here() -> None:
    """A row nobody makes is one a parser words otherwise."""
    assert {row for row, _source, _text in _BY_ROW} == LOGIN_SERVER_ROWS
    assert {head for head, *_rest in _BY_HEAD} == set(LOGIN_ROW_HEADS)


@pytest.mark.parametrize(("row", "source", "statement"), _BY_ROW)
def test_a_server_in_no_output_holds_the_job(row: str, source: str, statement: str) -> None:
    job = _job(source, statement)
    assert row in job.dropped_tier3_sections
    assert job.status.value == "partial"
    named = row.partition(", not translated")[0]
    assert _said(job) == [row_that_holds_the_job(
        "login servers: the output does not have every server that says who can log in "
        f"(`{named}`); set them up by hand"
    )]
    assert "asks login servers (RADIUS, TACACS+ or LDAP)" in (job.error or "")
    assert "row(s) of what was not translated say what is missing" not in (job.error or "")
    assert _ONE not in (job.rendered or "")


@pytest.mark.parametrize(("head", "source", "statement", "row"), _BY_HEAD)
def test_a_group_or_a_server_the_parser_names(
    head: str, source: str, statement: str, row: str,
) -> None:
    job = _job(source, statement)
    assert row in job.dropped_tier3_sections
    assert job.status.value == "partial"
    [said] = _said(job)
    assert f"`{head}`" in said


@pytest.mark.parametrize(
    ("source", "statement"),
    [*((source, text) for _row, source, text in _BY_ROW),
     *((source, text) for _head, source, text, _row in _BY_HEAD)],
)
def test_no_key_and_no_address_is_shown(source: str, statement: str) -> None:
    job = _job(source, statement)
    shown = [*job.dropped_tier3_sections, *job.warnings, job.error or ""]
    for secret in (_KEY, _ONE, _TWO, _SIX):
        assert not [line for line in shown if secret in line]


#: A server the output has, as each target writes it.
_WRITTEN = [
    ("arista_eos", f"radius-server host {_ONE} key 7 {_KEY}\n"),
    ("arista_eos", f"radius-server host {_ONE} key 7 {_KEY}\naaa group server radius G\n"
                   f"   server {_ONE}\n!\n"),
    ("aruba_aoss", f'radius-server host {_ONE} key "{_KEY}"\n'),
    ("aruba_aoss", f'radius-server host {_ONE} key "{_KEY}"\n'
                   f'aaa server-group radius "G" host {_ONE}\n'),
    ("cisco_iosxe_cli", f"radius-server host {_ONE} key {_KEY}\n"),
    ("cisco_iosxe_cli", f"radius server R1\n address ipv4 {_ONE} auth-port 1812 acct-port 1813\n"
                        f" key 7 {_KEY}\n!\naaa group server radius G\n server name R1\n!\n"),
    ("cisco_iosxe_cli", f"radius server R1\n address ipv4 {_ONE} auth-port 1812 acct-port 1813\n"
                        f" key 7 {_KEY}\n!\naaa group server radius G\n server {_ONE}\n!\n"),
    ("fortigate_cli", f'config user radius\n    edit "R"\n        set server "{_ONE}"\n'
                      f"        set secret {_KEY}\n    next\nend\n"),
    ("mikrotik_routeros", f"/radius\nadd address={_ONE} secret={_KEY} service=login\n"),
]


@pytest.mark.parametrize(("source", "statement"), _WRITTEN)
def test_a_server_the_output_has_holds_nothing(source: str, statement: str) -> None:
    job = _job(source, statement)
    assert _ONE in (job.rendered or "")
    assert not _said(job)
    assert job.status.value == "completed", job.error


#: What stands for no server: a key or a time-out for all of them, a
#: section of a feature nobody set up, a log-in through a web page, a group
#: of none, and a server the device does not ask.
_NO_SERVER = [
    ("cisco_nxos", f'feature tacacs+\ntacacs-server key 7 "{_KEY}"\n', "tacacs-server key"),
    ("aruba_aoscx", f"tacacs-server key ciphertext {_KEY}\n", "tacacs-server key"),
    ("aruba_aoss", f'tacacs-server key "{_KEY}"\n', "tacacs-server key"),
    ("dell_os10", "tacacs-server timeout 5\n", "tacacs-server timeout"),
    ("fortigate_cli", "config user ldap\nend\n", "config user ldap"),
    ("fortigate_cli", "config user tacacs+\nend\n", "config user tacacs+"),
    ("fortigate_cli", 'config user ldap\n    edit "L"\n        set server \'\'\n    next\nend\n',
     "config user ldap"),
    ("fortigate_cli", 'config user saml\n    edit "S"\n        set entity-id "x"\n    next\nend\n',
     "config user saml"),
    ("cisco_iosxe_cli", "aaa group server tacacs+ G\n!\n", "aaa group"),
    ("opnsense", _authserver("local"), "<system><authserver>: a server of type local, not translated"),
    ("opnsense", _authserver("totp"), "<system><authserver>: a server of type totp, not translated"),
    ("opnsense", _authserver("voucher"),
     "<system><authserver>: a server of type voucher, not translated"),
    ("vyos", _vyos("radius", _vyos_server(_ONE, "disable")),
     "disabled: system login radius server (a RADIUS server the source holds disabled, so it is "
     "asked nothing; not translated)"),
    ("vyos", _vyos("tacacs", _vyos_server(_ONE, "disable")),
     "disabled: system login tacacs server (a TACACS+ server the source holds disabled, so it is "
     "asked nothing; not translated)"),
]


@pytest.mark.parametrize(("source", "statement", "row"), _NO_SERVER)
def test_a_row_that_stands_for_no_server_holds_nothing(
    source: str, statement: str, row: str,
) -> None:
    job = _job(source, statement)
    assert job.dropped_tier3_sections.count(row) == 1
    assert not _said(job)
    assert job.status.value == "completed", job.error


class TestOneRowAJob:
    def test_several_statements_are_one_row(self) -> None:
        job = _job("arista_eos", (
            f"tacacs-server host {_ONE} key 7 {_KEY}\ntacacs-server host {_TWO} key 7 {_KEY}\n"
            f"radius-server host {_SIX} key 7 {_KEY}\n{_EOS_GROUP}"
        ))
        [said] = _said(job)
        assert "(`tacacs-server host`, `radius-server host`, `aaa group server tacacs+`)" in said
        assert "aaa group server tacacs+: G (servers: 1 by address); not translated" in (
            job.dropped_tier3_sections
        )

    @pytest.mark.parametrize(("source", "statement"), [
        ("arista_eos", f"radius-server host {_ONE} vrf RED key 7 {_KEY}\n"),
        ("cisco_iosxe_cli",
         f"radius server R1\n address ipv4 {_ONE} auth-port 1812 acct-port 1813\n key 7 {_KEY}\n!\n"
         "aaa group server radius G\n server name R1\n ip vrf forwarding RED\n"
         f" server-private {_TWO} key {_KEY}\n!\n"),
    ])
    def test_a_server_in_a_vrf_is_said_once(self, source: str, statement: str) -> None:
        """Its own row holds the job already."""
        job = _job(source, statement)
        assert job.status.value == "partial"
        assert len([row for row in job.dropped_tier3_sections if holds_the_job(row)]) == 1
        assert not _said(job)

    def test_the_other_servers_beside_one_in_a_vrf_are_said(self) -> None:
        job = _job("arista_eos", (
            f"radius-server host {_ONE} vrf RED key 7 {_KEY}\n"
            f"tacacs-server host {_TWO} key 7 {_KEY}\n"
        ))
        [said] = _said(job)
        assert "(`tacacs-server host`)" in said
        assert "row(s) of what was not translated say what is missing" in (job.error or "")
        assert "asks login servers (RADIUS, TACACS+ or LDAP)" in (job.error or "")

    def test_one_server_is_written_and_the_others_are_not(self) -> None:
        """The row names the missing ones only."""
        job = _job("cisco_iosxe_cli", (
            f"radius server R1\n address ipv4 {_ONE} auth-port 1812 acct-port 1813\n key 7 {_KEY}\n!\n"
            f"radius server R2\n key 7 {_KEY}\n!\n"
            f"radius server R3\n address ipv6 {_SIX} auth-port 1812 acct-port 1813\n!\n"
            "aaa group server radius G\n server name R1\n server name R2\n server name R3\n!\n"
        ))
        assert _ONE in (job.rendered or "")
        assert [row for row in job.dropped_tier3_sections if row.startswith("radius server")] == [
            "radius server: R3 (its address is not IPv4), R2 (it states no address); not translated",
        ]
        assert job.status.value == "partial"
        [said] = _said(job)
        assert "(`radius server`)" in said

    @pytest.mark.parametrize(("source", "missing"), [
        ("arista_eos", _SIX), ("arista_eos", "rad.example.com"), ("aruba_aoss", _SIX),
        ("cisco_iosxe_cli", _SIX),
    ])
    def test_a_one_line_server_beside_a_written_one(self, source: str, missing: str) -> None:
        job = _job(source, f"radius-server host {_ONE}\nradius-server host {missing}\n")
        assert _ONE in (job.rendered or "")
        assert job.dropped_tier3_sections.count("radius-server host") == 1
        assert len(_said(job)) == 1

    def test_a_section_met_twice_with_one_server(self) -> None:
        job = _job("fortigate_cli", (
            f'config user ldap\nend\nconfig user ldap\n    edit "L"\n'
            f'        set server "{_ONE}"\n    next\nend\nconfig user ldap\nend\n'
        ))
        assert _said(job)


class TestVyos:
    def test_the_set_form(self) -> None:
        text = (
            "set system host-name a\n"
            f"set system login radius server {_ONE} key {_KEY}\n"
            f"set system login tacacs server {_TWO} key {_KEY}\n"
            f"set system login tacacs server {_TWO} disable\n"
            "set interfaces ethernet eth1 address 192.0.2.5/24\n"
        )
        job = run_plan_with_checked_names(
            get_codec("vyos"), get_codec("vyos"), text, port_rename_map={},
        )
        [said] = _said(job)
        assert "(`system login radius server`)" in said
        assert len(job.dropped_tier3_sections) == 3

    def test_a_setting_after_the_word_leaves_it_disabled(self) -> None:
        job = _job("vyos", (
            "    login {\n        radius {\n"
            f"            server {_ONE} {{\n                disable\n                key {_KEY}\n"
            "            }\n        }\n    }\n"
        ))
        assert not _said(job)
        assert job.status.value == "completed"

    def test_the_word_of_a_node_below_is_not_the_servers(self) -> None:
        job = _job("vyos", _vyos("radius", _vyos_server(_ONE, "other {", "disable", "}")))
        assert _said(job)

    def test_one_of_two_is_disabled(self) -> None:
        job = _job("vyos", _vyos("tacacs", _vyos_server(_ONE, "disable"), _vyos_server(_TWO)))
        assert "system login tacacs server" in job.dropped_tier3_sections
        assert _said(job)

    def test_an_account_beside_it_is_no_server(self) -> None:
        job = _job("vyos", (
            "    login {\n        user bob {\n            authentication {\n"
            f"                plaintext-password {_KEY}\n            }}\n        }}\n    }}\n"
        ))
        assert not _said(job)


class TestAGroup:
    #: A group with nothing but a server of its own, in a VRF.
    _IN_A_VRF = (
        "aaa group server {}\n server-private " + _ONE + " key " + _KEY
        + "\n ip vrf forwarding RED\n!\n"
    )

    def test_a_tacacs_group_in_a_vrf(self) -> None:
        """The row of the servers in a VRF is for RADIUS alone."""
        job = _job("cisco_iosxe_cli", self._IN_A_VRF.format("tacacs+ G"))
        assert "aaa group server tacacs+: G (1 of its own); not translated" in (
            job.dropped_tier3_sections
        )
        assert _said(job)

    def test_a_radius_group_in_a_vrf_is_left_to_a_row_there_is(self) -> None:
        text = self._IN_A_VRF.format("radius G")
        assert rows_of_server_groups(text, a_vrf_is_said=True) == []
        assert rows_of_server_groups(text) == [
            "aaa group server radius: G (1 of its own); not translated",
        ]

    def test_a_text_that_lost_its_indentation(self) -> None:
        text = (
            f"aaa group server tacacs+ G\n ip tacacs source-interface Vlan1\n"
            f" server-private {_ONE} key {_KEY}\n !\n server-private {_TWO} key {_KEY}\n!\n"
            f"aaa group server radius H\n server name R9\n server {_ONE}\n!\n"
        )
        flat = "\n".join(line.strip() for line in text.splitlines())
        assert len(rows_of_server_groups(text)) == 2
        assert rows_of_server_groups(flat) == rows_of_server_groups(text)

    def test_an_address_in_another_letter_case(self) -> None:
        assert rows_of_server_groups(
            "radius-server host 2001:DB8::7\naaa group server radius G\n   server 2001:db8::7\n"
        ) == []

    def test_an_aos_s_group_is_a_line_for_each_server(self) -> None:
        job = _job("aruba_aoss", "".join(
            f'aaa server-group radius "G" host {host}\n' for host in (_ONE, _TWO)
        ))
        assert (
            "aaa server-group radius: G (not defined in the config: 2 by address); not translated"
        ) in job.dropped_tier3_sections

    def test_a_server_met_again_with_no_address(self) -> None:
        job = _job("cisco_iosxe_cli", (
            f"radius server R1\n address ipv6 {_SIX}\n!\nradius server R1\n key {_KEY}\n!\n"
        ))
        assert "radius server: R1 (its address is not IPv4); not translated" in (
            job.dropped_tier3_sections
        )

    def test_an_address_of_another_stanza_is_not_the_servers(self) -> None:
        job = _job("cisco_iosxe_cli", (
            f"radius server R1\n key {_KEY}\ntacacs server T1\n address ipv4 {_ONE}\n!\n"
        ))
        assert "radius server: R1 (it states no address); not translated" in (
            job.dropped_tier3_sections
        )

    def test_a_stanza_met_again_goes_on(self) -> None:
        job = _job("cisco_iosxe_cli", (
            "aaa group server tacacs+ G\n server name T1\n!\n"
            "aaa group server tacacs+ G\n server name T1\n server name T2\n!\n"
            "aaa group server tacacs+ H\n server name T1\n!\n"
        ))
        assert (
            "aaa group server tacacs+: G (not defined in the config: T1, T2), "
            "H (not defined in the config: T1); not translated"
        ) in job.dropped_tier3_sections

    def test_a_radius_group_whose_servers_are_written_is_not_among_them(self) -> None:
        job = _job("cisco_iosxe_cli", (
            f"radius server R1\n address ipv4 {_ONE} auth-port 1812 acct-port 1813\n key 7 {_KEY}\n!\n"
            "aaa group server radius G\n server name R1\n!\n"
            "aaa group server radius H\n server name R9\n!\n"
        ))
        assert "aaa group server radius: H (not defined in the config: R9); not translated" in (
            job.dropped_tier3_sections
        )

    def test_a_server_of_the_other_protocol_does_not_define_it(self) -> None:
        job = _job("arista_eos", (
            f"tacacs-server host {_ONE} key 7 {_KEY}\naaa group server radius G\n   server {_ONE}\n!\n"
        ))
        assert "aaa group server radius: G (not defined in the config: 1 by address); not translated" in (
            job.dropped_tier3_sections
        )

    def test_a_server_line_after_the_group_is_not_its_own(self) -> None:
        """A line in column 0 closes the group."""
        job = _job("cisco_iosxe_cli", (
            f"radius server R1\n address ipv4 {_ONE} auth-port 1812 acct-port 1813\n key 7 {_KEY}\n!\n"
            "aaa group server radius G\n server name R1\n"
            "line vty 0 4\n server name R9\n!\n"
        ))
        assert not _said(job)

    def test_a_banner_is_no_group(self) -> None:
        job = _job("cisco_iosxe_cli", (
            f"banner motd ^C\naaa group server tacacs+ G\n server-private {_ONE}\n^C\n"
        ))
        assert not _said(job)


class TestTheRowOfAJob:
    def test_nothing_to_say(self) -> None:
        assert login_servers_row(["aaa group", "tacacs-server key", "ntp server"]) == []

    def test_a_row_that_holds_already(self) -> None:
        assert login_servers_row([row_that_holds_the_job("radius server: R1 (x)")]) == []

    def test_a_row_of_no_server(self) -> None:
        assert login_servers_row(["config user ldap"], ["config user ldap"]) == []
        assert login_servers_row(["config user ldap", "config user tacacs+"], ["config user ldap"])

    def test_the_head_alone_is_no_row_of_a_group(self) -> None:
        assert login_servers_row(["radius server", "aaa group server radius"]) == []
