"""A management port whose config states the global table for it.

With no VRF line a port is in the global table, so ``vrf default`` on one
says nothing new and the name is taken off (``_global_table.py``).  The
management port of AOS-CX and NX-OS is the exception: with no line it is
in a VRF of its platform's own, ``mgmt`` or ``management``.  There the
line says something, and an output without it has the port in another
table than its source, in a job that said ``completed``.

What each output has to say is typed here.  A port with no VRF line on a
platform that has it in the global table then means the same, and is
written as it was: a gap of its own.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_intent, sanitize_text

NXOS, AOSCX = "cisco_nxos", "aruba_aoscx"

#: ``source: (its config with a place for the line, the line)``.
_CONFIG = {
    "arista_eos": (
        "hostname a\n!\ninterface Management1\n{}   ip address 192.0.2.5/24\n!\nend\n",
        "   vrf default\n",
    ),
    "cisco_iosxr": (
        "hostname a\n!\ninterface MgmtEth0/RP0/CPU0/0\n{}"
        " ipv4 address 192.0.2.5 255.255.255.0\n!\nend\n",
        " vrf default\n",
    ),
    "dell_os10": (
        "hostname a\n!\ninterface mgmt1/1/1\n no shutdown\n no ip address dhcp\n{}"
        " ip address 192.0.2.5/24\n!\n",
        " ip vrf forwarding default\n",
    ),
    AOSCX: (
        "hostname a\ninterface mgmt\n    no shutdown\n{}    ip static 192.0.2.5/24\n",
        "    vrf attach default\n",
    ),
    NXOS: (
        "hostname a\ninterface mgmt0\n{}  ip address 192.0.2.5/24\n  no shutdown\n",
        "  vrf member default\n",
    ),
}
#: The platforms whose management port is in the global table with no line.
_GLOBAL_WITH_NO_LINE = ("arista_eos", "cisco_iosxr", "dell_os10")

_ON_NXOS = (
    "  ! review: the source has the port in the global table; NX-OS has it in management, "
    "by Cisco's guide in no other, so the routes of the global table, a default route too, "
    "do not serve it -- state its routes in VRF management"
)
_ON_AOSCX = (
    "    ! review: AOS-CX has a VRF of its own for the management port, mgmt, and no page "
    "found says whether it takes the port in this one -- check that, or put the port and any "
    "routes of VRF default there"
)


def _text(source: str, *lines: str) -> str:
    config, stated = _CONFIG[source]
    return config.format("".join(lines or (stated,)))


def _unstated(source: str) -> str:
    return _CONFIG[source][0].format("")


def _job(source, text, target, ports=None):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=ports or {},
    )


def _stanza(rendered: str, port: str) -> list[str]:
    """The lines under ``interface <port>``."""
    lines = rendered.splitlines()
    start = lines.index(f"interface {port}") + 1
    end = next(
        (n for n, line in enumerate(lines[start:], start) if not line.startswith(" ")), len(lines),
    )
    return lines[start:end]


def _of_the_vrf(rendered: str, port: str) -> list[str]:
    """Those of them that name a VRF."""
    return [line for line in _stanza(rendered, port) if "vrf" in line.lower()]


class TestWhereThePortIsElsewhereWithNoLine:

    @pytest.mark.parametrize("source", [s for s in _CONFIG if s != NXOS])
    def test_onto_nx_os_both_halves_are_said(self, source):
        job = _job(source, _text(source), NXOS)
        assert _of_the_vrf(job.rendered, "mgmt0") == [_ON_NXOS]
        assert "  ip address 192.0.2.5/24" in _stanza(job.rendered, "mgmt0")
        assert job.status.value == "partial"

    @pytest.mark.parametrize("source", [s for s in _CONFIG if s != AOSCX])
    def test_onto_aos_cx_the_line_is_written_and_said(self, source):
        job = _job(source, _text(source), AOSCX)
        assert _of_the_vrf(job.rendered, "mgmt") == [_ON_AOSCX, "    vrf attach default"]
        assert job.status.value == "partial"

    @pytest.mark.parametrize("codec, port, line", [
        (AOSCX, "mgmt", "    vrf attach default"), (NXOS, "mgmt0", "  vrf member default"),
    ])
    def test_onto_itself_the_line_is_written_back(self, codec, port, line):
        job = _job(codec, _text(codec), codec)
        assert _of_the_vrf(job.rendered, port) == [line]
        assert job.status.value == "completed"
        assert _job(codec, job.rendered, codec).rendered == job.rendered

    @pytest.mark.parametrize("codec, header, line", [
        (AOSCX, "interface 1/1/1", "    vrf attach default"),
        (NXOS, "interface Ethernet1/1", "  vrf member default"),
    ])
    def test_a_front_port_beside_it_gets_no_line(self, codec, header, line):
        front = f"{header}\n    no shutdown\n{line}\n"
        rendered = _job(codec, _text(codec) + front, codec).rendered
        assert _of_the_vrf(rendered, header.split()[1]) == []
        assert rendered.splitlines().count(line) == 1

    @pytest.mark.parametrize("codec, port, line", [
        (AOSCX, "mgmt", "    vrf attach RED"), (NXOS, "mgmt0", "  vrf member RED"),
    ])
    def test_a_vrf_the_port_is_given_later_stands(self, codec, port, line):
        tree = get_codec(codec).parse(_text(codec))
        tree.interfaces[0].vrf = "RED"
        assert _of_the_vrf(get_codec(codec).render(tree), port) == [line]

    @pytest.mark.parametrize("source", _GLOBAL_WITH_NO_LINE)
    @pytest.mark.parametrize("target, port", [(NXOS, "mgmt0"), (AOSCX, "mgmt")])
    def test_a_port_with_no_line_is_written_as_it_was(self, source, target, port):
        job = _job(source, _unstated(source), target)
        assert _of_the_vrf(job.rendered, port) == []
        assert job.status.value == "completed"

    @pytest.mark.parametrize("source, own", [(AOSCX, "management"), (NXOS, "mgmt")])
    def test_a_port_the_platform_has_in_its_own_vrf_is_not_said_to_be_global(self, source, own):
        target = NXOS if source == AOSCX else AOSCX
        job = _job(source, _unstated(source), target)
        assert "global table" not in job.rendered
        assert "vrf attach" not in job.rendered
        assert [i.vrf for i in get_codec(target).parse(job.rendered).interfaces] == [own]

    def test_a_port_with_no_address_has_nothing_to_serve(self):
        text = _text("arista_eos").replace("   ip address 192.0.2.5/24\n", "")
        job = _job("arista_eos", text, NXOS)
        assert _of_the_vrf(job.rendered, "mgmt0") == []
        assert job.status.value == "completed"


class TestEveryOtherTarget:

    @pytest.mark.parametrize("source", _GLOBAL_WITH_NO_LINE)
    @pytest.mark.parametrize("target", [t for t in list_public_codecs() if t not in (NXOS, AOSCX)])
    def test_the_line_changes_nothing(self, source, target):
        stated, plain = _job(source, _text(source), target), _job(source, _unstated(source), target)
        assert stated.rendered == plain.rendered
        assert stated.status == plain.status
        assert stated.warnings == plain.warnings

    @pytest.mark.parametrize("source", [AOSCX, NXOS])
    @pytest.mark.parametrize("target", [
        "arista_eos", "cisco_iosxe_cli", "cisco_iosxr", "dell_os10", "juniper_junos",
    ])
    def test_the_port_is_in_no_vrf(self, source, target):
        # (IOS-XE has no name of its own for the port.)
        ports = (
            {"mgmt": "GigabitEthernet1/0/1", "mgmt0": "GigabitEthernet1/0/1"}
            if target == "cisco_iosxe_cli" else None
        )
        job = _job(source, _text(source), target, ports)
        (port,) = [
            i for i in get_codec(target).parse(job.rendered).interfaces
            if any(a.ip == "192.0.2.5" for a in i.ipv4_addresses)
        ]
        assert port.vrf == ""


class TestTheNoteGoesWithThePort:

    @pytest.mark.parametrize("target, port, said", [
        (NXOS, "mgmt0", [_ON_NXOS]), (AOSCX, "mgmt", [_ON_AOSCX, "    vrf attach default"]),
    ])
    @pytest.mark.parametrize("name", ["Management1", "Ethernet1"])
    def test_through_a_port_map(self, name, target, port, said):
        """The operator says which port is the management port."""
        text = _text("arista_eos").replace("Management1", name)
        text = text.replace("   vrf default\n", "   no switchport\n   vrf default\n")
        job = _job("arista_eos", text, target, {name: port})
        assert _of_the_vrf(job.rendered, port) == said

    @pytest.mark.parametrize("target, port", [(NXOS, "Ethernet1/9"), (AOSCX, "1/1/9")])
    def test_a_front_port_it_is_mapped_to_needs_no_line(self, target, port):
        job = _job("arista_eos", _text("arista_eos"), target, {"Management1": port})
        assert _of_the_vrf(job.rendered, port) == []

    @pytest.mark.parametrize("target, port, said", [
        (NXOS, "mgmt0", _ON_NXOS), (AOSCX, "mgmt", "    vrf attach default"),
    ])
    def test_through_a_copy_and_the_sanitiser(self, target, port, said):
        tree = get_codec("arista_eos").parse(_text("arista_eos"))
        tree.interfaces[0].name = port
        for copy in (tree.model_copy(deep=True), tree.model_copy(), sanitize_intent(tree)[0]):
            assert said in get_codec(target).render(copy).splitlines()

    @pytest.mark.parametrize("codec, line", [
        (AOSCX, "    vrf attach default"), (NXOS, "  vrf member default"),
    ])
    def test_a_sanitised_config_has_the_line(self, codec, line):
        assert line in sanitize_text(_text(codec), codec).sanitized_text.splitlines()

    def test_it_is_in_no_answer_of_the_api(self):
        tree = get_codec(AOSCX).parse(_text(AOSCX))
        assert tree.interfaces[0]._named_global
        assert "named_global" not in tree.model_dump_json()


class TestTwoLinesOfOnePort:
    """The last line of the port is where it is."""

    @pytest.mark.parametrize("codec, named, port", [
        (AOSCX, "    vrf attach RED\n", "mgmt"), (NXOS, "  vrf member RED\n", "mgmt0"),
    ])
    def test_a_named_vrf_and_then_the_global_table(self, codec, named, port):
        stated = _CONFIG[codec][1]
        job = _job(codec, _text(codec, named, stated), codec)
        lines = _of_the_vrf(job.rendered, port)
        assert lines[-1] == stated.rstrip("\n")
        assert named.rstrip("\n") not in lines
        assert job.status.value == "partial"
        assert any(
            "RED" in said and "default" in said
            for said in [*job.dropped_tier3_sections, *job.warnings]
        )

    @pytest.mark.parametrize("codec, named, port", [
        (AOSCX, "    vrf attach RED\n", "mgmt"), (NXOS, "  vrf member RED\n", "mgmt0"),
    ])
    def test_the_global_table_and_then_a_named_vrf(self, codec, named, port):
        stated = _CONFIG[codec][1]
        tree = get_codec(codec).parse(_text(codec, stated, named))
        assert [(i.vrf, i._named_global) for i in tree.interfaces] == [("RED", False)]
        job = _job(codec, _text(codec, stated, named), codec)
        assert _of_the_vrf(job.rendered, port)[-1] == named.rstrip("\n")
