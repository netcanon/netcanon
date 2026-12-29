"""A RADIUS server the source reaches in a VRF is not written into the
target's global table, and the job is ``partial``.

The tree has no VRF for a server, and every renderer writes one in the
global table.  EOS states the VRF on the server's line (``radius-server
host <address> vrf <name>``: not established by an Arista page, none of
which could be read), IOS-XE in the group that names the server (Cisco,
"IOS Per VRF
RADIUS Troubleshooting": ``ip vrf forwarding blue`` under ``aaa group
server radius management``; with none, "the feature uses the global routing
table").  OS10 states one VRF for its NTP client (``ntp enable vrf
<name>``): no login depends on it, and its row holds no job.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

HOLDS = "the job is partial for this"
KEY = "fakeSecretA"

_IOSXE = "version 17.9\nhostname r1\n!\n"
_BY_NAME = (
    "radius server ISE-1\n"
    " address ipv4 192.0.2.9 auth-port 1645 acct-port 1646\n"
    f" key {KEY}\n"
    "!\n"
)
_BY_ADDRESS = f"radius-server host 192.0.2.9 key {KEY}\n!\n"
_IN_THE_VRF = (
    "aaa group server radius MGMT\n"
    " server name ISE-1\n"
    " ip vrf forwarding Mgmt-vrf\n"
    "!\n"
)
_EOS = "! device: s1 (DCS-7050SX3, EOS-4.30.1F)\nhostname s1\n!\n"


def _job(source: str, text: str, target: str = "mikrotik_routeros") -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={}, vlan_rename_map={},
    )


def _hosts(source: str, text: str) -> list[str]:
    return [s.host for s in get_codec(source).parse(text).radius_servers]


def _held(source: str, text: str) -> list[str]:
    """The rows of *text* that hold the job."""
    rows = get_codec(source).parse(text).dropped_tier3_sections
    assert not [row for row in rows if KEY in row or "192.0.2" in row], rows
    return [row for row in rows if HOLDS in row]


class TestEos:
    def _line(self, words: str) -> str:
        return f"{_EOS}radius-server host 192.0.2.9 {words}\n!\n"

    @pytest.mark.parametrize("words", [
        f"vrf MGMT key 0 {KEY}",
        f"vrf MGMT auth-port 1645 acct-port 1646 key {KEY}",
        f"auth-port 1645 vrf MGMT key {KEY}",
        "vrf MGMT",
    ])
    def test_a_server_of_a_vrf_is_left_out_and_said(self, words: str) -> None:
        text = self._line(words)
        assert _hosts("arista_eos", text) == []
        [row] = _held("arista_eos", text)
        assert row.startswith("radius-server host: 1 server(s) reached in a VRF")
        assert "radius-server host <address> vrf <name>" in row

    @pytest.mark.parametrize("words", [
        f"key {KEY}", f"vrf default key {KEY}",
        # The word belongs to the secret.
        "key vrf",
    ])
    def test_a_server_of_the_global_table_is_read(self, words: str) -> None:
        text = self._line(words)
        assert _hosts("arista_eos", text) == ["192.0.2.9"]
        assert _held("arista_eos", text) == []

    def test_the_ports_and_the_key_are_read_as_before(self) -> None:
        text = self._line(f"vrf default auth-port 1645 acct-port 1646 key {KEY}")
        [server] = get_codec("arista_eos").parse(text).radius_servers
        assert (server.auth_port, server.acct_port, server.key) == (1645, 1646, KEY)

    def test_a_server_is_counted_once_a_vrf(self) -> None:
        text = _EOS + "".join(
            f"radius-server host {host} vrf {vrf} key {KEY}\n"
            for host, vrf in (
                ("192.0.2.9", "MGMT"), ("192.0.2.9", "MGMT"),
                ("192.0.2.9", "OOB"), ("192.0.2.10", "MGMT"),
            )
        )
        [row] = _held("arista_eos", text)
        assert ": 3 server(s) " in row

    def test_the_one_in_the_global_table_stays_beside_it(self) -> None:
        text = self._line("vrf MGMT") + "radius-server host 192.0.2.10\n"
        assert _hosts("arista_eos", text) == ["192.0.2.10"]
        assert len(_held("arista_eos", text)) == 1


class TestIosXe:
    @pytest.mark.parametrize("group", [
        _IN_THE_VRF,
        # The VRF before the server, and the form with no ``ip``.
        "aaa group server radius MGMT\n vrf forwarding Mgmt-vrf\n server name ISE-1\n!\n",
        # The group's stanza met twice.
        "aaa group server radius MGMT\n server name ISE-1\n!\n"
        "aaa group server radius MGMT\n ip vrf forwarding Mgmt-vrf\n!\n",
        "aaa group server radius MGMT\n server 192.0.2.9 auth-port 1645\n"
        " ip vrf forwarding Mgmt-vrf\n!\n",
    ])
    def test_a_server_only_a_group_of_a_vrf_asks(self, group: str) -> None:
        for text in (_IOSXE + _BY_NAME + group, _IOSXE + group + _BY_NAME):
            assert _hosts("cisco_iosxe_cli", text) == []
            [row] = _held("cisco_iosxe_cli", text)
            assert row.startswith("aaa group server radius: 1 server(s) reached in a VRF")
            assert "ip vrf forwarding <name>" in row

    def test_a_server_of_the_one_line_form(self) -> None:
        group = _IN_THE_VRF.replace("name ISE-1", "192.0.2.9")
        assert _hosts("cisco_iosxe_cli", _IOSXE + _BY_ADDRESS + group) == []
        assert len(_held("cisco_iosxe_cli", _IOSXE + _BY_ADDRESS + group)) == 1

    @pytest.mark.parametrize("group", [
        "",
        _IN_THE_VRF.replace(" ip vrf forwarding Mgmt-vrf\n", ""),
        # Another server's group, and a TACACS+ group's VRF.
        _IN_THE_VRF.replace("ISE-1", "ISE-2"),
        _IN_THE_VRF.replace("radius", "tacacs+"),
        # The group ends at the next line in column 0.
        "aaa group server radius MGMT\n server name ISE-1\ninterface Loopback0\n"
        " ip vrf forwarding Mgmt-vrf\n!\n",
    ])
    def test_a_server_no_group_of_a_vrf_asks(self, group: str) -> None:
        text = _IOSXE + _BY_NAME + group
        assert _hosts("cisco_iosxe_cli", text) == ["192.0.2.9"]
        assert _held("cisco_iosxe_cli", text) == []

    @pytest.mark.parametrize("asked", [
        "aaa group server radius ALL\n server name ISE-1\n!\n",
        "aaa group server radius ALL\n server 192.0.2.9\n!\n",
        "aaa authentication login default group radius local\n",
        "aaa accounting exec default\n action-type start-stop\n group radius\n!\n",
    ])
    def test_a_server_asked_in_both_is_written_and_said(self, asked: str) -> None:
        text = _IOSXE + _BY_NAME + _IN_THE_VRF + asked
        assert _hosts("cisco_iosxe_cli", text) == ["192.0.2.9"]
        [row] = _held("cisco_iosxe_cli", text)
        assert "1 server(s) reached in the global table and" in row

    def test_a_named_group_on_an_aaa_line_is_not_every_server(self) -> None:
        text = _IOSXE + _BY_NAME + _IN_THE_VRF + "aaa authentication login default group MGMT\n"
        assert _hosts("cisco_iosxe_cli", text) == []

    def test_a_server_of_the_groups_own_is_counted(self) -> None:
        own = f"aaa group server radius MGMT\n server-private 192.0.2.4 key {KEY}\n"
        [row] = _held("cisco_iosxe_cli", f"{_IOSXE}{own} ip vrf forwarding Mgmt-vrf\n!\n")
        assert ": 1 server(s) " in row
        assert _held("cisco_iosxe_cli", f"{_IOSXE}{own}!\n") == []


_IN_A_VRF = {
    "arista_eos": f"{_EOS}radius-server host 192.0.2.9 vrf MGMT key {KEY}\n!\n",
    "cisco_iosxe_cli": _IOSXE + _BY_NAME + _IN_THE_VRF,
}
_IN_NONE = {
    "arista_eos": f"{_EOS}radius-server host 192.0.2.9 key {KEY}\n!\n",
    "cisco_iosxe_cli": (
        _IOSXE + _BY_NAME + _IN_THE_VRF.replace(" ip vrf forwarding Mgmt-vrf\n", "")
    ),
}


@pytest.mark.parametrize("source", sorted(_IN_A_VRF))
def test_no_output_has_the_server_and_every_job_is_partial(source: str) -> None:
    for target in list_public_codecs():
        job = _job(source, _IN_A_VRF[source], target)
        assert "192.0.2.9" not in (job.rendered or ""), target
        assert KEY not in (job.rendered or ""), target
        assert job.status.value == "partial", target
    # The same config with no VRF is written, in a job that is not held.
    job = _job(source, _IN_NONE[source])
    assert "192.0.2.9" in job.rendered
    assert job.status.value == "completed"


class TestOs10Ntp:
    _TEXT = "! Version 10.5.4.2\nhostname s1\nntp server 192.0.2.9\nntp server 192.0.2.10\n"

    def _rows(self, text: str) -> list[str]:
        return get_codec("dell_os10").parse(text).dropped_tier3_sections

    @pytest.mark.parametrize("above", [True, False])
    def test_the_servers_of_a_client_in_a_vrf_are_left_out(self, above: bool) -> None:
        line = "ntp enable vrf management\n"
        head, rest = self._TEXT.split("ntp", 1)
        text = f"{head}{line}ntp{rest}" if above else self._TEXT + line
        assert get_codec("dell_os10").parse(text).ntp_servers == []
        [row] = [r for r in self._rows(text) if r.startswith("ntp server: 2 server(s)")]
        assert "ntp enable vrf <name>" in row
        assert HOLDS not in row
        job = _job("dell_os10", text, "arista_eos")
        assert "ntp server" not in job.rendered

    @pytest.mark.parametrize("line", ["", "ntp enable vrf default\n"])
    def test_the_servers_of_a_client_in_the_global_table_are_read(self, line: str) -> None:
        text = self._TEXT + line
        assert get_codec("dell_os10").parse(text).ntp_servers == ["192.0.2.9", "192.0.2.10"]
        assert not [r for r in self._rows(text) if r.startswith("ntp server")]

    def test_a_vrf_and_no_server(self) -> None:
        rows = self._rows("! Version 10.5.4.2\nhostname s1\nntp enable vrf management\n")
        assert not [r for r in rows if "server(s)" in r]


@pytest.mark.parametrize(("source", "head"), [
    ("cisco_nxos", "!Command: show running-config\nversion 9.3(5)\nhostname s1\n"),
    ("aruba_aoscx", "!Version ArubaOS-CX FL.10.13.1000\nhostname s1\n"),
])
def test_a_server_no_reader_takes_has_a_row_of_its_own(source: str, head: str) -> None:
    """NX-OS and AOS-CX: the line is known by its command, not counted
    with the lines that begin with no command."""
    text = f"{head}radius-server host 192.0.2.9 key {KEY}\n"
    rows = get_codec(source).parse(text).dropped_tier3_sections
    assert "radius-server host" in rows
    assert not [row for row in rows if "no command this parser knows" in row], rows
    assert not [row for row in rows if KEY in row or "192.0.2" in row], rows
