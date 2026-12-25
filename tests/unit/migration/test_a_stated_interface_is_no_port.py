"""An interface the config states as a loopback, a tunnel, a bridge or
a VLAN interface is no port, whatever its name looks like.

The port translator asks the source codec's classifier what a name is,
and the classifier has only the name.  FortiOS and RouterOS let an
operator name such an interface freely, so its name can be shaped like
a port's: a FortiOS loopback ``port9``, a RouterOS bridge ``ether9``, a
VLAN interface ``DMZ`` on the hardware switch ``lan``.  Its address was
then on a PHYSICAL port of the target, onto most targets in a job that
said ``completed``, and with ``DMZ`` on the port that ``port1`` was
given.

The parser read what the config states, so the translator goes by it.
What is held here, onto every public codec but the source's own:

* the address is on the source's name (AOS-S has it in the VLAN, for a
  VLAN interface), no port of the target is in the output for it, the
  name is listed and the job is ``partial``;
* an entry decides such a name, to a port as well as to a loopback;
* a hardware port of the same name goes where it always went;
* a VLAN interface that rides on a port or a LAG goes with its parent,
  before its own name is asked about;
* where the kept name is a port's name on the target, a warning says so;
* where another interface of the config has that name in the output, that
  one keeps it, whatever the order of the config, and a comment line of
  the output says what the other held.

The name each target has for port 9 is typed here, not asked of the
codec: the output is read as text and with the target's own parser.

See also: ``test_a_listed_lag_is_a_lag.py`` (the same rule for a LAG),
``test_port_names.py`` (the translator) and
``test_run_plan_with_models.py`` (with both devices declared).
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._comments import SYNTAX_OF
from netcanon.migration._said import with_what_was_left_out
from netcanon.migration.canonical import port_names
from netcanon.migration.canonical.intent import CanonicalInterface
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: Each target's name for port 9 (``port9``, ``ether9``), typed from
#: the platform's grammar.
_PORT_9: dict[str, str] = {
    "arista_eos": "Ethernet9",
    "aruba_aoscx": "1/1/9",
    "aruba_aoss": "9",
    "cisco_iosxe": "GigabitEthernet0/9",
    "cisco_iosxe_cli": "GigabitEthernet0/9",
    "cisco_iosxr": "GigabitEthernet0/0/0/9",
    "cisco_nxos": "Ethernet0/9",
    "dell_os10": "ethernet1/1/9",
    "fortigate_cli": "port9",
    "juniper_junos": "ge-0/0/9",
    "mikrotik_routeros": "ether9",
    "opnsense": "igb9",
    "vyos": "eth9",
}

_FORTIOS = "fortigate_cli"
_ROUTEROS = "mikrotik_routeros"

#: The address of the interface under test, and of the port beside it.
_ITS, _THE_PORTS = "10.255.1.1", "10.1.1.1"


def _fortios(name: str, body: str) -> str:
    return (
        'config system interface\n    edit "port1"\n'
        f"        set ip {_THE_PORTS} 255.255.255.0\n        set type physical\n    next\n"
        f'    edit "{name}"\n        set ip {_ITS} 255.255.255.0\n'
        + "".join(f"        {line}\n" for line in body.split("; "))
        + "    next\nend\n"
    )


def _routeros(name: str, body: str) -> str:
    return (
        "# RouterOS 7.10\n/interface ethernet\n"
        "set [ find default-name=ether1 ] name=ether1\n"
        + "".join(f"{line}\n" for line in body.format(name=name).split("; "))
        + f"/ip address\nadd address={_THE_PORTS}/24 interface=ether1\n"
        f"add address={_ITS}/24 interface={name}\n"
    )


#: ``kind: (source codec, a config with the interface under *name*)``.
_KINDS = {
    "fortios loopback": (_FORTIOS, lambda n: _fortios(n, "set type loopback")),
    "fortios tunnel": (_FORTIOS, lambda n: _fortios(n, "set type tunnel")),
    "fortios vlan on a switch": (
        _FORTIOS, lambda n: _fortios(n, 'set interface "lan"; set vlanid 55'),
    ),
    "routeros bridge": (
        _ROUTEROS, lambda n: _routeros(n, "/interface bridge; add name={name}"),
    ),
    "routeros tunnel": (
        _ROUTEROS,
        lambda n: _routeros(n, "/interface gre; add name={name} remote-address=192.0.2.9"),
    ),
    "routeros vlan on a bridge": (
        _ROUTEROS,
        lambda n: _routeros(
            n, "/interface bridge; add name=bridge1 vlan-filtering=yes; "
            "/interface vlan; add interface=bridge1 name={name} vlan-id=55",
        ),
    ),
}

#: Names each source's classifier takes for a port.
_PORT_SHAPED = {
    _FORTIOS: ("port9", "wan2", "mgmt", "DMZ"),
    _ROUTEROS: ("ether9", "sfp9"),
}

_CASES = [
    pytest.param(kind, name, target, id=f"{kind}-{name}-{target}")
    for kind, (source, _text) in _KINDS.items()
    for name in _PORT_SHAPED[source]
    for target in _PORT_9 if target != source
]


def _job(
    source: str, target: str, text: str, port_map: dict[str, str | None] | None = None,
) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=dict(port_map or {}),
    )


def _holders(job: MigrationJob, target: str, address: str) -> list[str]:
    """What carries *address* in the output, by the target's parser."""
    tree = get_codec(target).parse(job.rendered)
    return [
        iface.name for iface in tree.interfaces
        if any(a.ip == address for a in iface.ipv4_addresses)
    ] + [
        f"vlan {vlan.id}" for vlan in tree.vlans
        if any(a.ip == address for a in vlan.ipv4_addresses)
    ]


