"""A port the source says is routed (``no switchport``) and that has no
address is in no VLAN, and the output says so.

Up to 0.8.2 four parsers read the line and kept nothing of it, or did
not read it, so the port came out as a switched one: in the switch's
default VLAN, in a job that said nothing.  Each case is read from the
text of the output.  A port is found by its description, so that no
case rests on what the port translator calls it.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_LINE = "no switchport"
_SOURCES = ("arista_eos", "cisco_iosxe_cli", "cisco_nxos", "dell_os10")
#: The targets whose ports are switched until the config says otherwise
#: and that have the line.  (IOS-XE has it where something says that the
#: target is a switch: test_a_routed_port_of_a_catalyst.py.)
_TARGETS = ("arista_eos", "cisco_nxos", "dell_os10")

_PORT = {
    "arista_eos": "Ethernet2",
    "cisco_iosxe_cli": "GigabitEthernet1/0/2",
    "cisco_nxos": "Ethernet1/2",
    "dell_os10": "ethernet1/1/2",
}
_GROUP = {
    "arista_eos": "Port-Channel5",
    "cisco_iosxe_cli": "Port-channel5",
    "cisco_nxos": "port-channel5",
    "dell_os10": "port-channel5",
}
#: Another name of the target, for a port map.
_OTHER = {
    "arista_eos": "Ethernet7",
    "cisco_nxos": "Ethernet1/7",
    "dell_os10": "ethernet1/1/7",
}


def _job(source: str, target: str, text: str, ports: dict | None = None):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=ports or {},
    )


def _config(*stanzas: tuple[str, tuple[str, ...]]) -> str:
    """A config of these interfaces, each a name and its lines."""
    return "hostname s1\n!\n" + "".join(
        f"interface {name}\n" + "".join(f" {line}\n" for line in lines) + "!\n"
        for name, lines in stanzas
    )


def _spare(source: str, *lines: str, name: str | None = None) -> str:
    return _config((name or _PORT[source], ("description spare", *lines)))


def _stanza(output: str, label: str = "spare") -> list[str]:
    """The header and the lines of the one interface described as
    *label*."""
    stanzas: list[list[str]] = []
    for line in output.splitlines():
        if line.startswith("interface "):
            stanzas.append([line])
        elif line.startswith(" ") and stanzas:
            stanzas[-1].append(line.strip())
    found = [
        lines for lines in stanzas
        if any(line.replace('"', "") in (f"description {label}", f"name {label}")
               for line in lines)
    ]
    assert len(found) == 1, f"{len(found)} stanzas are described as {label}"
    return found[0]


def _noted(codec: str, text: str) -> list[bool]:
    return [iface._no_switchport for iface in get_codec(codec).parse(text).interfaces]


@pytest.mark.parametrize("source", _SOURCES)
class TestThePortIsWrittenAsOneInNoVlan:
    @pytest.mark.parametrize("target", _TARGETS)
    def test_a_port(self, source, target):
        out = _job(source, target, _spare(source, _LINE)).rendered
        assert _LINE in _stanza(out)
        assert _noted(target, out) == [True]

    @pytest.mark.parametrize("target", _TARGETS)
    def test_a_port_channel(self, source, target):
        out = _job(source, target, _spare(source, _LINE, name=_GROUP[source])).rendered
        assert _LINE in _stanza(out)

    @pytest.mark.parametrize("target", _TARGETS)
    def test_a_port_that_does_not_say_it(self, source, target):
        assert _LINE not in _job(source, target, _spare(source)).rendered

    @pytest.mark.parametrize("target", _TARGETS)
    def test_the_note_follows_the_port_through_a_map(self, source, target):
        out = _job(
            source, target, _spare(source, _LINE), {_PORT[source]: _OTHER[target]},
        ).rendered
        stanza = _stanza(out)
        assert stanza[0] == f"interface {_OTHER[target]}"
        assert _LINE in stanza


@pytest.mark.parametrize("source", _SOURCES)
class TestTheLineMetLast:
    @pytest.mark.parametrize(("lines", "routed"), [
        ((_LINE,), True),
        ((_LINE, "switchport"), False),
        (("switchport", _LINE), True),
    ])
    def test_in_one_stanza(self, source, lines, routed):
        assert _noted(source, _spare(source, *lines)) == [routed]

    @pytest.mark.parametrize(("first", "second", "routed"), [
        (_LINE, "switchport", False),
        ("switchport", _LINE, True),
        (_LINE, "mtu 1500", True),
    ])
    def test_in_a_second_stanza_of_the_port(self, source, first, second, routed):
        """One record a name or one a stanza: every record says it."""
        text = _config((_PORT[source], (first,)), (_PORT[source], (second,)))
        assert set(_noted(source, text)) == {routed}

    @pytest.mark.parametrize("lines", [
        (_LINE, "switchport mode access"),
        ("switchport mode access", _LINE),
    ])
    def test_a_switchport_mode_does_not_take_it_back(self, source, lines):
        """Only a ``switchport`` alone does.  Up to 0.9.0 the mode
        stood, and the port came out in the VLAN of its access line."""
        assert _noted(source, _spare(source, *lines)) == [True]


@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("switched_first", [True, False])
def test_of_two_ports_on_one_name_the_mode_stands(target, switched_first):
    """A port map puts a switched port and a routed one on one name."""
    stanzas = [
        ("ethernet1/1/1", ("switchport mode access", "switchport access vlan 10")),
        ("ethernet1/1/2", (_LINE,)),
    ]
    text = _config(*(stanzas if switched_first else reversed(stanzas)))
    ports = {"ethernet1/1/1": _OTHER[target], "ethernet1/1/2": _OTHER[target]}
    assert _LINE not in _job("dell_os10", target, text, ports).rendered


class TestAMemberOfAPortChannel:
    """OS10 prints ``no switchport`` on every member, whatever its port
    channel is."""

    _MEMBER = ("ethernet1/1/2", (
        "description member", "channel-group 5 mode active", _LINE,
    ))

    def _run(self, target: str, *group: str) -> str:
        text = _config(
            *([("port-channel5", ("description group", *group))] if group else []),
            self._MEMBER,
        )
        return _job("dell_os10", target, text).rendered

    @pytest.mark.parametrize("target", ["arista_eos", "cisco_nxos"])
    def test_of_a_switched_one(self, target):
        out = self._run(target, "switchport mode trunk", "switchport trunk allowed vlan 10")
        assert _LINE not in out
        assert "channel-group 5 mode active" in _stanza(out, "member")

    @pytest.mark.parametrize("target", ["arista_eos", "cisco_nxos"])
    def test_of_one_that_says_nothing(self, target):
        assert _LINE not in self._run(target, "mtu 9216")

    @pytest.mark.parametrize("target", ["arista_eos", "cisco_nxos"])
    def test_of_one_with_no_stanza(self, target):
        assert _LINE not in self._run(target)

    @pytest.mark.parametrize("group", [
        (_LINE, "ip address 192.0.2.1/24"), (_LINE,),
    ])
    def test_of_a_routed_one(self, group):
        """On NX-OS the member has the line, ahead of its group.  On EOS
        the port channel's line is the one that counts."""
        nxos = self._run("cisco_nxos", *group)
        member = _stanza(nxos, "member")
        assert _LINE in _stanza(nxos, "group")
        assert member.index(_LINE) < member.index("channel-group 5 mode active")
        eos = self._run("arista_eos", *group)
        assert _LINE in _stanza(eos, "group")
        assert _LINE not in _stanza(eos, "member")

    def test_a_member_in_a_switchport_mode_keeps_it(self):
        text = _config(
            ("port-channel5", ("ip address 192.0.2.1/24",)),
            ("ethernet1/2", (
                "description member", "switchport mode trunk",
                "channel-group 5 mode active",
            )),
        )
        out = _job("cisco_nxos", "cisco_nxos", text).rendered
        assert _LINE not in _stanza(out, "member")


