"""An EOS VRRP group is written in the statements Arista's manual has.

Arista's "VRRP and VARP" chapter gives a virtual router one primary
address (``vrrp <id> ipv4 <ip>``; "subsequent vrrp ipv4 commands
reassign the virtual router's primary IP address") and any number of
secondary ones (``vrrp <id> ipv4 <ip> secondary``), a ``priority-level``
of 1 through 254, an ``advertisement interval`` of 1 through 255
seconds, a ``session description`` of at most 80 characters, a ``peer
authentication`` key, and tracking by an OBJECT with an action (``vrrp
<id> tracked-object <object> decrement <n>`` or ``shutdown``), the
object made by ``track <object> interface <name> line-protocol``, and
the version of a group's IPv4 addresses (``vrrp <id> ipv4 version
2|3``, 2 where none is stated; IPv6 "only supports version 3").

Up to 0.8.2 the renderer wrote each address of a group with no
``secondary``, so that the switch kept the last one alone, and ``vrrp
<id> track <interface>`` and ``vrrp <id> mac-address <mac>``, which the
manual does not have; the codec's own parser read all of them back, so
a round trip was a match.  So the output is read here as TEXT, line by
line, by the statements typed below, and never by that parser alone.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.arista_eos import render as eos_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

EOS = "arista_eos"
REAL = Path(__file__).resolve().parents[4] / "fixtures" / "real"

_IP4 = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
_1_255 = r"(?:[1-9][0-9]?|1[0-9]{2}|2[0-4][0-9]|25[0-5])"
_1_254 = r"(?:[1-9][0-9]?|1[0-9]{2}|2[0-4][0-9]|25[0-4])"

#: Every statement of a group the renderer may write, as the manual
#: prints it (``[no] vrrp <1-255> ...`` in an interface's stanza).
DOCUMENTED = tuple(re.compile(rf"   {form}") for form in (
    rf"vrrp {_1_255} ipv4 {_IP4}(?: secondary)?",
    rf"vrrp {_1_255} ipv4 version [23]",
    rf"vrrp {_1_255} ipv6 [0-9a-f:.]+",
    rf"vrrp {_1_255} priority-level {_1_254}",
    rf"no vrrp {_1_255} preempt",
    rf"vrrp {_1_255} session description \S.{{0,79}}",
    rf"vrrp {_1_255} advertisement interval {_1_255}",
    rf"vrrp {_1_255} tracked-object \S+ decrement {_1_254}",
    rf"vrrp {_1_255} peer authentication text \S+",
    rf"vrrp {_1_255} peer authentication ietf-md5 key-string 0 \S+",
))

#: The line that makes an object of an interface's line protocol.
_OBJECT = re.compile(r"track (\S+) interface (\S+) line-protocol")


def _what_is_wrong(output: str) -> list[str]:
    """What the VRRP lines of *output* hold that the manual does not:
    a statement of no documented form, a group with two primary
    addresses or a secondary one before its primary, an object no line
    makes, or one made after the group that names it."""
    wrong, made = [], set()
    stanza = ""
    primaries: set[tuple[str, str]] = set()
    for line in output.splitlines():
        if line.lstrip().startswith("!"):
            continue
        if not line.startswith(" "):
            stanza = line
            m = _OBJECT.fullmatch(line)
            if m:
                made.add(m.group(1))
            elif line.startswith("track "):
                wrong.append(line)
            continue
        words = line.split()
        if "vrrp" not in words[:2]:
            continue
        if not any(form.fullmatch(line) for form in DOCUMENTED):
            wrong.append(line)
        elif words[2] == "ipv4" and words[3] != "version":
            group = (stanza, words[1])
            if (words[-1] == "secondary") is not (group in primaries):
                wrong.append(line)
            primaries.add(group)
        elif words[2] == "tracked-object" and words[3] not in made:
            wrong.append(line)
    return wrong


def _tree(*groups: CanonicalVRRPGroup) -> CanonicalIntent:
    return CanonicalIntent(
        hostname="s1",
        source_vendor=EOS,
        interfaces=[
            CanonicalInterface(name="Ethernet1"),
            CanonicalInterface(name="Ethernet2"),
            CanonicalInterface(
                name="Vlan30",
                ipv4_addresses=[CanonicalIPv4Address(ip="10.0.30.1", prefix_length=24)],
                vrrp_groups=list(groups),
            ),
        ],
    )


def _group(**fields: object) -> CanonicalVRRPGroup:
    return CanonicalVRRPGroup(**{
        "group_id": 10, "virtual_ips": ["10.0.30.254"], **fields,
    })


def _lines(output: str) -> list[str]:
    """The ``track`` lines and the lines that name a group."""
    return [
        line for line in output.splitlines()
        if line.startswith("track ") or "vrrp" in line
    ]


FULL = _group(
    virtual_ips=["10.0.30.254", "10.0.30.253", "10.0.30.252"],
    virtual_ipv6s=["2001:db8::fe"],
    priority=120, preempt=False, advertisement_interval=3,
    description="edge pair", authentication="plain:zzkey",
    track_interfaces=["Ethernet2", "Ethernet1"],
    track_decrements={"Ethernet1": 20, "Ethernet2": 30},
)

FULL_LINES = [
    "track TRACK1 interface Ethernet2 line-protocol",
    "track TRACK2 interface Ethernet1 line-protocol",
    "   vrrp 10 ipv4 10.0.30.254",
    "   vrrp 10 ipv4 10.0.30.253 secondary",
    "   vrrp 10 ipv4 10.0.30.252 secondary",
    "   vrrp 10 ipv6 2001:db8::fe",
    "   vrrp 10 priority-level 120",
    "   no vrrp 10 preempt",
    "   vrrp 10 session description edge pair",
    "   vrrp 10 tracked-object TRACK1 decrement 30",
    "   vrrp 10 tracked-object TRACK2 decrement 20",
    "   vrrp 10 advertisement interval 3",
    "   vrrp 10 peer authentication text zzkey",
]


class TestTheRenderer:
    def test_every_statement(self) -> None:
        output = get_codec(EOS).render(_tree(FULL))
        assert _lines(output) == FULL_LINES
        assert _what_is_wrong(output) == []

    def test_a_group_of_version_3(self) -> None:
        """Its version is stated after its IPv4 addresses, and its key is
        not written: version 3 has no authentication (RFC 5798)."""
        output = get_codec(EOS).render(_tree(FULL.model_copy(update={"vrrp_version": 3})))
        assert _lines(output) == [
            *FULL_LINES[:5], "   vrrp 10 ipv4 version 3", *FULL_LINES[5:-1],
            "   ! review: vrrp 10 is written without its key: EOS runs the group "
            "in VRRP version 3, which has no authentication (RFC 5798)",
        ]
        assert _what_is_wrong(output) == []

    def test_a_group_of_version_2_states_none(self) -> None:
        output = get_codec(EOS).render(_tree(FULL.model_copy(update={"vrrp_version": 2})))
        assert _lines(output) == FULL_LINES

    def test_the_md5_key_is_said_to_be_clear_text(self) -> None:
        output = get_codec(EOS).render(_tree(_group(authentication="md5:zzkey")))
        assert "   vrrp 10 peer authentication ietf-md5 key-string 0 zzkey" in _lines(output)
        assert _what_is_wrong(output) == []

    def test_one_object_for_the_groups_of_two_interfaces(self) -> None:
        tree = _tree(
            _group(track_interfaces=["Ethernet1"], track_decrements={"Ethernet1": 20}),
            _group(group_id=11, virtual_ips=["10.0.30.253"],
                   track_interfaces=["Ethernet1"], track_decrements={"Ethernet1": 40}),
        )
        output = get_codec(EOS).render(tree)
        assert [line for line in _lines(output) if "TRACK" in line] == [
            "track TRACK1 interface Ethernet1 line-protocol",
            "   vrrp 10 tracked-object TRACK1 decrement 20",
            "   vrrp 11 tracked-object TRACK1 decrement 40",
        ]

    @pytest.mark.parametrize(("fields", "said", "written"), [
        ({"priority": 255}, "vrrp 10 has priority 255: 254, the nearest EOS takes, is written",
         ["   vrrp 10 priority-level 254"]),
        ({"priority": 0}, "vrrp 10 has priority 0: 1, the nearest EOS takes, is written",
         ["   vrrp 10 priority-level 1"]),
        ({"track_interfaces": ["Ethernet1"]},
         "vrrp 10 tracks Ethernet1, and the source states no decrement: EOS tracks "
         "by a decrement or a shutdown, so the tracking is not written", []),
        ({"track_interfaces": ["uplink one"], "track_decrements": {"uplink one": 5}},
         "vrrp 10 tracks uplink one, a name of more than one word, which no track "
         "line takes: the tracking is not written", []),
        ({"advertisement_interval": 256},
         "vrrp 10 advertises every 256 seconds, past the 255 EOS takes: the "
         "interval is not written", []),
        ({"description": "d" * 81},
         "the description of vrrp 10 is longer than the 80 characters EOS takes: it "
         "is not written", []),
        ({"virtual_mac": "00:00:5e:00:01:63"},
         "the source gives vrrp 10 a MAC of its own, which no EOS statement sets: "
         "the group answers with the MAC VRRP gives it", []),
        ({"authentication": "md5:"},
         "vrrp 10 states an authentication type and no key: none is written", []),
    ])
    def test_what_eos_does_not_take(
        self, fields: dict, said: str, written: list[str],
    ) -> None:
        output = get_codec(EOS).render(_tree(_group(**fields)))
        assert _lines(output) == [
            f"   ! review: {said}" if line is None else line
            for line in ["   vrrp 10 ipv4 10.0.30.254", None, *written]
        ]
        assert _what_is_wrong(output) == []

    @pytest.mark.parametrize("group_id", [0, 256])
    def test_a_group_eos_has_no_number_for(self, group_id: int) -> None:
        output = get_codec(EOS).render(_tree(_group(
            group_id=group_id, track_interfaces=["Ethernet1"],
            track_decrements={"Ethernet1": 5},
        )))
        assert _lines(output) == [
            f"   ! review: vrrp group {group_id} is not written: an EOS group is "
            "1 through 255",
        ]


def _config(*lines: str) -> str:
    return "\n".join([
        "hostname s1", "track ETH1 interface Ethernet1 line-protocol", "!",
        "interface Vlan30", "   ip address 10.0.30.1/24",
        *(f"   {line}" for line in lines), "!", "",
    ])


def _read(*lines: str) -> tuple[CanonicalVRRPGroup, list[str]]:
    """Group 10 and the rows of a config with *lines* in its interface."""
    tree = get_codec(EOS).parse(_config(*lines))
    (iface,) = [i for i in tree.interfaces if i.name == "Vlan30"]
    (group,) = iface.vrrp_groups
    return group, tree.dropped_tier3_sections


class TestTheParser:
    def test_the_renderers_own_output(self) -> None:
        codec = get_codec(EOS)
        tree = codec.parse(codec.render(_tree(FULL)))
        (iface,) = [i for i in tree.interfaces if i.name == "Vlan30"]
        # A group that states no version is read as EOS runs it: version 2,
        # its IPv4 addresses' default.
        assert iface.vrrp_groups == [FULL.model_copy(update={"vrrp_version": 2})]
        assert tree.dropped_tier3_sections == []

    @pytest.mark.parametrize(("line", "field", "value"), [
        ("vrrp 10 priority-level 110", "priority", 110),
        ("vrrp 10 priority 110", "priority", 110),
        ("vrrp 10 advertisement interval 5", "advertisement_interval", 5),
        ("vrrp 10 timers advertise 5", "advertisement_interval", 5),
        ("vrrp 10 session description edge pair", "description", "edge pair"),
        ("vrrp 10 description edge pair", "description", "edge pair"),
        ("vrrp 10 peer authentication text zz", "authentication", "plain:zz"),
        ("vrrp 10 authentication text zz", "authentication", "plain:zz"),
        ("vrrp 10 peer authentication ietf-md5 key-string 0 zz", "authentication", "md5:zz"),
        ("vrrp 10 peer authentication ietf-md5 key-string zz", "authentication", "md5:zz"),
        ("vrrp 10 authentication md5 key-string zz", "authentication", "md5:zz"),
        ("vrrp 10 tracked-object ETH1 decrement 9", "track_decrements", {"Ethernet1": 9}),
        ("vrrp 10 mac-address 00:00:5e:00:01:63", "virtual_mac", "00:00:5e:00:01:63"),
    ])
    def test_both_forms_of_a_statement(self, line: str, field: str, value: object) -> None:
        group, _ = _read("vrrp 10 ipv4 10.0.30.254", line)
        assert getattr(group, field) == value
        # The group of the config as the parser gives it: one of IPv4
        # addresses that states no version, which EOS runs in version 2.
        bare = _group(vrrp_version=2)
        others = {
            name for name in CanonicalVRRPGroup.model_fields
            if getattr(group, name) != getattr(bare, name)
        }
        assert others - {field} <= {"track_interfaces"}

    @pytest.mark.parametrize(("lines", "addresses"), [
        (["vrrp 10 ipv4 10.0.30.254", "vrrp 10 ipv4 10.0.30.253 secondary"],
         ["10.0.30.254", "10.0.30.253"]),
        # The primary is the primary wherever its line stands.
        (["vrrp 10 ipv4 10.0.30.253 secondary", "vrrp 10 ipv4 10.0.30.254"],
         ["10.0.30.254", "10.0.30.253"]),
        # A later primary replaces the one before it.
        (["vrrp 10 ipv4 10.0.30.250", "vrrp 10 ipv4 10.0.30.253 secondary",
          "vrrp 10 ipv4 10.0.30.254"], ["10.0.30.254", "10.0.30.253"]),
        # The older spelling, and one secondary stated twice.
        (["vrrp 10 ip 10.0.30.254", "vrrp 10 ipv4 10.0.30.253 secondary",
          "vrrp 10 ipv4 10.0.30.253 secondary"], ["10.0.30.254", "10.0.30.253"]),
        # ``010`` is group 10: its primary replaces the one before it.
        (["vrrp 010 ipv4 10.0.30.250", "vrrp 10 ipv4 10.0.30.254"], ["10.0.30.254"]),
    ])
    def test_the_addresses_of_a_group(self, lines: list[str], addresses: list[str]) -> None:
        group, _ = _read(*lines)
        assert group.virtual_ips == addresses

    @pytest.mark.parametrize("line", [
        "vrrp 10 peer authentication ietf-md5 key-string 7 zzcoded",
        "vrrp 10 peer authentication text 7 zzcoded",
        "vrrp 10 authentication md5 key-string 7 zzcoded",
    ])
    def test_a_key_the_switch_has_coded_is_no_key(self, line: str) -> None:
        group, rows = _read("vrrp 10 ipv4 10.0.30.254", line)
        assert group.authentication == ""
        assert [r for r in rows if r.startswith("interface vrrp ")] == [
            "interface vrrp authentication: 1 group(s) (Vlan30 vrrp 10) state a key in "
            "a form this parser does not read (one the switch has coded is no key on "
            "another device): the group is translated without it",
        ]
        assert "zzcoded" not in " ".join(rows)

    def test_a_group_no_record_holds(self) -> None:
        tree = get_codec(EOS).parse(_config("vrrp 4096 ipv4 10.0.30.254"))
        assert not [g for i in tree.interfaces for g in i.vrrp_groups]
        assert [r for r in tree.dropped_tier3_sections if "of another kind" in r]


IOS = (
    "hostname r1\n!\n"
    "track 1 interface GigabitEthernet1/0/2 line-protocol\n!\n"
    "interface GigabitEthernet1/0/1\n"
    " no switchport\n"
    " ip address 192.0.2.2 255.255.255.0\n"
    " vrrp 1 ip 192.0.2.1\n"
    " vrrp 1 ip 192.0.2.9 secondary\n"
    " vrrp 1 priority 110\n"
    " vrrp 1 track 1\n!\n"
    "interface GigabitEthernet1/0/2\n"
    " no switchport\n"
    " ip address 198.51.100.1 255.255.255.0\n!\nend\n"
)

#: The committed configurations with an IETF VRRP group, and how many
#: ``vrrp`` lines the EOS output of each has.
COMMITTED = {
    ("cisco_iosxe_cli", "batfish_iosxe_basic_vrrp.txt"): 2,
}


class TestThroughThePipeline:
    def test_a_second_address_is_a_secondary_one(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec(EOS), IOS, port_rename_map={},
        )
        output = job.rendered or ""
        assert _what_is_wrong(output) == []
        assert _lines(output) == [
            "track TRACK1 interface Ethernet2 line-protocol",
            "   vrrp 1 ipv4 192.0.2.1",
            "   vrrp 1 ipv4 192.0.2.9 secondary",
            "   vrrp 1 priority-level 110",
            # 10, Cisco's default where the line states none.
            "   vrrp 1 tracked-object TRACK1 decrement 10",
        ]
        assert job.status == MigrationJobStatus.completed

    def test_a_tracked_interface_with_no_decrement_holds_the_job(self) -> None:
        text = _config("vrrp 10 ipv4 10.0.30.254", "vrrp 10 tracked-object ETH1")
        job = run_plan_with_checked_names(
            get_codec(EOS), get_codec(EOS), text, port_rename_map={},
        )
        assert job.status == MigrationJobStatus.partial
        assert [w for w in job.warnings if "the source states no decrement" in w]

    @pytest.mark.parametrize(("source", "name"), sorted(COMMITTED))
    def test_a_committed_configuration(self, source: str, name: str) -> None:
        (path,) = REAL.rglob(name)
        job = run_plan_with_checked_names(
            get_codec(source), get_codec(EOS), path.read_text(encoding="utf-8"),
            port_rename_map={},
        )
        assert _what_is_wrong(job.rendered or "") == []
        assert len(_lines(job.rendered or "")) == COMMITTED[source, name]


class TestTheChecksCanFail:
    @pytest.mark.parametrize("line", [
        "   vrrp 10 track Ethernet1 decrement 20",
        "   vrrp 10 mac-address 00:00:5e:00:01:63",
        "   vrrp 10 priority 110",
        "   vrrp 10 priority-level 255",
        "   vrrp 10 timers advertise 3",
        "   vrrp 0 ipv4 10.0.30.254",
        "   vrrp 10 tracked-object ETH1",
        "   vrrp 10 tracked-object NONE decrement 5",
        "   vrrp 10 session description " + "d" * 81,
        "   vrrp 10 ipv4 10.0.30.253",
        "   vrrp 11 ipv4 10.0.30.253 secondary",
    ])
    def test_a_line_the_manual_does_not_have(self, line: str) -> None:
        text = _config("vrrp 10 ipv4 10.0.30.254")
        assert _what_is_wrong(text) == []
        bad = text.replace("   vrrp 10 ipv4 10.0.30.254\n", f"   vrrp 10 ipv4 10.0.30.254\n{line}\n")
        assert _what_is_wrong(bad) == [line]

    def test_an_object_made_after_the_group(self) -> None:
        lines = _config(
            "vrrp 10 ipv4 10.0.30.254", "vrrp 10 tracked-object ETH1 decrement 5",
        ).splitlines()
        made = lines.pop(1)
        assert _what_is_wrong("\n".join([*lines, made])) == [
            "   vrrp 10 tracked-object ETH1 decrement 5",
        ]

    def test_a_renderer_that_makes_no_object(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(eos_render, "_track_objects", lambda tree: {})
        with pytest.raises(AssertionError):
            TestTheRenderer().test_every_statement()
