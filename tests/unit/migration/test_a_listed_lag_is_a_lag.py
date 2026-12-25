"""A name in the config's own list of LAGs is a LAG, whatever it looks like.

The port translator asks the source codec's classifier what a name is,
and the classifier has only the name.  Two platforms let an operator
name a LAG freely, so the name can be shaped like a port's: a RouterOS
bond called ``ether9``, a FortiOS aggregate called ``wan1``, or the
stock ``fortilink``, which the FortiOS classifier knows as a port of
some models.  Such a LAG came out as two things: its members in a LAG
of the target, and its address on a PHYSICAL port (``fortilink`` on
port 1 or its like), in a job that said ``completed``.

The parser read the list, so the translator goes by it.  What is held
here, onto every public codec but the source's own:

* a LAG named like a port is the LAG of its number, address and
  members together, and a port of the same name that is no LAG goes
  where it always went;
* two LAGs that end in one number are said (``fused_ports``), and the
  job is ``partial``; the same where an entry sends one there;
* a LAG with no number in its name is left and listed, an entry
  settles it, and a warning says its members may be in no LAG;
* everything that refers to the LAG names it as the LAG is named.

The names each target has for port N and LAG N are typed here, not
asked of the codec: the output is read as text and with the target's
own parser.

See also: ``test_port_names.py`` (the translator),
``test_run_plan_with_models.py`` (with both devices declared), and
``codecs/juniper_junos/test_a_bundle_number_is_its_own.py``.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalLAG,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
    CanonicalVxlan,
)
from netcanon.migration.canonical.port_names import translate_port_names
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: ``target: (the name of port N, the name of LAG N)``, typed from each
#: platform's grammar.
_NAMES: dict[str, tuple[str, str]] = {
    "arista_eos": ("Ethernet{}", "Port-Channel{}"),
    "aruba_aoscx": ("1/1/{}", "lag {}"),
    "aruba_aoss": ("{}", "Trk{}"),
    "cisco_iosxe": ("GigabitEthernet0/{}", "Port-channel{}"),
    "cisco_iosxe_cli": ("GigabitEthernet0/{}", "Port-channel{}"),
    "cisco_iosxr": ("GigabitEthernet0/0/0/{}", "Bundle-Ether{}"),
    "cisco_nxos": ("Ethernet0/{}", "port-channel{}"),
    "dell_os10": ("ethernet1/1/{}", "port-channel{}"),
    "fortigate_cli": ("port{}", "LAG{}"),
    "juniper_junos": ("ge-0/0/{}", "ae{}"),
    "mikrotik_routeros": ("ether{}", "bond{}"),
    "opnsense": ("igb{}", "lagg{}"),
    "vyos": ("eth{}", "bond{}"),
}

#: Targets that hold a LAG's name in no other field than a number, or
#: that have no LAG in their tree at all: read by the address alone.
_NO_LAG_IS_READ_BACK = {"cisco_iosxe"}


def _others(source: str) -> list[str]:
    return [name for name in _NAMES if name != source]


_FORTIOS_JOBS = _others("fortigate_cli")
_ROUTEROS_JOBS = _others("mikrotik_routeros")


def _fortios(*lags: str, ports: tuple[str, ...] = ()) -> str:
    """Aggregates of two ports each (port3 and port4, port5 and port6),
    and ports of their own, each with an address: 10.9.1.1, 10.9.2.1."""
    edits = []
    for at, name in enumerate(lags, 1):
        first = 2 * at + 1
        edits.append(
            f'    edit "{name}"\n        set ip 10.9.{at}.1 255.255.255.0\n'
            f'        set type aggregate\n'
            f'        set member "port{first}" "port{first + 1}"\n    next\n'
        )
    for at, name in enumerate(ports, len(lags) + 1):
        edits.append(
            f'    edit "{name}"\n        set ip 10.9.{at}.1 255.255.255.0\n'
            f'        set type physical\n    next\n'
        )
    return "config system interface\n" + "".join(edits) + "end\n"


def _routeros(*bonds: str, ports: tuple[str, ...] = ()) -> str:
    """The same of RouterOS bonds and ports."""
    lines = ["# RouterOS 7.10", "/interface bonding"] if bonds else ["# RouterOS 7.10"]
    for at, name in enumerate(bonds, 1):
        first = 2 * at + 1
        lines.append(f"add mode=802.3ad name={name} slaves=ether{first},ether{first + 1}")
    lines.append("/ip address")
    for at, name in enumerate([*bonds, *ports], 1):
        lines.append(f"add address=10.9.{at}.1/24 interface={name}")
    return "\n".join(lines) + "\n"


def _job(
    source: str, target: str, text: str, port_map: dict[str, str | None] | None = None,
) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=dict(port_map or {}),
    )


def _holders(job: MigrationJob, target: str, address: str) -> list[str]:
    """The interfaces of the output that carry *address*, by the
    target's parser."""
    tree = get_codec(target).parse(job.rendered)
    return [
        iface.name for iface in tree.interfaces
        if any(a.ip == address for a in iface.ipv4_addresses)
    ]