#: AOS-S has no name for a port of a module other than 0, so with no
#: entry the port translator leaves these two out and says so.
_ON_AOSS = {
    "cisco_nxos": {"Ethernet1/2": "2"},
    "dell_os10": {"ethernet1/1/2": "2"},
}


def _to_aoss(source: str, text: str):
    return _job(source, "aruba_aoss", text, _ON_AOSS.get(source))


class TestOnAosS:
    """AOS-S has no form for a port in no VLAN."""

    @staticmethod
    def _said(job) -> list[str]:
        return [w for w in map(str, job.warnings) if "in no VLAN" in w]

    @pytest.mark.parametrize("source", _SOURCES)
    def test_a_port_that_is_up_holds_the_job(self, source):
        job = _to_aoss(source, _spare(source, _LINE, "no shutdown"))
        said = [line for line in _stanza(job.rendered) if "review:" in line]
        assert len(said) == 1
        assert "the port remains in the default VLAN" in said[0]
        assert job.status.value == "partial"
        assert len(self._said(job)) == 1

    @pytest.mark.parametrize("source", _SOURCES)
    def test_a_port_that_is_shut_does_not(self, source):
        job = _to_aoss(source, _spare(source, _LINE, "shutdown"))
        plain = _to_aoss(source, _spare(source, "shutdown"))
        stanza = _stanza(job.rendered)
        assert "disable" in stanza
        assert any("before it is enabled" in line for line in stanza)
        assert not any("review:" in line for line in stanza)
        assert (job.status, job.warnings) == (plain.status, plain.warnings)

    def test_a_port_that_does_not_say_it(self):
        job = _to_aoss("dell_os10", _spare("dell_os10", "no shutdown"))
        assert _stanza(job.rendered)[0] == "interface 2"
        assert "in no VLAN" not in job.rendered

    def test_a_port_with_an_address_has_the_line_of_its_address(self):
        text = _spare("dell_os10", _LINE, "ip address 192.0.2.1/24", "no shutdown")
        job = _to_aoss("dell_os10", text)
        assert "address 192.0.2.1" in job.rendered
        assert not self._said(job)

    def test_a_port_map_moves_the_line(self):
        job = _job(
            "dell_os10", "aruba_aoss", _spare("dell_os10", _LINE, "no shutdown"),
            {"ethernet1/1/2": "24"},
        )
        stanza = _stanza(job.rendered)
        assert stanza[0] == "interface 24"
        assert any("review:" in line for line in stanza)

    def test_a_member_of_a_port_channel_has_none(self):
        text = _config(
            ("port-channel5", ("switchport mode trunk", "switchport trunk allowed vlan 10")),
            ("ethernet1/1/2", ("no shutdown", "channel-group 5 mode active", _LINE)),
        )
        job = _to_aoss("dell_os10", text)
        assert "trunk 2 " in job.rendered
        assert not self._said(job)