def _names_the_port(job: MigrationJob, port: str) -> bool:
    """A line of the output has *port* as a word of its own."""
    return re.search(rf"(?<![\w/.-]){re.escape(port)}(?![\w/.-])", job.rendered) is not None


def test_the_table_of_names_is_every_public_codec() -> None:
    public = {c if isinstance(c, str) else c.name for c in list_public_codecs()}
    assert public == set(_PORT_9)


@pytest.mark.parametrize("source", [_FORTIOS, _ROUTEROS])
def test_the_names_here_are_read_as_ports(source: str) -> None:
    """Were one of them no longer read as a port, the cases with it
    would hold nothing."""
    codec = get_codec(source)
    for name in _PORT_SHAPED[source]:
        assert codec.classify_port_name(name).kind in ("physical", "mgmt"), name


@pytest.mark.parametrize(("kind", "name", "target"), _CASES)
def test_it_keeps_its_name_and_no_port_is_touched(kind: str, name: str, target: str) -> None:
    source, text = _KINDS[kind]
    job = _job(source, target, text(name))
    assert name in job.untranslated_ports, job.untranslated_ports
    assert name not in job.port_renames and name not in job.port_drops
    assert job.fused_ports == {}
    assert job.status == MigrationJobStatus.partial
    # AOS-S has a VLAN's address in the VLAN and no interface for it.
    kept = "vlan 55" if target == "aruba_aoss" and "vlan" in kind else name
    holders = _holders(job, target, _ITS)
    if target == "aruba_aoss" and "vlan" in kind:
        assert set(holders) <= {kept, "Vlan55"} and holders
    else:
        assert holders == [kept]
    # Port 1 has its own address and nothing else.
    where = job.port_renames.get("port1" if source == _FORTIOS else "ether1")
    assert _holders(job, target, _THE_PORTS)[:1] == [where]
    if name[-1] == "9" and target not in (_FORTIOS, _ROUTEROS):
        assert not _names_the_port(job, _PORT_9[target])


