"""``set system management-instance`` puts ``fxp0`` and ``em0`` in
``mgmt_junos``, where the static routes of the port are stated.

Juniper's pages (search excerpts) say the statement confines the port to
that instance and "supports only the em0 and fxp0 interfaces"; that its
addresses are in it too is inferred, and no line of a config says it.
"""
from __future__ import annotations

import pytest

from netcanon.migration.codecs.juniper_junos.port_names import may_be_in_the_management_instance
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_text

JUNOS = "juniper_junos"
_HEAD = (
    "set system host-name r1\n"
    "set interfaces ge-0/0/1 unit 0 family inet address 198.51.100.1/24\n"
)
_STATEMENT = "set system management-instance\n"
_ADDRESS = "set interfaces fxp0 unit 0 family inet address 192.0.2.5/24\n"
_ROUTE = (
    "set routing-instances mgmt_junos routing-options static route "
    "0.0.0.0/0 next-hop 192.0.2.1\n"
)
_DESCRIPTION = "set routing-instances mgmt_junos description oob\n"
_ALL = _HEAD + _STATEMENT + _ADDRESS + _ROUTE


def _job(text: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(JUNOS), get_codec(target), text, port_rename_map={},
    )


def _rows(job: MigrationJob) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "management-instance" in row]


@pytest.mark.parametrize("lines, port, vrf", [
    (_STATEMENT + _ADDRESS + _ROUTE, "fxp0", "mgmt_junos"),
    (_STATEMENT + _ADDRESS, "fxp0", "mgmt_junos"),
    (_ADDRESS + _STATEMENT, "fxp0", "mgmt_junos"),
    (_STATEMENT + _ADDRESS.replace("fxp0", "em0"), "em0", "mgmt_junos"),
    (_STATEMENT + "set interfaces fxp0 unit 0 family inet6 address 2001:db8::5/64\n", "fxp0", "mgmt_junos"),
    (_STATEMENT + "set interfaces fxp0 unit 0 family inet dhcp\n", "fxp0", "mgmt_junos"),
    (_STATEMENT + "set interfaces fxp0 description oob\n" + _ROUTE, "fxp0", "mgmt_junos"),
    # In a group, where the group is applied, and only there.
    ("set groups G system management-instance\nset apply-groups G\n" + _ADDRESS, "fxp0", "mgmt_junos"),
    ("set groups G system management-instance\n" + _ADDRESS, "fxp0", ""),
    # Not in force, and not stated.
    (_STATEMENT + "deactivate system management-instance\n" + _ADDRESS + _ROUTE, "fxp0", ""),
    (_ADDRESS + _ROUTE, "fxp0", ""),
    # Not the two ports it is for.
    (_STATEMENT + _ADDRESS.replace("fxp0", "me0"), "me0", ""),
    (_STATEMENT + _ADDRESS.replace("fxp0", "em1"), "em1", ""),
    # Another statement that begins with the words.
    ("set system management-instance-x\n" + _ADDRESS, "fxp0", ""),
    # Nothing says anything of the instance.
    (_STATEMENT + "set interfaces fxp0 description spare\n", "fxp0", ""),
    # What a line states wins, whether or not a device takes it.
    (_STATEMENT + _ADDRESS + "set routing-instances OOB interface fxp0.0\n", "fxp0", "OOB"),
])
def test_the_vrf_the_port_is_read_in(lines: str, port: str, vrf: str) -> None:
    tree = get_codec(JUNOS).parse(_HEAD + lines)
    assert {i.name: i.vrf for i in tree.interfaces} == {port: vrf, "ge-0/0/1": ""}
    named = [r.name for r in tree.routing_instances if r.name == "mgmt_junos"]
    assert named == (["mgmt_junos"] if vrf == "mgmt_junos" else [])


def test_both_ports_are_put_there() -> None:
    tree = get_codec(JUNOS).parse(_ALL + _ADDRESS.replace("fxp0", "em0").replace("2.5", "2.6"))
    assert {i.name: i.vrf for i in tree.interfaces} == {
        "fxp0": "mgmt_junos", "em0": "mgmt_junos", "ge-0/0/1": "",
    }
    assert [r.name for r in tree.routing_instances] == ["mgmt_junos"]