#: The 802.1Q line of a sub-interface.  OS10's states no tag that is read.
_TAG = {
    "arista_eos": "encapsulation dot1q vlan {}",
    "cisco_iosxe_cli": "encapsulation dot1Q {}",
    "cisco_nxos": "encapsulation dot1q {}",
}


@pytest.mark.parametrize("source", _TAG)
class TestOnAosSWithSubInterfaces:
    """The usual form of a routed port: no address of its own, and
    sub-interfaces.  AOS-S has each as the VLAN of its tag, tagged on
    the port, or refuses it."""

    @staticmethod
    def _jobs(source: str, *units: tuple[int, str]):
        """The job of a port that says it is routed, and of the same
        port without the line.  *units*: a tag and the unit's state."""
        port = _PORT[source]
        stanzas = [
            (f"{port}.{tag}", (
                _TAG[source].format(tag),
                f"ip address 192.0.2.{n * 16 + 1} 255.255.255.240"
                if source == "cisco_iosxe_cli" else f"ip address 192.0.2.{n * 16 + 1}/28",
                state,
            ))
            for n, (tag, state) in enumerate(units)
        ]
        return [
            _to_aoss(source, _config(
                (port, ("description spare", *line, "no shutdown")), *stanzas,
            ))
            for line in ((_LINE,), ())
        ]

    @pytest.mark.parametrize("units", [
        ((100, "no shutdown"),),
        ((100, "no shutdown"), (200, "shutdown")),
    ], ids=["written", "one-of-two-written"])
    def test_a_port_that_is_tagged_has_no_line(self, source, units):
        """It is in a VLAN of the output, and out of the default VLAN:
        its untagged frames are in none, as on the source."""
        job, plain = self._jobs(source, *units)
        port = _stanza(job.rendered)[0].removeprefix("interface ")
        lines = job.rendered.splitlines()
        assert f"   tagged {port}" in lines
        assert f"   no untagged {port}" in lines
        assert not any("review:" in line for line in _stanza(job.rendered))
        assert (job.rendered, job.status, job.warnings) == (
            plain.rendered, plain.status, plain.warnings,
        )

    def test_a_port_whose_units_are_all_refused_has_it(self, source):
        """No VLAN of the output names it, so it stays in the default
        VLAN.  The refused unit holds the job on its own."""
        job, plain = self._jobs(source, (100, "shutdown"))
        said = [line for line in _stanza(job.rendered) if "review:" in line]
        assert len(said) == 1
        assert "the port remains in the default VLAN" in said[0]
        assert not any(
            line.lstrip().startswith(("tagged ", "no untagged "))
            for line in job.rendered.splitlines()
        )
        assert job.status == plain.status
        assert plain.status.value == "partial"
        assert len(job.warnings) == len(plain.warnings) + 1


def test_every_other_target_is_written_as_before():
    """The others have such a port in no VLAN with no line of their own
    for it.  IOS-XE has a comment line (its own test module)."""
    others = [
        name for name in list_public_codecs()
        if name not in (*_TARGETS, "aruba_aoss", "cisco_iosxe_cli")
    ]
    assert len(others) >= 7
    for target in others:
        with_line, without = (
            _job("dell_os10", target, _spare("dell_os10", *lines)).rendered
            for lines in ((_LINE,), ())
        )
        assert with_line == without, target


def test_the_note_is_in_no_answer_of_the_api():
    tree = get_codec("dell_os10").parse(_spare("dell_os10", _LINE))
    assert tree.interfaces[0]._no_switchport
    assert "no_switchport" not in tree.model_dump_json()