@pytest.mark.parametrize("target", [t for t in _PORT_9 if t != _FORTIOS])
def test_a_vlan_on_a_switch_leaves_port_1_alone(target: str) -> None:
    """Both at once: ``DMZ`` reads as the port ``dmz``, the first of a
    FortiGate with no number, and came out on the port ``port1`` was
    given -- two addresses on one interface."""
    job = _job(_FORTIOS, target, _KINDS["fortios vlan on a switch"][1]("DMZ"))
    port = job.port_renames["port1"]
    tree = get_codec(target).parse(job.rendered)
    [record] = [iface for iface in tree.interfaces if iface.name == port]
    assert [(a.ip, a.prefix_length) for a in record.ipv4_addresses] == [(_THE_PORTS, 24)]
    assert job.fused_ports == {} and "DMZ" in job.untranslated_ports


@pytest.mark.parametrize("kind", list(_KINDS))
@pytest.mark.parametrize("where", ["Ethernet9", "Loopback9"])
def test_an_entry_decides_it(kind: str, where: str) -> None:
    source, text = _KINDS[kind]
    name = _PORT_SHAPED[source][0]
    entries: dict[str, str | None] = {name: where}
    # What a VLAN interface rides on has no name on EOS either.
    if "vlan" in kind:
        entries["lan" if source == _FORTIOS else "bridge1"] = None
    job = _job(source, "arista_eos", text(name), entries)
    assert _holders(job, "arista_eos", _ITS) == [where]
    assert job.untranslated_ports == job.unresolved_ports == []
    if kind == "fortios tunnel":
        # Held for the tunnel's mode, which the config does not state.
        assert "Port names are not settled" not in job.error
        return
    assert job.status == MigrationJobStatus.completed, (job.error, job.warnings)


@pytest.mark.parametrize("target", [t for t in _PORT_9 if t != _FORTIOS])
def test_a_port_of_that_name_goes_where_it_went(target: str) -> None:
    job = _job(_FORTIOS, target, _fortios("port9", "set type physical"))
    assert job.port_renames["port9"] == _PORT_9[target]
    assert _holders(job, target, _ITS) == [_PORT_9[target]]
    assert job.untranslated_ports == []


@pytest.mark.parametrize(
    ("name", "where"), [("wan2", "Ethernet2"), ("DMZ", "Ethernet1"), ("mgmt", "Management1")],
)
def test_a_port_of_a_word_goes_where_it_went(name: str, where: str) -> None:
    """The names of a FortiGate's own ports, onto EOS.  ``DMZ`` and
    ``port1`` come to one name there, as before, and that is listed."""
    job = _job(_FORTIOS, "arista_eos", _fortios(name, "set type physical"))
    assert job.port_renames[name] == where
    assert job.untranslated_ports == []


_ON_A_LAG = (
    '    edit "LAG1"\n        set type aggregate\n        set member "port3" "port4"\n    next\nend\n'
)

#: Each target's name for LAG 1, typed from the platform's grammar.
_LAG_1 = {
    "arista_eos": "Port-Channel1", "aruba_aoscx": "lag 1", "aruba_aoss": "Trk1",
    "cisco_iosxe": "Port-channel1", "cisco_iosxe_cli": "Port-channel1",
    "cisco_iosxr": "Bundle-Ether1", "cisco_nxos": "port-channel1",
    "dell_os10": "port-channel1", "fortigate_cli": "LAG1", "juniper_junos": "ae1",
    "mikrotik_routeros": "bond1", "opnsense": "lagg1", "vyos": "bond1",
}


@pytest.mark.parametrize("name", ["port9", "DMZ"])
@pytest.mark.parametrize("target", [t for t in _PORT_9 if t != _FORTIOS])
def test_a_vlan_on_a_port_or_a_lag_goes_with_it(target: str, name: str) -> None:
    """Its parent is asked about first: such an interface is a
    sub-interface, and its own name decides nothing."""
    on_a_port = _job(_FORTIOS, target, _fortios(name, 'set interface "port1"; set vlanid 55'))
    assert on_a_port.port_renames[name] == f"{on_a_port.port_renames['port1']}.55"
    text = _fortios(name, 'set interface "LAG1"; set vlanid 55')
    on_a_lag = _job(_FORTIOS, target, text.removesuffix("end\n") + _ON_A_LAG)
    assert on_a_lag.port_renames[name] == f"{_LAG_1[target]}.55"
    assert name not in on_a_port.untranslated_ports + on_a_lag.untranslated_ports