class TestTheOutputOfJunos:
    @pytest.mark.parametrize("more", ["", _ROUTE, _ROUTE + _DESCRIPTION])
    def test_the_statement_is_written_and_no_line_names_the_port(self, more: str) -> None:
        text = _HEAD + _STATEMENT + _ADDRESS + more
        job = _job(text, JUNOS)
        lines = job.rendered.splitlines()
        assert lines.count("set system management-instance") == 1
        stated = [line.replace(" oob", ' "oob"') for line in more.splitlines()]
        assert sorted(line for line in lines if "mgmt_junos" in line) == sorted(stated)
        assert job.status.value == "completed"
        assert _rows(job) == []
        codec = get_codec(JUNOS)
        assert codec.render(codec.parse(job.rendered)) == job.rendered
        assert codec.parse(job.rendered).interfaces == codec.parse(text).interfaces

    def test_a_type_the_config_states_is_kept(self) -> None:
        text = _ALL + "set routing-instances mgmt_junos instance-type virtual-router\n"
        assert "set routing-instances mgmt_junos instance-type virtual-router\n" in _job(text, JUNOS).rendered

    def test_a_vrf_with_a_distinguisher_keeps_its_type(self) -> None:
        text = _ALL + "set routing-instances mgmt_junos route-distinguisher 192.0.2.5:1\n"
        assert "set routing-instances mgmt_junos instance-type vrf\n" in _job(text, JUNOS).rendered

    def test_a_line_that_names_the_port_gives_the_statement(self) -> None:
        text = _ALL + "set routing-instances mgmt_junos interface fxp0.0\n"
        rendered = _job(text, JUNOS).rendered
        assert "set system management-instance\n" in rendered
        assert "interface fxp0.0" not in rendered

    def test_a_port_another_instance_names_stays_there(self) -> None:
        text = _HEAD + _STATEMENT + _ADDRESS + "set routing-instances OOB interface fxp0.0\n"
        job = _job(text, JUNOS)
        assert "set routing-instances OOB interface fxp0.0\n" in job.rendered
        assert "\nset system management-instance" not in job.rendered
        assert len(_rows(job)) == 1

    def test_without_the_statement_none_is_written(self) -> None:
        text = (
            _HEAD + _ADDRESS + "set routing-instances mgmt_junos instance-type virtual-router\n"
            "set routing-instances mgmt_junos interface fxp0.0\n"
        )
        rendered = _job(text, JUNOS).rendered
        assert "management-instance" not in rendered
        assert "set routing-instances mgmt_junos instance-type virtual-router\n" in rendered
        assert "set routing-instances mgmt_junos interface fxp0.0\n" in rendered

    def test_no_type_is_made_up_without_the_statement(self) -> None:
        rendered = _job(_HEAD + _ADDRESS + _ROUTE + _DESCRIPTION, JUNOS).rendered
        assert 'set routing-instances mgmt_junos description "oob"\n' in rendered
        assert "mgmt_junos instance-type" not in rendered

    @pytest.mark.parametrize("source, text", [
        ("cisco_nxos", "hostname sw\n!\ninterface mgmt0\n  ip address 192.0.2.5/24\n"),
        ("aruba_aoscx", "hostname sw\ninterface mgmt\n    no shutdown\n    ip static 192.0.2.5/24\n"),
    ])
    def test_a_port_another_parser_put_in_its_vrf_gives_no_statement(self, source: str, text: str) -> None:
        job = run_plan_with_checked_names(
            get_codec(source), get_codec(JUNOS), text, port_rename_map={},
        )
        assert "unit 0 family inet address 192.0.2.5/24" in job.rendered
        assert "\nset system management-instance" not in job.rendered
        assert job.status.value == "partial"

    def test_the_other_instances_keep_their_type(self) -> None:
        text = _ALL + "set routing-instances RED instance-type vrf\n"
        assert "set routing-instances RED instance-type vrf\n" in _job(text, JUNOS).rendered

    def test_another_platforms_vrf_of_that_name_gives_no_statement(self) -> None:
        text = (
            "hostname sw\n!\nvrf definition mgmt_junos\n !\n address-family ipv4\n exit-address-family\n!\n"
            "interface GigabitEthernet0/0\n vrf forwarding mgmt_junos\n ip address 192.0.2.5 255.255.255.0\n!\nend\n"
        )
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec(JUNOS), text,
            port_rename_map={"GigabitEthernet0/0": "fxp0"},
        )
        assert "\nset system management-instance" not in job.rendered
        assert "interface fxp0 is in VRF mgmt_junos on the source" in job.rendered
        assert job.status.value == "partial"


@pytest.mark.parametrize("target, lines", [
    ("arista_eos", ["vrf instance mgmt_junos", "   vrf mgmt_junos", "ip route vrf mgmt_junos 0.0.0.0/0 192.0.2.1"]),
    ("cisco_iosxr", ["vrf mgmt_junos", " vrf mgmt_junos", "   0.0.0.0/0 192.0.2.1"]),
    ("cisco_nxos", ["vrf context management", "  vrf member management", "  ip route 0.0.0.0/0 192.0.2.1"]),
    ("aruba_aoscx", ["interface mgmt", "    default-gateway 192.0.2.1"]),
])
def test_the_port_and_its_routes_are_in_one_vrf(target: str, lines: list[str]) -> None:
    job = _job(_ALL, target)
    out = job.rendered.splitlines()
    assert [line for line in lines if line not in out] == []
    assert "review:" not in job.rendered
    assert job.status.value == "completed"