def _lag_sentences(job: MigrationJob) -> list[str]:
    return [line for line in job.warnings if "outside any LAG" in line]


def test_the_table_of_names_is_every_public_codec() -> None:
    public = {c if isinstance(c, str) else c.name for c in list_public_codecs()}
    assert public == set(_NAMES)


class TestALagNamedLikeAPort:
    """``ether9`` and ``wan1`` in the list of LAGs."""

    @staticmethod
    def _is_the_lag(job: MigrationJob, target: str, number: int) -> None:
        lag = _NAMES[target][1].format(number)
        held = _holders(job, target, "10.9.1.1")
        assert [name.lower() for name in held] == [lag.lower()]
        assert job.fused_ports == {} and job.untranslated_ports == []
        if target not in _NO_LAG_IS_READ_BACK:
            tree = get_codec(target).parse(job.rendered)
            assert [(x.name.lower(), len(x.members)) for x in tree.lags] == [(lag.lower(), 2)]

    @pytest.mark.parametrize("target", _ROUTEROS_JOBS)
    def test_a_routeros_bond(self, target: str) -> None:
        job = _job("mikrotik_routeros", target, _routeros("ether9"))
        assert job.port_renames["ether9"] == _NAMES[target][1].format(9)
        self._is_the_lag(job, target, 9)

    @pytest.mark.parametrize("target", _FORTIOS_JOBS)
    def test_a_fortios_aggregate(self, target: str) -> None:
        job = _job("fortigate_cli", target, _fortios("wan1"))
        assert job.port_renames["wan1"] == _NAMES[target][1].format(1)
        self._is_the_lag(job, target, 1)

    @pytest.mark.parametrize("target", _FORTIOS_JOBS)
    @pytest.mark.parametrize(("name", "number"), [("port9", 9), ("wan1", 1)])
    def test_a_fortios_port_of_that_name_is_a_port(
        self, target: str, name: str, number: int,
    ) -> None:
        """The rule is of the list, not of the name."""
        job = _job("fortigate_cli", target, _fortios(ports=(name,)))
        port = _NAMES[target][0].format(number)
        assert job.port_renames.get(name, name) == port
        assert job.fused_ports == {} and job.untranslated_ports == []
        assert _lag_sentences(job) == []

    @pytest.mark.parametrize("target", _ROUTEROS_JOBS)
    def test_a_routeros_port_of_that_name_is_a_port(self, target: str) -> None:
        """Beside a bond of another name, which takes nothing of it."""
        job = _job("mikrotik_routeros", target, _routeros("bond2", ports=("ether9",)))
        assert job.port_renames.get("ether9", "ether9") == _NAMES[target][0].format(9)
        assert job.port_renames.get("bond2", "bond2") == _NAMES[target][1].format(2)
        assert job.fused_ports == {} and job.untranslated_ports == []


class TestTwoLagsOfOneNumber:
    """The number is read from the end of the name, so two LAGs can
    come to one.  Which is to have it is nobody's to guess: both are
    listed and the job is ``partial``."""

    @staticmethod
    def _is_said(job: MigrationJob, target: str, number: int, pair: list[str]) -> None:
        lag = _NAMES[target][1].format(number)
        assert job.status == MigrationJobStatus.partial
        assert {k.lower(): sorted(v) for k, v in job.fused_ports.items()} == {
            lag.lower(): sorted(pair),
        }

    @pytest.mark.parametrize("target", _FORTIOS_JOBS)
    def test_two_fortios_aggregates(self, target: str) -> None:
        job = _job("fortigate_cli", target, _fortios("wan1", "lan1"))
        self._is_said(job, target, 1, ["wan1", "lan1"])

    @pytest.mark.parametrize("target", _ROUTEROS_JOBS)
    def test_two_routeros_bonds(self, target: str) -> None:
        job = _job("mikrotik_routeros", target, _routeros("ether9", "bond9"))
        self._is_said(job, target, 9, ["ether9", "bond9"])

    @pytest.mark.parametrize("target", _FORTIOS_JOBS)
    @pytest.mark.parametrize("sent", ["agg2", "UPLINK"])
    def test_an_entry_that_sends_one_onto_the_other(self, target: str, sent: str) -> None:
        """An entry is the operator's, and is applied; that it puts two
        LAGs in one is said all the same."""
        there = _NAMES[target][1].format(1)
        job = _job("fortigate_cli", target, _fortios(sent, "LAG1"), {sent: there})
        self._is_said(job, target, 1, [sent, "LAG1"])