@pytest.mark.parametrize("name", ["ether9", "sfp9"])
@pytest.mark.parametrize("target", [t for t in _PORT_9 if t != _ROUTEROS])
def test_a_routeros_vlan_on_a_port_or_a_bond_goes_with_it(target: str, name: str) -> None:
    on_a_port = _job(_ROUTEROS, target, _routeros(
        name, "/interface vlan; add interface=ether1 name={name} vlan-id=55",
    ))
    assert on_a_port.port_renames[name] == f"{on_a_port.port_renames['ether1']}.55"
    on_a_bond = _job(_ROUTEROS, target, _routeros(
        name, "/interface bonding; add name=bond1 slaves=ether3,ether4; "
        "/interface vlan; add interface=bond1 name={name} vlan-id=55",
    ))
    assert on_a_bond.port_renames[name] == f"{_LAG_1[target]}.55"
    assert name not in on_a_port.untranslated_ports + on_a_bond.untranslated_ports


#: Where the kept name is a port's own name on the target, typed: AOS-CX
#: has its management port as ``mgmt``, and FortiOS and RouterOS name
#: their ports as these configs name theirs.
_A_PORT_THERE = [
    (_FORTIOS, "mgmt", "aruba_aoscx"),
    (_FORTIOS, "ether9", _ROUTEROS),
    (_FORTIOS, "eth9", "vyos"),
    (_ROUTEROS, "port9", _FORTIOS),
    (_ROUTEROS, "DMZ", _FORTIOS),
]


@pytest.mark.parametrize(("source", "name", "target"), _A_PORT_THERE)
def test_a_kept_name_that_is_a_port_there_is_said(source: str, name: str, target: str) -> None:
    kind = "fortios loopback" if source == _FORTIOS else "routeros bridge"
    text = _KINDS[kind][1](name)
    said = (
        f"{target}: {name!r} is no port in the source config, and is the name "
        f"of a port on the target; the output configures that port until an "
        f"entry in port_rename_map gives it another name"
    )
    job = _job(source, target, text)
    assert job.warnings.count(said) == 1 and name in job.untranslated_ports
    assert job.status == MigrationJobStatus.partial
    assert not any(
        "the name of a port on the target" in line
        for line in _job(source, target, text, {name: "Loop9"}).warnings
    )


def test_it_is_not_said_of_a_name_the_target_has_no_port_of() -> None:
    job = _job(_FORTIOS, "arista_eos", _KINDS["fortios loopback"][1]("port9"))
    assert not any("the name of a port on the target" in line for line in job.warnings)


@pytest.mark.parametrize("kind", list(_KINDS))
def test_between_two_configs_of_one_codec_nothing_changes(kind: str) -> None:
    source, text = _KINDS[kind]
    name = _PORT_SHAPED[source][0]
    job = _job(source, source, text(name))
    assert job.port_renames == {} and job.untranslated_ports == []
    assert _holders(job, source, _ITS) == [name]


# --- Another interface of the config has the kept name in the output -------

_MORE, _V6 = "10.255.2.1", "2001:db8:55::1"

#: ``kind: (source codec, what the comment calls it, its own lines)``.
_BESIDE = {
    "fortios loopback": (_FORTIOS, "loopback", "set type loopback"),
    "fortios tunnel": (_FORTIOS, "tunnel", "set type tunnel"),
    "fortios vlan": (_FORTIOS, "VLAN interface", 'set interface "lan"; set vlanid 55'),
    "routeros bridge": (_ROUTEROS, "bridge", "/interface bridge; add name={name}"),
    "routeros tunnel": (
        _ROUTEROS, "tunnel", "/interface gre; add name={name} remote-address=192.0.2.9",
    ),
    "routeros vlan": (
        _ROUTEROS, "VLAN interface", "/interface bridge; add name=bridge1; "
        "/interface vlan; add interface=bridge1 name={name} vlan-id=55",
    ),
}