@pytest.mark.parametrize("target", ["dell_os10", "fortigate_cli", "opnsense"])
def test_a_target_that_does_not_put_the_port_in_a_vrf_holds_the_job(target: str) -> None:
    """OS10 names the VRF beside the port; the other two have none."""
    assert _job(_HEAD + _STATEMENT + _ADDRESS, target).status.value == "partial"
    assert _job(_HEAD + _ADDRESS, target).status.value == "completed"


class TestTheRows:
    def test_routes_with_no_statement_are_said(self) -> None:
        job = _job(_HEAD + _ADDRESS + _ROUTE, "arista_eos")
        (row,) = _rows(job)
        assert row == (
            "routing-instances mgmt_junos: 1 static route(s) in it, and no `system "
            "management-instance` that puts fxp0 there; the port and the routes are in "
            "two tables, as the config has them"
        )
        assert job.status.value == "completed"

    @pytest.mark.parametrize("lines", [
        _ADDRESS,
        _ROUTE,
        "set interfaces fxp0 description oob\n" + _ROUTE,
        _ADDRESS + _ROUTE.replace("mgmt_junos", "OTHER"),
        _ADDRESS + _ROUTE + "set routing-instances mgmt_junos interface fxp0.0\n",
        _ADDRESS.replace("fxp0", "me0") + _ROUTE,
        _STATEMENT + _ADDRESS + _ROUTE,
    ])
    def test_nothing_is_said_where_the_two_are_not_apart(self, lines: str) -> None:
        assert _rows(_job(_HEAD + lines, "arista_eos")) == []

    @pytest.mark.parametrize("family", [
        "inet6 address 2001:db8::5/64", "inet dhcp", "inet6 dhcpv6-client client-type stateful",
    ])
    def test_an_ipv6_address_or_a_client_alone_counts(self, family: str) -> None:
        text = _HEAD + f"set interfaces em0 unit 0 family {family}\n" + _ROUTE
        (row,) = _rows(_job(text, "arista_eos"))
        assert "puts em0 there" in row

    @pytest.mark.parametrize("lines", [
        "", "set interfaces fxp0 description spare\n", "set interfaces me0 description spare\n",
        _ADDRESS.replace("fxp0", "em1"), _ADDRESS.replace("fxp0", "me1"),
        _ROUTE, _ADDRESS + "set routing-instances OOB interface fxp0.0\n",
    ])
    def test_a_statement_that_puts_no_port_there_is_said(self, lines: str) -> None:
        assert _rows(_job(_HEAD + _STATEMENT + lines, "arista_eos")) == [
            "system management-instance: puts no port in mgmt_junos here (no em0 or fxp0 with "
            "an address or a route, or another instance names it); not translated"
        ]


_NO_MANAGEMENT_PORT = {"cisco_iosxe", "cisco_iosxe_cli", "mikrotik_routeros", "vyos"}
_UNKNOWN = (
    "system management-instance: whether it puts {} in mgmt_junos is not known here, and the output "
    "follows the port's own lines, which name no instance; check on the device which table the port "
    "and its default route are in; the job is partial for this"
)


