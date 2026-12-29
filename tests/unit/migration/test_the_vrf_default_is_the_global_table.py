"""The VRF ``default`` is the global table on the platforms that call it so.

EOS, AOS-CX, IOS XR, NX-OS, OS10 and VyOS have that name for the table a
port and a route are in when no VRF is named.  Up to 0.9.0 the parsers
read it as any other VRF, and each target made one of it, in jobs that
said ``completed``.

The oracle is the config without the name: whoever writes ``vrf member
default`` on a port, or the port with no such line, has said the same,
so the two outputs are one, line for line, on every target.  Both
configs of each pair are typed here.  What each table row rests on is in
``netcanon/migration/_global_table.py``.
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from netcanon.migration import _global_table
from netcanon.migration._global_table import (
    GLOBAL_TABLE,
    without_the_name_of_the_global_table,
)
from netcanon.migration._tier3_detection import holds_the_job
from netcanon.migration.canonical import intent as schema
from netcanon.migration.canonical.intent import (
    CanonicalEvpnType5Route,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalRoutingInstance,
    CanonicalStaticRoute,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_text

#: The public codecs that are not in the table, and why.
NO_NAME_FOR_IT = {
    "aruba_aoss": "has no VRFs",
    "cisco_iosxe": "IOS-XE has no name for its global table",
    "cisco_iosxe_cli": "IOS-XE has no name for its global table",
    "fortigate_cli": "numbers its VRFs; the global table is 0",
    "juniper_junos": "refuses a routing instance named `default`, and none means the global table",
    "mikrotik_routeros": "calls it `main`, which the parser knows where it reads a VRF",
    "opnsense": "has no VRFs",
}

#: ``source, what: (the config, the same config without the name)``.
SAME = {
    ("arista_eos", "port"): (
        "hostname a\n!\ninterface Ethernet1\n   no switchport\n   vrf default\n"
        "   ip address 192.0.2.1/24\n!\nend\n",
        "hostname a\n!\ninterface Ethernet1\n   no switchport\n"
        "   ip address 192.0.2.1/24\n!\nend\n",
    ),
    ("arista_eos", "route"): (
        "hostname a\n!\nip route vrf default 198.51.100.0/24 192.0.2.9\n!\nend\n",
        "hostname a\n!\nip route 198.51.100.0/24 192.0.2.9\n!\nend\n",
    ),
    ("arista_eos", "ipv6 route"): (
        "hostname a\n!\nipv6 route vrf default 2001:db8:1::/64 2001:db8::9\n!\nend\n",
        "hostname a\n!\nipv6 route 2001:db8:1::/64 2001:db8::9\n!\nend\n",
    ),
    ("arista_eos", "servers"): (
        "hostname a\n!\nip name-server vrf default 192.0.2.8\nntp server vrf default 192.0.2.8\n"
        "logging vrf default host 192.0.2.8\nradius-server host 192.0.2.8 vrf default key 0 abc\n"
        "!\nend\n",
        "hostname a\n!\nip name-server 192.0.2.8\nntp server 192.0.2.8\n"
        "logging host 192.0.2.8\nradius-server host 192.0.2.8 key 0 abc\n!\nend\n",
    ),
    ("aruba_aoscx", "port"): (
        "hostname a\ninterface 1/1/1\n    no shutdown\n    vrf attach default\n"
        "    ip address 192.0.2.1/24\n",
        "hostname a\ninterface 1/1/1\n    no shutdown\n    ip address 192.0.2.1/24\n",
    ),
    ("aruba_aoscx", "route"): (
        "hostname a\ninterface 1/1/1\n    no shutdown\n"
        "ip route 198.51.100.0/24 192.0.2.9 vrf default\n",
        "hostname a\ninterface 1/1/1\n    no shutdown\nip route 198.51.100.0/24 192.0.2.9\n",
    ),
    ("aruba_aoscx", "empty stanza"): (
        "hostname a\nvrf default\ninterface 1/1/1\n    no shutdown\n",
        "hostname a\ninterface 1/1/1\n    no shutdown\n",
    ),
    ("cisco_iosxr", "port"): (
        "hostname a\ninterface GigabitEthernet0/0/0/1\n vrf default\n"
        " ipv4 address 192.0.2.1 255.255.255.0\n!\nend\n",
        "hostname a\ninterface GigabitEthernet0/0/0/1\n"
        " ipv4 address 192.0.2.1 255.255.255.0\n!\nend\n",
    ),
    ("cisco_iosxr", "route"): (
        "hostname a\nrouter static\n vrf default\n  address-family ipv4 unicast\n"
        "   198.51.100.0/24 192.0.2.9\n  !\n !\n!\nend\n",
        "hostname a\nrouter static\n address-family ipv4 unicast\n"
        "  198.51.100.0/24 192.0.2.9\n !\n!\nend\n",
    ),
    ("cisco_nxos", "port"): (
        "hostname a\ninterface Ethernet1/1\n  no switchport\n  vrf member default\n"
        "  ip address 192.0.2.1/24\n  no shutdown\n",
        "hostname a\ninterface Ethernet1/1\n  no switchport\n"
        "  ip address 192.0.2.1/24\n  no shutdown\n",
    ),
    ("cisco_nxos", "route"): (
        "hostname a\nvrf context default\n  ip route 198.51.100.0/24 192.0.2.9\n"
        "interface Ethernet1/1\n  no shutdown\n",
        "hostname a\nip route 198.51.100.0/24 192.0.2.9\ninterface Ethernet1/1\n  no shutdown\n",
    ),
    ("dell_os10", "port"): (
        "ip vrf default\n!\nhostname a\n!\ninterface ethernet1/1/1\n no shutdown\n"
        " no switchport\n ip vrf forwarding default\n ip address 192.0.2.1/24\n!\n",
        "hostname a\n!\ninterface ethernet1/1/1\n no shutdown\n"
        " no switchport\n ip address 192.0.2.1/24\n!\n",
    ),
    ("dell_os10", "route"): (
        "ip vrf default\n!\nhostname a\n!\ninterface ethernet1/1/1\n no shutdown\n!\n"
        "ip route vrf default 198.51.100.0/24 192.0.2.9\n!\n",
        "hostname a\n!\ninterface ethernet1/1/1\n no shutdown\n!\n"
        "ip route 198.51.100.0/24 192.0.2.9\n!\n",
    ),
    ("vyos", "port"): (
        "interfaces {\n    ethernet eth1 {\n        address 192.0.2.1/24\n        vrf default\n"
        "    }\n}\nsystem {\n    host-name a\n}\n",
        "interfaces {\n    ethernet eth1 {\n        address 192.0.2.1/24\n"
        "    }\n}\nsystem {\n    host-name a\n}\n",
    ),
}

#: What a config states of the VRF itself: ``(source, what): (the
#: config, the words of its row)``.
STATED = {
    ("arista_eos", "bgp"): (
        "hostname a\n!\nrouter bgp 65001\n   vrf default\n      rd 65001:1\n"
        "      route-target import evpn 65001:1\n!\nend\n",
        "route distinguisher, route targets",
    ),
    ("arista_eos", "vxlan"): (
        "hostname a\n!\ninterface Vxlan1\n   vxlan source-interface Loopback0\n"
        "   vxlan vrf default vni 5000\n!\nend\n",
        "VNI",
    ),
    ("aruba_aoscx", "vrf"): (
        "hostname a\nvrf default\n    rd 65001:1\ninterface 1/1/1\n    no shutdown\n",
        "route distinguisher",
    ),
    ("aruba_aoscx", "vni"): (
        "hostname a\ninterface vxlan 1\n    source ip 192.0.2.1\n    no shutdown\n"
        "    vni 5000\n        routing\n        vrf default\n",
        "VNI",
    ),
    ("cisco_nxos", "vrf"): (
        "hostname a\nvrf context default\n  description x\n  rd 65001:1\n"
        "  address-family ipv4 unicast\n    route-target both 65001:1\n"
        "interface Ethernet1/1\n  no shutdown\n",
        "route distinguisher, route targets, description",
    ),
}


def _job(source, text, target):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _rows(tree):
    return [row for row in tree.dropped_tier3_sections if row.startswith("vrf default: ")]


def _places(value, at="tree"):
    """Every place of *value* that is the word ``default``."""
    if isinstance(value, BaseModel):
        value = value.model_dump()
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _places(v, f"{at}.{k}")]
    if isinstance(value, (list, tuple)):
        return [p for v in value for p in _places(v, f"{at}[]")]
    return [at] if value == "default" else []


class TestTheTable:

    def test_each_codec_is_in_it_or_named(self):
        assert set(list_public_codecs()) == set(GLOBAL_TABLE) | set(NO_NAME_FOR_IT)
        assert not set(GLOBAL_TABLE) & set(NO_NAME_FOR_IT)

    def test_each_platform_of_it_has_a_config_here(self):
        assert {source for source, _what in SAME} == set(GLOBAL_TABLE)

    def test_the_fields_that_name_a_vrf(self):
        """A field added later that names a VRF fails here until the
        step takes it."""
        named = {
            f"{cls.__name__}.{field}"
            for cls in vars(schema).values()
            if isinstance(cls, type) and issubclass(cls, BaseModel)
            for field in cls.model_fields
            if "vrf" in field or "routing_instance" in field
        }
        assert named == {
            "CanonicalInterface.vrf", "CanonicalStaticRoute.vrf", "CanonicalEvpnType5Route.vrf",
            "CanonicalIntent.routing_instances",
        }


class TestTheTree:

    @pytest.mark.parametrize("key", [*SAME, *STATED], ids="-".join)
    def test_no_place_of_it_says_default(self, key):
        """Walks the whole tree, by no list of fields."""
        text = {**SAME, **STATED}[key][0]
        assert "default" in text
        assert _places(get_codec(key[0]).parse(text)) == []

    @pytest.mark.parametrize("codec", [c for c, table in GLOBAL_TABLE.items() if table.stanza])
    def test_every_field_that_names_a_vrf(self, codec):
        tree = CanonicalIntent(
            interfaces=[CanonicalInterface(name="a", vrf="default"),
                        CanonicalInterface(name="b", vrf="RED")],
            static_routes=[CanonicalStaticRoute(
                destination="198.51.100.0/24", gateway="192.0.2.9", vrf="default")],
            evpn_type5_routes=[CanonicalEvpnType5Route(vrf="default", prefix="198.51.100.0/24")],
            routing_instances=[CanonicalRoutingInstance(name="default"),
                               CanonicalRoutingInstance(name="RED")],
        )
        without_the_name_of_the_global_table(tree, codec)
        assert _places(tree) == []
        assert [i.vrf for i in tree.interfaces] == ["", "RED"]
        assert [r.name for r in tree.routing_instances] == ["RED"]
        assert len(tree.static_routes) == len(tree.evpn_type5_routes) == 1
        assert tree.dropped_tier3_sections == []

    def test_the_walk_sees_the_name(self, monkeypatch):
        """With the step taken out, the walk finds each port and route."""
        monkeypatch.setattr(_global_table, "GLOBAL_TABLE", {})
        silent = {
            key for key, (text, _without) in SAME.items()
            if not _places(get_codec(key[0]).parse(text))
        }
        assert silent == {
            # The readers of these take the name for the global table.
            ("arista_eos", "servers"), ("aruba_aoscx", "route"),
        }

    def test_a_route_of_each_spelling_is_in_one_table(self):
        """The distance a route does not state is filled in beside one of
        its destination that states it, whichever way each names the
        table."""
        tree = get_codec("cisco_nxos").parse(
            "hostname a\nip route 198.51.100.0/24 192.0.2.9\n"
            "vrf context default\n  ip route 198.51.100.0/24 192.0.2.10 200\n"
            "interface Ethernet1/1\n  no shutdown\n",
        )
        assert sorted((r.gateway, r.metric, r.vrf) for r in tree.static_routes) == [
            ("192.0.2.10", 200, ""), ("192.0.2.9", 1, ""),
        ]

    def test_another_letter_case_is_another_vrf(self):
        tree = get_codec("cisco_nxos").parse(
            "hostname a\nvrf context Default\n  ip route 198.51.100.0/24 192.0.2.9\n"
            "interface Ethernet1/1\n  no switchport\n  vrf member Default\n",
        )
        assert [i.vrf for i in tree.interfaces] == ["Default"]
        assert [r.vrf for r in tree.static_routes] == ["Default"]
        assert [r.name for r in tree.routing_instances] == ["Default"]

    def test_the_instance_of_vlan_1_stays(self):
        """The EVPN instance of a VLAN is called after it, and VLAN 1 is
        called ``default``: no VRF."""
        tree = get_codec("arista_eos").parse(
            "hostname a\n!\nvlan 1\n   name default\n!\nrouter bgp 65001\n   vlan 1\n"
            "      rd 65001:1\n      route-target both 65001:1\n!\nend\n",
        )
        assert [(r.name, r.instance_type) for r in tree.routing_instances] == [
            ("default", "mac-vrf"),
        ]
        assert _rows(tree) == []

    def test_a_vyos_vrf_of_that_name_is_left(self):
        """VyOS makes none, so what a text of one means is not known."""
        tree = CanonicalIntent(
            interfaces=[CanonicalInterface(name="eth1", vrf="default")],
            routing_instances=[CanonicalRoutingInstance(name="default")],
        )
        without_the_name_of_the_global_table(tree, "vyos")
        assert tree.interfaces[0].vrf == ""
        assert [r.name for r in tree.routing_instances] == ["default"]

    @pytest.mark.parametrize("source", ["cisco_iosxe_cli", "juniper_junos"])
    def test_a_platform_with_no_such_name_keeps_the_vrf(self, source):
        text = {
            "cisco_iosxe_cli": "hostname a\n!\nvrf definition default\n!\n"
            "interface GigabitEthernet1/0/1\n no switchport\n vrf forwarding default\n"
            " ip address 192.0.2.1 255.255.255.0\n!\nend\n",
            "juniper_junos": "set system host-name a\n"
            "set routing-instances default instance-type virtual-router\n"
            "set routing-instances default interface ge-0/0/1.0\n"
            "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n",
        }[source]
        tree = get_codec(source).parse(text)
        assert [i.vrf for i in tree.interfaces] == ["default"]
        assert [r.name for r in tree.routing_instances] == ["default"]


class TestTheOutput:

    @pytest.mark.parametrize("target", list_public_codecs())
    @pytest.mark.parametrize("key", SAME, ids="-".join)
    def test_it_is_the_output_of_the_config_without_the_name(self, key, target):
        named, plain = (_job(key[0], text, target) for text in SAME[key])
        assert plain.rendered
        assert named.rendered == plain.rendered
        assert named.status == plain.status
        assert named.warnings == plain.warnings
        assert named.dropped_tier3_sections == plain.dropped_tier3_sections

    @pytest.mark.parametrize("target", list_public_codecs())
    @pytest.mark.parametrize("key", STATED, ids="-".join)
    def test_what_is_stated_of_the_vrf_holds_the_job(self, key, target):
        text, words = STATED[key]
        job = _job(key[0], text, target)
        rows = [row for row in job.dropped_tier3_sections if row.startswith("vrf default: ")]
        assert len(rows) == 1
        assert rows[0].startswith(f"vrf default: the {words} of the default VRF (")
        assert GLOBAL_TABLE[key[0]].stanza in rows[0]
        assert holds_the_job(rows[0])
        assert job.status.value == "partial"

    def test_the_row_quotes_no_value(self):
        for (source, _what), (text, _words) in STATED.items():
            (row,) = _rows(get_codec(source).parse(text))
            assert "65001" not in row and "5000" not in row

    @pytest.mark.parametrize("way", ["import", "export"])
    def test_targets_of_one_way_are_said(self, way):
        text = STATED["arista_eos", "bgp"][0].replace("      rd 65001:1\n", "")
        (row,) = _rows(get_codec("arista_eos").parse(text.replace("import", way)))
        assert row.startswith("vrf default: the route targets of the default VRF (")

    def test_a_description_alone_holds_no_job(self):
        text = "hostname a\nvrf context default\n  description x\ninterface Ethernet1/1\n  no shutdown\n"
        (row,) = _rows(get_codec("cisco_nxos").parse(text))
        assert row.startswith("vrf default: the description of the default VRF (")
        assert not holds_the_job(row)
        assert _job("cisco_nxos", text, "arista_eos").status.value == "completed"


def test_a_sanitised_config_has_the_port_where_it_was():
    """A name in place of ``default`` would be a VRF of its own."""
    for source, what in SAME:
        if what in ("port", "route"):
            assert "vrf-1" not in sanitize_text(SAME[source, what][0], source).sanitized_text