class TestALagWithNoNumber:
    """``fortilink``: a LAG by the list, and no number to give it."""

    @pytest.mark.parametrize("target", _FORTIOS_JOBS)
    def test_it_is_on_no_port_and_is_listed(self, target: str) -> None:
        job = _job("fortigate_cli", target, _fortios("fortilink"))
        assert job.status == MigrationJobStatus.partial
        assert job.untranslated_ports == ["fortilink"]
        assert "fortilink" not in job.port_renames
        assert _holders(job, target, "10.9.1.1") == ["fortilink"]

    @pytest.mark.parametrize("target", _FORTIOS_JOBS)
    def test_an_entry_settles_it(self, target: str) -> None:
        there = _NAMES[target][1].format(7)
        job = _job("fortigate_cli", target, _fortios("fortilink"), {"fortilink": there})
        assert job.untranslated_ports == [] and job.fused_ports == {}
        assert [n.lower() for n in _holders(job, target, "10.9.1.1")] == [there.lower()]

    @pytest.mark.parametrize("target", _FORTIOS_JOBS)
    def test_the_job_says_its_members_may_be_in_no_lag(self, target: str) -> None:
        job = _job("fortigate_cli", target, _fortios("fortilink"))
        assert _lag_sentences(job) == [
            f"{target}: 'fortilink' is a LAG with 2 member port(s), and no LAG "
            f"number could be read from its name; the output may leave those "
            f"ports outside any LAG until an entry in port_rename_map gives it "
            f"a name the target has"
        ]

    def test_a_number_too_long_to_be_a_lags_is_none(self) -> None:
        job = _job("fortigate_cli", "arista_eos", _fortios("LAG123456"))
        assert job.untranslated_ports == ["LAG123456"]
        assert len(_lag_sentences(job)) == 1

    @pytest.mark.parametrize(
        ("text", "port_map"),
        [
            pytest.param(
                'config system interface\n    edit "fortilink"\n'
                "        set ip 10.9.1.1 255.255.255.0\n"
                "        set type aggregate\n    next\nend\n",
                {}, id="no-members",
            ),
            pytest.param(_fortios("LAG4"), {}, id="numbered"),
            pytest.param(_fortios("wan1"), {}, id="numbered-like-a-port"),
            pytest.param(_fortios("fortilink"), {"fortilink": "Port-Channel7"}, id="an-entry"),
            pytest.param(_fortios("fortilink"), {"fortilink": "fortilink"}, id="kept"),
            pytest.param(_fortios("fortilink"), {"fortilink": None}, id="null"),
        ],
    )
    def test_and_says_it_of_no_other_lag(
        self, text: str, port_map: dict[str, str | None],
    ) -> None:
        job = _job("fortigate_cli", "arista_eos", text, port_map)
        assert job.rendered and _lag_sentences(job) == []

    def test_between_two_configs_of_one_codec_the_name_stands(self) -> None:
        job = _job("fortigate_cli", "fortigate_cli", _fortios("fortilink", "wan1"))
        assert job.port_renames == {} and job.untranslated_ports == []
        assert _lag_sentences(job) == [] and job.fused_ports == {}
        assert _holders(job, "fortigate_cli", "10.9.1.1") == ["fortilink"]


def _tree(lag: str) -> CanonicalIntent:
    """A LAG and one of each thing the tree has that names a port."""
    member = CanonicalInterface(name="ether3", lag_member_of=lag)
    on_it = CanonicalInterface(
        name=lag,
        interface_type="ieee8023adLag",
        vrf="RED",
        ipv4_addresses=[CanonicalIPv4Address(ip="10.9.1.1", prefix_length=24)],
    )
    unit = CanonicalInterface(name=f"{lag}.55", dot1q_vlan=55)
    rides = CanonicalInterface(
        name="vlan60", interface_type="ianaift:l3ipvlan", vlan_parent=lag,
    )
    tunnel = CanonicalInterface(name="gre1", tunnel_source_interface=lag)
    tracks = CanonicalInterface(
        name="ether8",
        vrrp_groups=[CanonicalVRRPGroup(group_id=1, track_interfaces=[lag])],
    )
    return CanonicalIntent(
        interfaces=[on_it, member, unit, rides, tunnel, tracks],
        lags=[CanonicalLAG(name=lag, members=["ether3"])],
        vlans=[
            CanonicalVlan(id=10, tagged_ports=[lag]),
            CanonicalVlan(id=20, untagged_ports=[lag]),
        ],
        static_routes=[CanonicalStaticRoute(destination="10.20.0.0/16", interface=lag)],
        dhcp_servers=[CanonicalDHCPPool(name="p", interface=lag, network="10.9.1.0/24")],
        vxlan_vnis=[CanonicalVxlan(vni=100, vlan_id=10, source_interface=lag)],
    )