def _beside_a_port(kind: str, port: str, name: str, port_first: bool) -> str:
    """A config with the hardware port *port* and, after it or before
    it, the interface *name* of *kind* with three addresses."""
    source, _called, body = _BESIDE[kind]
    if source == _FORTIOS:
        both = [
            f'    edit "{port}"\n        set ip {_THE_PORTS} 255.255.255.0\n'
            "        set type physical\n    next\n",
            f'    edit "{name}"\n        set ip {_ITS} 255.255.255.0\n'
            + "".join(f"        {line}\n" for line in body.split("; "))
            + "        set secondary-IP enable\n        config secondaryip\n"
            f"            edit 1\n                set ip {_MORE} 255.255.255.0\n"
            "            next\n        end\n"
            f"        config ipv6\n            set ip6-address {_V6}/64\n        end\n"
            "    next\n",
        ]
        return "config system interface\n" + "".join(both if port_first else both[::-1]) + "end\n"
    menus = [
        f"/interface ethernet\nset [ find default-name={port} ] name={port}\n",
        "".join(f"{line}\n" for line in body.format(name=name).split("; ")),
    ]
    addresses = [
        f"add address={_THE_PORTS}/24 interface={port}\n",
        f"add address={_ITS}/24 interface={name}\nadd address={_MORE}/24 interface={name}\n",
    ]
    step = 1 if port_first else -1
    return (
        "# RouterOS 7.10\n" + "".join(menus[::step])
        + "/ip address\n" + "".join(addresses[::step])
        + f"/ipv6 address\nadd address={_V6}/64 interface={name}\n"
    )


#: ``(source, the port, the name it has on the target, the target)``
#: with no entry; and, by an entry for the port, onto every target.
_SAME_NAME = [
    (_FORTIOS, "port9", "ether9", _ROUTEROS), (_FORTIOS, "port9", "eth9", "vyos"),
    (_ROUTEROS, "ether9", "port9", _FORTIOS), (_ROUTEROS, "sfp9", "port9", _FORTIOS),
    (_ROUTEROS, "ether9", "eth9", "vyos"),
]
_COLLISIONS = [
    pytest.param(kind, port, name, target, {}, id=f"{kind}-{port}-{name}-{target}")
    for kind, (source, _called, _body) in _BESIDE.items()
    for of, port, name, target in _SAME_NAME if of == source
] + [
    pytest.param(kind, port, name, target, {port: name}, id=f"{kind}-entry-{target}")
    for kind, (source, _called, _body) in _BESIDE.items()
    for port, name in [("port1", "DMZ") if source == _FORTIOS else ("ether1", "sfp9")]
    for target in _PORT_9 if target != source
]


def _comments_of_it(job: MigrationJob) -> list[str]:
    return [line for line in job.rendered.splitlines() if "left out: " in line]


@pytest.mark.parametrize("port_first", [True, False], ids=["port-first", "port-last"])
@pytest.mark.parametrize(("kind", "port", "name", "target", "entries"), _COLLISIONS)
def test_the_port_has_the_name_and_the_other_is_said(
    kind: str, port: str, name: str, target: str,
    entries: dict[str, str | None], port_first: bool,
) -> None:
    source, called, _body = _BESIDE[kind]
    job = _job(source, target, _beside_a_port(kind, port, name, port_first), entries)
    assert job.port_renames[port] == name
    # The port has its own address, and nothing has the other's.
    assert _holders(job, target, _THE_PORTS)[:1] == [name]
    for address in (_ITS, _MORE):
        assert _holders(job, target, address) == []
    assert _V6 not in "".join(
        a.ip for iface in get_codec(target).parse(job.rendered).interfaces
        for a in iface.ipv6_addresses
    )
    # What it was is in one comment line, with all it takes to put it back.
    [said] = _comments_of_it(job)
    for part in (
        f"{called} {name} ", f"{port} of the source has this name here",
        f"{_ITS}/24", f"{_MORE}/24", f"{_V6}/64",
        *(["VLAN 55", "on lan" if source == _FORTIOS else "on bridge1"] if "vlan" in kind else []),
    ):
        assert part in said, said
    # And it is listed, once, as what it is: not in the output.
    assert name in job.unresolved_ports and name not in job.untranslated_ports
    assert job.fused_ports == {}
    assert job.status == MigrationJobStatus.partial
    assert sum("left out: " in line for line in job.warnings) == 1
    assert (
        "1 other name(s) were left out because another interface has the "
        "name in the output; a comment line there says what each held."
    ) in job.error
    assert not any(
        f"{name!r}; left verbatim" in line or "the name of a port on the target" in line
        for line in job.warnings
    )