class TestAPortItMayMove:
    """``me0`` and ``vme``: no page of Juniper's that was read says whether
    the statement moves them."""

    @pytest.mark.parametrize(("name", "asked"), [
        ("me0", True), ("me0.0", True), ("vme", True), ("vme.0", True), ("VME", True),
        ("me0.1", False), ("me1", False), ("em0", False), ("fxp0", False), ("vme0", False), ("ge-0/0/0", False),
    ])
    def test_which_ports_it_is_asked_of(self, name: str, asked: bool) -> None:
        assert may_be_in_the_management_instance(name) is asked

    @pytest.mark.parametrize("target", sorted(set(list_public_codecs()) - {JUNOS}))
    @pytest.mark.parametrize("name", ["me0", "vme"])
    @pytest.mark.parametrize("routes", ["", _ROUTE])
    def test_the_row_holds_the_job(self, name: str, routes: str, target: str) -> None:
        lines = _HEAD + _ADDRESS.replace("fxp0", name) + routes
        job = _job(lines + _STATEMENT, target)
        assert job.status.value == "partial"
        assert _rows(_job(lines, target)) == []
        if target in _NO_MANAGEMENT_PORT:
            # Left out, and listed as such: it is in no table.
            assert _rows(job) == []
            assert job.unresolved_ports == [name]
        else:
            assert _rows(job) == [_UNKNOWN.format(name)]

    @pytest.mark.parametrize("name", ["me0", "vme"])
    def test_the_same_config_without_the_statement_is_completed(self, name: str) -> None:
        lines = _HEAD + _ADDRESS.replace("fxp0", name)
        assert _job(lines, "arista_eos").status.value == "completed"
        assert _job(lines + _STATEMENT, "arista_eos").status.value == "partial"

    @pytest.mark.parametrize("lines", [
        "set interfaces me0 unit 0 family inet dhcp\n",
        "set interfaces me0 unit 0 family inet6 address 2001:db8::5/64\n",
        "set interfaces me0 description oob\n" + _ROUTE,
    ])
    def test_a_client_an_ipv6_address_or_a_route_there_counts(self, lines: str) -> None:
        assert _rows(_job(_HEAD + _STATEMENT + lines, "arista_eos")) == [_UNKNOWN.format("me0")]

    def test_the_two_are_in_one_row(self) -> None:
        lines = _ADDRESS.replace("fxp0", "me0") + _ADDRESS.replace("fxp0", "vme")
        (row,) = _rows(_job(_HEAD + _STATEMENT + lines, "arista_eos"))
        assert row == _UNKNOWN.format("me0, vme")

    def test_beside_a_port_it_moves(self) -> None:
        job = _job(_ALL + _ADDRESS.replace("fxp0", "me0").replace("2.5", "3.5"), "cisco_iosxr")
        assert _rows(job) == [_UNKNOWN.format("me0")]

    def test_the_row_has_the_name_of_the_source(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(JUNOS), get_codec("arista_eos"),
            _HEAD + _STATEMENT + _ADDRESS.replace("fxp0", "me0"), port_rename_map={"me0": "Ethernet9"},
        )
        assert _rows(job) == [_UNKNOWN.format("me0")]

    def test_an_entry_that_leaves_the_port_out_settles_it(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(JUNOS), get_codec("arista_eos"),
            _HEAD + _STATEMENT + _ADDRESS.replace("fxp0", "me0"), port_rename_map={"me0": None},
        )
        assert _rows(job) == []
        assert job.status.value == "completed"

    @pytest.mark.parametrize("statement, written", [
        (_STATEMENT, ["set system management-instance"]),
        ("", []),
        (_STATEMENT + "deactivate system management-instance\n", []),
        ("set groups G system management-instance\n", []),
        # Its group's body is written back, and has it.
        ("set groups G system management-instance\nset apply-groups G\n",
         ["set groups G system management-instance"]),
    ])
    @pytest.mark.parametrize("name", ["me0", "vme"])
    def test_onto_junos_it_is_written_back_once(
        self, name: str, statement: str, written: list[str],
    ) -> None:
        job = _job(_HEAD + statement + _ADDRESS.replace("fxp0", name) + _ROUTE, JUNOS)
        found = [line for line in job.rendered.splitlines() if line.endswith("management-instance")]
        assert found == written
        assert not [row for row in _rows(job) if "not known here" in row]
        assert job.status.value == "completed"

    def test_a_port_in_an_instance_by_a_line_is_not_in_question(self) -> None:
        lines = _ADDRESS.replace("fxp0", "me0") + (
            "set routing-instances OOB instance-type virtual-router\n"
            "set routing-instances OOB interface me0.0\n"
        )
        (row,) = _rows(_job(_HEAD + _STATEMENT + lines, "arista_eos"))
        assert row.startswith("system management-instance: puts no port in mgmt_junos here")

    def test_the_sanitiser_keeps_the_statement(self) -> None:
        given = sanitize_text(_HEAD + _STATEMENT + _ADDRESS.replace("fxp0", "me0"), JUNOS)
        assert given.sanitized_text.count("set system management-instance\n") == 1


class TestTheSanitiser:
    def test_the_platforms_name_stays(self) -> None:
        text = _ALL + _DESCRIPTION + (
            "set routing-instances Tenant_A instance-type virtual-router\n"
            "set routing-instances Tenant_A interface ge-0/0/1.0\n"
        )
        given = sanitize_text(text, JUNOS)
        assert not [s for s in given.substitutions if s.original == "mgmt_junos"]
        assert "Tenant_A" not in given.sanitized_text
        assert "set system management-instance\n" in given.sanitized_text
        assert _ROUTE in given.sanitized_text
        assert "interface fxp0.0" not in given.sanitized_text
        assert "set routing-instances vrf-1 interface ge-0/0/1.0\n" in given.sanitized_text

    def test_the_same_name_on_eos_is_the_operators(self) -> None:
        given = sanitize_text(
            "hostname sw\n!\nvrf instance mgmt_junos\n!\ninterface Management1\n"
            "   vrf mgmt_junos\n   ip address 192.0.2.5/24\n!\nend\n", "arista_eos",
        ).sanitized_text
        assert "mgmt_junos" not in given
