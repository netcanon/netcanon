"""An AOS-S VRRP group is written in the statements HPE's guide has.

HPE's AOS-S 16.11 Multicast and Routing Guide configures a virtual
router in a VLAN (``vrrp vrid <1-255>``) as its ``owner``, the router
one of whose own addresses the group backs up, or as a ``backup`` with
a ``priority`` of 1 through 254; gives it a ``virtual-ip-address`` line
an address ("Additional IP addresses can be configured without
disabling the VR") and an ``advertise-interval`` of 1 through 40
seconds; has ``preempt-mode`` "Enabled by default"; and runs it with
``enable``, "only after configuring the first virtual IP address".  It
has no VRRP authentication.

Up to 0.8.1 the renderer wrote the first address of a group alone,
``preempt`` for ``preempt-mode``, an ``authentication mode
plaintext-password`` line and no interval, and the parser took a group
with no ``preempt`` line for one that does not preempt; the codec's own
parser read all of it back, so a round trip was a match.  So the output
is read here as TEXT, by the statements typed below.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVlan,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.aruba_aoss import parse as aoss_parse
from netcanon.migration.codecs.aruba_aoss import render as aoss_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSS = "aruba_aoss"
KEY = "zzkeyNotReal"

_IP4 = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"

#: Every statement of a group's stanza the renderer may write, as the
#: guide prints it.
DOCUMENTED = tuple(re.compile(form) for form in (
    r"owner",
    r"backup",
    rf"virtual-ip-address {_IP4}",
    r"priority (?:[1-9][0-9]?|1[0-9]{2}|2[0-4][0-9]|25[0-4])",
    r"advertise-interval (?:[1-9]|[1-3][0-9]|40)",
    r"no preempt-mode",
    r"enable",
))


def _stanzas(output: str) -> dict[str, list[str]]:
    """The lines of each ``vrrp vrid`` stanza of *output*, by its
    header, up to its ``exit``; a comment line is left out."""
    found: dict[str, list[str]] = {}
    body: list[str] | None = None
    for line in output.splitlines():
        words = line.strip()
        if words.startswith("vrrp vrid "):
            body = found.setdefault(words, [])
        elif body is not None and words == "exit":
            body = None
        elif body is not None and not words.startswith(";"):
            body.append(words)
    return found


def _what_is_wrong(output: str) -> list[str]:
    """What the VRRP stanzas of *output* hold that the guide does not:
    a line of no documented form, a role that is not first, an owner
    with a priority, and an ``enable`` that is not the last line or has
    no address before it."""
    wrong = []
    for header, body in _stanzas(output).items():
        number = header.rpartition(" ")[2]
        if not number.isdigit() or not 1 <= int(number) <= 255:
            wrong.append(header)
        wrong += [w for w in body if not any(form.fullmatch(w) for form in DOCUMENTED)]
        if body[:1] not in (["owner"], ["backup"]):
            wrong.append(f"{header}: no role first")
        if "owner" in body and any(w.startswith("priority") for w in body):
            wrong.append(f"{header}: an owner with a priority")
        if body[-1:] != ["enable"]:
            wrong.append(f"{header}: enable is not last")
        if not any(w.startswith("virtual-ip-address") for w in body):
            wrong.append(f"{header}: no address")
    return wrong


def _tree(*groups: CanonicalVRRPGroup, source: str = "vyos") -> CanonicalIntent:
    return CanonicalIntent(
        hostname="s1",
        source_vendor=source,
        vlans=[CanonicalVlan(id=30, name="v30")],
        interfaces=[CanonicalInterface(
            name="Vlan30", interface_type="ianaift:l3ipvlan",
            ipv4_addresses=[CanonicalIPv4Address(ip="10.0.30.1", prefix_length=24)],
            vrrp_groups=list(groups),
        )],
    )


def _group(**fields: object) -> CanonicalVRRPGroup:
    return CanonicalVRRPGroup(**{
        "group_id": 10, "virtual_ips": ["10.0.30.254"], **fields,
    })


def _render(*groups: CanonicalVRRPGroup) -> str:
    return get_codec(AOSS).render(_tree(*groups))


#: What each group is written as.
CASES = {
    "a backup of the default priority": (
        _group(), ["backup", "virtual-ip-address 10.0.30.254", "enable"],
    ),
    "every setting": (
        _group(
            virtual_ips=["10.0.30.254", "10.0.30.253"], priority=120,
            preempt=False, advertisement_interval=3,
        ),
        [
            "backup", "virtual-ip-address 10.0.30.254",
            "virtual-ip-address 10.0.30.253", "priority 120",
            "advertise-interval 3", "no preempt-mode", "enable",
        ],
    ),
    "the owner": (
        _group(virtual_ips=["10.0.30.1"], priority=255),
        ["owner", "virtual-ip-address 10.0.30.1", "enable"],
    ),
    # IOS-XE works the role out from the address and prints none.
    "the owner whose source states no priority": (
        _group(virtual_ips=["10.0.30.1"]),
        ["owner", "virtual-ip-address 10.0.30.1", "enable"],
    ),
}


class TestWhatIsWritten:
    @pytest.mark.parametrize("case", CASES)
    def test_a_group(self, case: str) -> None:
        group, body = CASES[case]
        output = _render(group)
        assert _stanzas(output) == {"vrrp vrid 10": body}
        assert _what_is_wrong(output) == []
        assert "review" not in output

    def test_the_owners_priority_of_another_routers_address(self) -> None:
        output = _render(_group(priority=255))
        assert _stanzas(output)["vrrp vrid 10"][0] == "backup"
        assert "priority 254" in _stanzas(output)["vrrp vrid 10"]
        assert "; review: the source gives this router the priority of the " in output
        assert _what_is_wrong(output) == []
        # An AOS-S config that says ``owner`` keeps its word.
        kept = get_codec(AOSS).render(_tree(_group(priority=255), source=AOSS))
        assert _stanzas(kept)["vrrp vrid 10"][0] == "owner"
        assert "review" not in kept

    def test_a_key_is_said_and_not_shown(self) -> None:
        for scheme in ("plain", "md5", "simple", "ah", "carp-key"):
            output = _render(_group(authentication=f"{scheme}:{KEY}"))
            assert KEY not in output, scheme
            assert "; review: AOS-S has no VRRP authentication" in output, scheme
            assert _what_is_wrong(output) == [], scheme

    @pytest.mark.parametrize("interval, line", [
        (1, None), (2, "advertise-interval 2"), (40, "advertise-interval 40"),
    ])
    def test_an_interval_it_takes(self, interval: int, line: str | None) -> None:
        output = _render(_group(advertisement_interval=interval))
        body = _stanzas(output)["vrrp vrid 10"]
        assert [w for w in body if w.startswith("advertise")] == ([line] if line else [])
        assert "review" not in output

    def test_an_interval_it_does_not_take(self) -> None:
        output = _render(_group(advertisement_interval=41))
        assert "advertise-interval" not in "".join(_stanzas(output)["vrrp vrid 10"])
        assert "; review: AOS-S takes an advertise-interval of 1 through 40" in output

    @pytest.mark.parametrize("fields, why", [
        ({"group_id": 0}, "VRRP group 0 is not written: AOS-S takes a vrid of 1 through 255"),
        ({"virtual_ips": []}, "the source states no virtual address for it"),
        ({"virtual_ips": [], "virtual_ipv6s": ["2001:db8::1"]}, "the group has none"),
    ])
    def test_a_group_it_does_not_run_is_said(self, fields: dict, why: str) -> None:
        output = _render(_group(**fields))
        assert _stanzas(output) == {}
        assert "router vrrp" not in output
        (line,) = [n for n in output.splitlines() if "review" in n]
        assert why in line


class TestTheParser:
    @staticmethod
    def _read(*body: str) -> CanonicalVRRPGroup:
        tree = get_codec(AOSS).parse("\n".join([
            'hostname "s1"', "router vrrp", "   ipv4 enable", "   exit",
            "vlan 30", "   ip address 10.0.30.1 255.255.255.0",
            "   vrrp vrid 10", "      virtual-ip-address 10.0.30.254",
            *(f"      {line}" for line in body), "      enable", "      exit",
            "   exit", "",
        ]))
        assert [r for r in tree.dropped_tier3_sections if "vrrp" in r] == []
        (iface,) = [i for i in tree.interfaces if i.vrrp_groups]
        (group,) = iface.vrrp_groups
        return group

    @pytest.mark.parametrize("line, on", [
        ("backup", True),  # no word of preemption: the switch's default
        ("preempt-mode", True), ("no preempt-mode", False),
        # What this codec wrote up to 0.8.1.
        ("preempt", True), ("no preempt", False),
    ])
    def test_preemption(self, line: str, on: bool) -> None:
        assert self._read(line).preempt is on

    def test_an_interval_and_more_addresses(self) -> None:
        group = self._read("virtual-ip-address 10.0.30.253", "advertise-interval 40")
        assert group.virtual_ips == ["10.0.30.254", "10.0.30.253"]
        assert group.advertisement_interval == 40

    @pytest.mark.parametrize("case", CASES)
    def test_what_is_written_is_read_back(self, case: str) -> None:
        group, _ = CASES[case]
        again = get_codec(AOSS).parse(_render(group))
        (iface,) = [i for i in again.interfaces if i.vrrp_groups]
        want = group.model_copy(update={"priority": 255} if "owner" in case else {})
        assert iface.vrrp_groups == [want]


class TestThroughThePipeline:
    #: A Catalyst's VLAN interface with two addresses for the group, its
    #: interval and a key.
    TEXT = (
        "hostname r1\n!\nvlan 30\n name v30\n!\ninterface Vlan30\n"
        " ip address 10.0.30.1 255.255.255.0\n"
        " vrrp 10 ip 10.0.30.254\n vrrp 10 ip 10.0.30.253 secondary\n"
        " vrrp 10 timers advertise 3\n vrrp 10 priority 110\n"
        " no vrrp 10 preempt\n{key}!\nend\n"
    )

    def _job(self, key: str = ""):
        return run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec(AOSS),
            self.TEXT.format(key=key), port_rename_map={},
        )

    def test_a_group_of_another_platform(self) -> None:
        job = self._job()
        assert _stanzas(job.rendered) == {"vrrp vrid 10": [
            "backup", "virtual-ip-address 10.0.30.254",
            "virtual-ip-address 10.0.30.253", "priority 110",
            "advertise-interval 3", "no preempt-mode", "enable",
        ]}
        assert job.status is MigrationJobStatus.completed

    def test_a_key_holds_the_job(self) -> None:
        job = self._job(f" vrrp 10 authentication text {KEY}\n")
        assert job.status is MigrationJobStatus.partial
        assert KEY not in job.rendered
        assert _what_is_wrong(job.rendered) == []
        (row,) = [w for w in job.warnings if "VRRP authentication" in w]
        assert "vlan 30, vrrp vrid 10" in row and KEY not in row


class TestTheChecksCanFail:
    @pytest.mark.parametrize("line", [
        "      preempt",
        f'      authentication mode plaintext-password "{KEY}"',
        "      priority 255",
        "      advertise-interval 41",
        "      virtual-ip-address 10.0.30.254 255.255.255.0",
    ])
    def test_a_line_the_guide_does_not_have(self, line: str) -> None:
        output = _render(_group()).replace("      enable", f"{line}\n      enable")
        assert _what_is_wrong(output) == [line.strip()]

    @pytest.mark.parametrize("old, new, wrong", [
        ("      backup\n", "", "vrrp vrid 10: no role first"),
        ("      enable\n", "", "vrrp vrid 10: enable is not last"),
        ("      virtual-ip-address 10.0.30.254\n", "", "vrrp vrid 10: no address"),
        ("vrrp vrid 10", "vrrp vrid 256", "vrrp vrid 256"),
    ])
    def test_a_stanza_the_switch_refuses(self, old: str, new: str, wrong: str) -> None:
        output = _render(_group())
        assert old in output
        assert wrong in _what_is_wrong(output.replace(old, new, 1))

    def test_a_parser_that_takes_no_line_for_off(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        real = aoss_parse.CanonicalVRRPGroup
        monkeypatch.setattr(
            aoss_parse, "CanonicalVRRPGroup",
            lambda **fields: real(**{**fields, "preempt": False}),
        )
        with pytest.raises(AssertionError):
            TestTheParser().test_preemption("backup", True)

    def test_a_render_that_leaves_no_group_out(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(aoss_render, "_vrrp_group_left_out", lambda group: None)
        assert "vrrp vrid 10: no address" in _what_is_wrong(_render(_group(virtual_ips=[])))