@pytest.mark.parametrize("port_first", [True, False], ids=["port-first", "port-last"])
@pytest.mark.parametrize(("kind", "port", "name", "target", "entries"), _COLLISIONS)
def test_an_entry_brings_it_back_whole(
    kind: str, port: str, name: str, target: str,
    entries: dict[str, str | None], port_first: bool,
) -> None:
    source, _called, _body = _BESIDE[kind]
    text = _beside_a_port(kind, port, name, port_first)
    # A name each target reads as an interface of the kind.
    where = {
        _ROUTEROS: "vlan55", _FORTIOS: "lo55", "vyos": "lo55", "opnsense": "lo55",
        "juniper_junos": "lo0.55" if "vlan" not in kind else "irb.55",
        "cisco_nxos": "loopback55", "dell_os10": "loopback55", "aruba_aoscx": "loopback55",
    }.get(target, "Loopback55")
    if "vlan" in kind and target not in (_ROUTEROS, _FORTIOS, "vyos", "opnsense", "juniper_junos"):
        where = {"aruba_aoscx": "vlan55", "dell_os10": "vlan55"}.get(target, "Vlan55")
    job = _job(source, target, text, {**entries, name: where})
    assert _comments_of_it(job) == []
    assert not any("left out: " in line for line in job.warnings)
    assert name not in job.unresolved_ports + job.untranslated_ports
    assert _holders(job, target, _THE_PORTS)[:1] == [name]
    holders = _holders(job, target, _ITS)
    assert holders and name not in holders, job.rendered
    # An OPNsense zone has one IPv4 address, with or without an entry.
    assert _holders(job, target, _MORE) == ([] if target == "opnsense" else holders)


def test_what_went_with_it_is_said() -> None:
    """A route out of it has no interface to leave by."""
    text = _beside_a_port("fortios loopback", "port9", "ether9", True) + (
        "config router static\n    edit 1\n        set dst 198.51.100.0 255.255.255.0\n"
        '        set device "ether9"\n    next\nend\n'
    )
    job = _job(_FORTIOS, _ROUTEROS, text)
    assert "add dst-address=198.51.100.0/24" not in job.rendered
    assert any("198.51.100.0/24" in line for line in job.warnings), job.warnings


@pytest.mark.parametrize(("target", "end"), [("vyos", "*/"), ("opnsense", "-->")])
def test_its_name_cannot_end_the_comment(target: str, end: str) -> None:
    """Its name is the config's own text, and the port is given it."""
    name = "x*/ --> system { host-name y; }"
    job = _job(
        _FORTIOS, target, _beside_a_port("fortios loopback", "port1", name, True),
        {"port1": name},
    )
    [said] = _comments_of_it(job)
    assert said.count(end) == 1 and said.rstrip().endswith(end), said


def test_every_public_codec_has_a_comment_syntax() -> None:
    assert set(SYNTAX_OF) == set(_PORT_9)


def test_a_codec_with_no_comment_syntax_is_refused() -> None:
    """No syntax is guessed: ``#`` is no comment on every platform."""
    with pytest.raises(KeyError):
        with_what_was_left_out("text\n", [("loopback x", "left out")], "no_such_codec")


def test_every_kind_that_is_no_port_has_a_word() -> None:
    """One in the rule and not here is left out with no comment line
    where the declared target device has a port of its name."""
    assert set(port_names._CALLED) == port_names._STATED_AS_NO_PORT