#: What names the LAG in the tree, by what it is.
_REFERENCES = {
    "its own record, with its address and its VRF": lambda t: [
        i.name for i in t.interfaces
        if i.vrf == "RED" and [a.ip for a in i.ipv4_addresses] == ["10.9.1.1"]
    ],
    "the LAG record": lambda t: [lag.name for lag in t.lags],
    "a member": lambda t: [i.lag_member_of for i in t.interfaces if i.lag_member_of],

    "the parent of a VLAN interface": lambda t: [
        i.vlan_parent for i in t.interfaces if i.vlan_parent
    ],
    "the source of a tunnel": lambda t: [
        i.tunnel_source_interface for i in t.interfaces if i.tunnel_source_interface
    ],
    "a VRRP track entry": lambda t: [
        name for i in t.interfaces for g in i.vrrp_groups for name in g.track_interfaces
    ],
    "a tagged VLAN": lambda t: [p for v in t.vlans for p in v.tagged_ports],
    "an untagged VLAN": lambda t: [p for v in t.vlans for p in v.untagged_ports],
    "a route": lambda t: [r.interface for r in t.static_routes],
    "a DHCP pool": lambda t: [p.interface for p in t.dhcp_servers],
    "a VXLAN source": lambda t: [v.source_interface for v in t.vxlan_vnis],
}


class TestAUnitOfTheLag:
    """``fortilink.55`` goes where ``fortilink`` goes: by the number in
    the LAG's name, or by an entry for the LAG alone.  Asked as a port,
    a LAG with no number is of no kind, and its unit stayed behind
    under a name the target does not have."""

    @pytest.mark.parametrize(
        ("lag", "port_map", "out"),
        [
            ("agg1", {}, ["Port-Channel1.55"]),
            ("wan1", {}, ["Port-Channel1.55"]),
            ("agg1", {"agg1": "Port-Channel7"}, ["Port-Channel7.55"]),
            ("fortilink", {"fortilink": "Port-Channel7"}, ["Port-Channel7.55"]),
            ("UPLINK", {"UPLINK": "Port-Channel7"}, ["Port-Channel7.55"]),
            ("UPLINK", {"UPLINK": "UPLINK"}, ["UPLINK.55"]),
            ("fortilink", {"fortilink": None}, []),
            ("UPLINK", {"UPLINK": None}, []),
            ("agg1", {"agg1": None}, []),
        ],
    )
    def test_it_goes_where_the_lag_goes(
        self, lag: str, port_map: dict[str, str | None], out: list[str],
    ) -> None:
        tree = _tree(lag)
        result = translate_port_names(
            tree, get_codec("fortigate_cli"), get_codec("arista_eos"), port_map,
        )
        assert [i.name for i in tree.interfaces if i.dot1q_vlan == 55] == out
        assert f"{lag}.55" not in result.untranslated
        # Gone with a LAG that is to go, and said to be.
        assert (f"{lag}.55" in result.dropped) == (out == [])

    @pytest.mark.parametrize("lag", ["fortilink", "UPLINK"])
    def test_left_with_the_lag_it_is_listed_with_it(self, lag: str) -> None:
        tree = _tree(lag)
        result = translate_port_names(
            tree, get_codec("fortigate_cli"), get_codec("arista_eos"),
        )
        assert {lag, f"{lag}.55"} <= set(result.untranslated)
        assert f"{lag}.55" in [i.name for i in tree.interfaces]


class TestWhatNamesTheLagFollowsIt:
    """One name for the LAG, wherever the tree has it.  (The tree has
    no firewall rules: those are listed as not translated.)"""

    @pytest.mark.parametrize("kind", _REFERENCES)
    @pytest.mark.parametrize(
        ("lag", "out"), [("ether9", "Port-Channel9"), ("UPLINK", "UPLINK")],
        ids=["numbered", "left"],
    )
    def test_by_kind(self, kind: str, lag: str, out: str) -> None:
        tree = _tree(lag)
        assert _REFERENCES[kind](tree) == [lag]
        translate_port_names(
            tree, get_codec("mikrotik_routeros"), get_codec("arista_eos"),
        )
        assert _REFERENCES[kind](tree) == [out]