# --- What the comment line says it held ------------------------------------

_NOT_ALL = (
    "this is not all it may have had: read the source config, its VRF "
    "first, before you put it back by hand"
)


def _fortios_beside(lines: str) -> str:
    """The loopback ``ether9`` with *lines*, beside ``port9``."""
    return _beside_a_port("fortios loopback", "port9", "ether9", True).replace(
        f"        set ip {_ITS} 255.255.255.0\n",
        f"{lines}        set ip {_ITS} 255.255.255.0\n",
    )


def test_one_that_is_shut_down_is_said_to_be() -> None:
    [said] = _comments_of_it(_job(_FORTIOS, _ROUTEROS, _fortios_beside("")))
    assert "shut down" not in said and _NOT_ALL in said
    [said] = _comments_of_it(
        _job(_FORTIOS, _ROUTEROS, _fortios_beside("        set status down\n"))
    )
    assert "; shut down; " in said and _NOT_ALL in said


def test_an_interface_in_a_vrf_nothing_read_is_not_said_to_have_no_address() -> None:
    """The FortiOS parser reads no VRF, and leaves the addresses of an
    interface in one out, in a row of the job.  The config has them."""
    job = _job(_FORTIOS, _ROUTEROS, _fortios_beside("        set vrf 10\n"))
    [said] = _comments_of_it(job)
    assert "it holds no address that was read; " in said and _NOT_ALL in said
    assert any("edit ether9: set vrf" in row for row in job.dropped_tier3_sections)


def test_a_routeros_tunnel_is_said_with_its_ends() -> None:
    text = _beside_a_port("routeros tunnel", "ether9", "eth9", True).replace(
        "remote-address=192.0.2.9", "local-address=192.0.2.1 remote-address=192.0.2.9 disabled=yes",
    ) + "/ip dhcp-client\nadd interface=eth9\n"
    job = _job(_ROUTEROS, "vyos", text)
    [said] = _comments_of_it(job)
    assert (
        "; shut down; a DHCP client; a tunnel gre from 192.0.2.1 to 192.0.2.9; " in said
    ), said
    # In a VRF it is written without its DHCP client, which is read no
    # more than its VRF is, and a row names it.
    job = _job(_ROUTEROS, "vyos", text + "/ip vrf\nadd name=red interfaces=eth9\n")
    [said] = _comments_of_it(job)
    assert "; shut down; a tunnel gre from 192.0.2.1 to 192.0.2.9; " in said, said
    assert _NOT_ALL in said
    assert any(
        row.startswith("/ip vrf eth9 (red): ") for row in job.dropped_tier3_sections
    )


def test_a_vrf_of_the_tree_is_said() -> None:
    iface = CanonicalInterface(
        name="mgmt", interface_type="ianaift:softwareLoopback", vrf="red",
        tunnel_source_interface="lo1",
    )
    _place, why = port_names._left_out_for_a_port(iface, None, "a port has this name")
    assert "it holds no address that was read; in VRF red; a tunnel from lo1; " in why


# --- Two kept names that differ in case ------------------------------------


@pytest.mark.parametrize("target", [t for t in _PORT_9 if t != _FORTIOS])
def test_two_kept_names_that_are_one_there_are_listed_as_one(target: str) -> None:
    """Neither is a port, so neither gives way to the other: both are
    written, and the job says that they are one interface there."""
    text = "config system interface\n" + "".join(
        f'    edit "{name}"\n        set ip {ip} 255.255.255.0\n        set type {kind}\n    next\n'
        for name, ip, kind in (("Mgmt", _ITS, "loopback"), ("mgmt", _MORE, "tunnel"))
    ) + "end\n"
    job = _job(_FORTIOS, target, text)
    assert job.untranslated_ports == ["Mgmt", "mgmt"] and job.unresolved_ports == []
    # RouterOS alone tells the two apart.
    assert job.fused_ports == ({} if target == _ROUTEROS else {"Mgmt": ["Mgmt", "mgmt"]})
    assert job.status == MigrationJobStatus.partial
