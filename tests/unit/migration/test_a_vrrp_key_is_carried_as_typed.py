"""A VRRP key is carried as it was typed, or left out and said.

The routers of a group drop each other's packets where their keys
differ, so a target given a wrong key makes a second master.  A device
that stores a key prints it encoded: Junos ``$9$...``, IOS-XE and EOS
``key-string 7``.  That is not the key, and another platform given it
takes it for the key itself.

What each target writes is read here as TEXT, against the statements its
vendor documents, typed by hand below: up to 0.8.2 each writer's line
was read back by the same codec's parser, which agreed with it.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._vrrp_keys import (
    key_of_junos,
    stored_by_junos,
    typed_key,
    why_not_written,
)
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_intent

#: A key no line of a config holds by chance, eight characters long: the
#: most Junos and IOS-XE take for one sent as it is.
_KEY = "zzFakeK1"

#: A value in the form Junos stores a key.  Made up: it decodes to
#: nothing.
_STORED = "$9$zzFakeStored"

_J = "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.2/24"


def _junos(kind: str, key: str) -> str:
    return (
        "set system host-name r1\n"
        f"{_J} vrrp-group 7 virtual-address 192.0.2.1\n"
        f"{_J} vrrp-group 7 authentication-type {kind}\n"
        f'{_J} vrrp-group 7 authentication-key "{key}"\n'
    )


def _iosxe(statement: str) -> str:
    return (
        "hostname r1\n"
        "!\n"
        "interface GigabitEthernet1/0/1\n"
        " no switchport\n"
        " ip address 192.0.2.2 255.255.255.0\n"
        " vrrp 7 ip 192.0.2.1\n"
        f" vrrp 7 authentication {statement}\n"
        "!\n"
        "end\n"
    )


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _protocols_said(job) -> tuple[list[str], list[tuple[str, str]]]:
    """The protocols the job's warnings say a VRRP group was written as;
    and for each comment line of the output that says it, the protocol
    it names and the line it follows."""
    warned = [m.group(1) for w in job.warnings if (m := _WRITTEN_AS.search(w))]
    lines = [line.strip() for line in job.rendered.splitlines()]
    commented = [
        (m.group(1), lines[n - 1])
        for n, line in enumerate(lines)
        if n and "review:" in line and (m := _WRITTEN_AS.search(line))
    ]
    return warned, commented


def _groups(codec: str, text: str) -> list[CanonicalVRRPGroup]:
    tree = get_codec(codec).parse(text)
    return [g for i in tree.interfaces for g in i.vrrp_groups]


#: The lines each target has for a key sent as it is and for one that
#: makes a digest, each with the statement its vendor documents:
#:
#: * EOS: ``vrrp <vrid> peer authentication {text <key> | ietf-md5
#:   key-string 0 <key>}`` (Arista, "VRRP and VARP").
#: * IOS-XE: ``vrrp <group> authentication {text <key> | md5 key-string
#:   <key>}`` (Cisco, "vrrp authentication").
#: * NX-OS: ``vrrp <group>`` / ``authentication text <key>`` (Cisco,
#:   Nexus 9000 Unicast Routing guide, Release 10.6(x), "Configure
#:   VRRP": "no authentication and plain text authentication"); it
#:   has no statement for a key that makes a digest (``_DIGEST_SAID``).
#: * Junos: ``authentication-type {simple | md5}``, ``authentication-key``
#:   (Juniper, "authentication-type (Interfaces)").
#: * RouterOS: ``authentication=simple|ah``, of version 2 alone (MikroTik,
#:   "VRRP").
_WRITTEN: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "arista_eos": (
        (f"vrrp 7 peer authentication text {_KEY}",),
        (f"vrrp 7 peer authentication ietf-md5 key-string 0 {_KEY}",),
    ),
    "cisco_iosxe_cli": (
        (f"vrrp 7 authentication text {_KEY}",),
        (f"vrrp 7 authentication md5 key-string {_KEY}",),
    ),
    "cisco_nxos": (
        (f"authentication text {_KEY}",),
        (),
    ),
    "juniper_junos": (
        ("authentication-type simple", f"authentication-key {_KEY}"),
        ("authentication-type md5", f"authentication-key {_KEY}"),
    ),
    "mikrotik_routeros": (
        (f"version=2 authentication=simple password={_KEY}",),
        (f"version=2 authentication=ah password={_KEY}",),
    ),
}

#: The targets in ``_WRITTEN`` that write a VRRP group as a group of
#: another protocol, typed by hand: the protocol, and the line of the
#: group that the comment line saying so follows.  None does: NX-OS
#: wrote every group as an HSRP one up to 0.8.2, and writes a group of
#: version 2, or of no stated version, in its own ``vrrp`` form now
#: (the groups it still writes as HSRP are
#: ``test_an_fhrp_group_is_written_or_said``'s).  A target that starts
#: to write one fails ``test_the_targets_that_write_another_protocol``.
ANOTHER_PROTOCOL: dict[str, tuple[str, str]] = {}

#: The targets in ``_WRITTEN`` that write the group and say, in a
#: comment line of it, that its key is not written where the key makes
#: a digest, with the words they say it in: NX-OS authenticates a
#: ``vrrp`` group by a text key alone.
_DIGEST_SAID = {"cisco_nxos": "the group's MD5 key is not written"}

#: The targets in ``_WRITTEN`` that say, in a comment line of the
#: group, that its source states no VRRP version, with the words they
#: say it in: NX-OS writes such a group as version 2, which a router
#: of the group that runs version 3 does not peer with.  A Junos
#: group states none (``VRRP_VERSION_NOT_STATED``).
VERSION_SAID = {"cisco_nxos": "the source states no VRRP version for the group"}

#: What a comment line or a warning says of such a group.
_WRITTEN_AS = re.compile(r"\ba VRRP group is written as an? (\w+) group\b")

#: The targets that write the group and have no statement for its key,
#: with the words of the comment that says so.
_NO_STATEMENT = {
    "aruba_aoss": "authentication",
    "cisco_iosxe": "authentication is not written",
    "dell_os10": "authentication key is not written",
    "fortigate_cli": "no setting for a VRRP authentication key",
}

#: The targets that write no VRRP group of the source: the group itself
#: is what holds the job.
_NO_GROUP = {"aruba_aoscx", "cisco_iosxr", "opnsense", "vyos"}


def test_every_public_codec_is_in_one_table():
    assert sorted([*_WRITTEN, *_NO_STATEMENT, *_NO_GROUP]) == sorted(
        list_public_codecs()
    )


@pytest.mark.parametrize("target", sorted(_WRITTEN))
@pytest.mark.parametrize("digest", [False, True], ids=["text", "md5"])
@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "juniper_junos"])
def test_a_typed_key_is_written_in_the_targets_statement(source, target, digest):
    text = (
        _junos("md5" if digest else "simple", _KEY) if source == "juniper_junos"
        else _iosxe(f"md5 key-string {_KEY}" if digest else f"text {_KEY}")
    )
    job = _job(source, target, text)
    lines = [line.strip() for line in job.rendered.splitlines()]
    for wanted in _WRITTEN[target][digest]:
        assert [line for line in lines if line.endswith(wanted)], (wanted, job.rendered)
    # Held where the target says, in the group's stanza, that its key
    # or its version is not written as the source has it, once for
    # each, and for nothing else anywhere.
    said = [
        *([VERSION_SAID[target]] if source == "juniper_junos" and target in VERSION_SAID else []),
        *([_DIGEST_SAID[target]] if digest and target in _DIGEST_SAID else []),
    ]
    reviews = [w for w in job.warnings if w.startswith("Review:")]
    assert _protocols_said(job) == ([], []), job.rendered
    assert len(reviews) == len(said), reviews
    assert all(any(words in r for r in reviews) for words in said), reviews
    assert job.status is (
        MigrationJobStatus.partial if said else MigrationJobStatus.completed
    )
    if digest and target in _DIGEST_SAID:
        assert _KEY not in job.rendered
        assert not any(_KEY in w for w in job.warnings)


def test_the_targets_that_write_another_protocol():
    """Measured, not typed: every public codec is given a VRRP group,
    and the targets whose output says, in the group's stanza, that it
    is written as a group of another protocol are the table's."""
    measured = {}
    for target in list_public_codecs():
        text = _iosxe(f"text {_KEY}")
        if target == "aruba_aoss":
            # AOS-S has a group on a VLAN alone.
            text = text.replace("GigabitEthernet1/0/1\n no switchport", "Vlan30")
        _, commented = _protocols_said(_job("cisco_iosxe_cli", target, text))
        if commented:
            measured[target] = commented
    assert measured == {t: [said] for t, said in ANOTHER_PROTOCOL.items()}


@pytest.mark.parametrize("target", sorted([*_NO_STATEMENT, *_NO_GROUP]))
def test_a_target_with_no_statement_says_so_and_shows_no_key(target):
    text = _iosxe(f"text {_KEY}")
    if target == "aruba_aoss":
        # AOS-S has a group on a VLAN alone.
        text = text.replace("GigabitEthernet1/0/1\n no switchport", "Vlan30")
    job = _job("cisco_iosxe_cli", target, text)
    assert job.status is MigrationJobStatus.partial
    assert _KEY not in job.rendered
    assert not any(_KEY in w for w in job.warnings)
    if target in _NO_STATEMENT:
        comments = [x for x in job.rendered.splitlines() if "review:" in x]
        assert [x for x in comments if _NO_STATEMENT[target] in x], comments


@pytest.mark.parametrize("target", sorted(set(list_public_codecs()) - {"juniper_junos"}))
@pytest.mark.parametrize("kind", ["simple", "md5"])
def test_a_key_as_junos_stores_it_is_given_to_nothing_else(target, kind):
    """Up to 0.8.2 EOS, IOS-XE, NX-OS and RouterOS were given ``$9$...``
    as the key itself, in jobs that said ``completed``."""
    job = _job("juniper_junos", target, _junos(kind, _STORED))
    assert "zzFakeStored" not in job.rendered
    assert not any("zzFakeStored" in w for w in job.warnings)
    assert job.status is MigrationJobStatus.partial
    if target in _WRITTEN:
        assert "the form Junos stores it" in job.rendered


@pytest.mark.parametrize("kind", ["simple", "md5"])
def test_junos_is_given_back_what_it_stored(kind):
    job = _job("juniper_junos", "juniper_junos", _junos(kind, _STORED))
    assert f"{_J} vrrp-group 7 authentication-type {kind}\n" in job.rendered
    assert f'{_J} vrrp-group 7 authentication-key "{_STORED}"\n' in job.rendered
    assert job.status is MigrationJobStatus.completed


def test_junos_statements_are_read_in_either_order():
    lines = _junos("md5", _STORED).splitlines()
    turned = "\n".join([*lines[:2], lines[3], lines[2]]) + "\n"
    assert _groups("juniper_junos", turned) == _groups(
        "juniper_junos", _junos("md5", _STORED),
    )
    # ``simple`` where no type is stated, as Juniper's default.
    alone = "\n".join([*lines[:2], f"{_J} vrrp-group 7 authentication-key {_KEY}"])
    assert _groups("juniper_junos", alone)[0].authentication == f"plain:{_KEY}"


@pytest.mark.parametrize(("statement", "held", "row"), [
    (f"text {_KEY}", f"plain:{_KEY}", ""),
    (_KEY, f"plain:{_KEY}", ""),
    (f"md5 key-string {_KEY}", f"md5:{_KEY}", ""),
    (f"md5 key-string 0 {_KEY}", f"md5:{_KEY}", ""),
    (f"md5 key-string {_KEY} timeout 30", f"md5:{_KEY}",
     "authentication md5 key-string timeout"),
    (f"md5 key-string 7 {_KEY}", "",
     "authentication md5 key-string 7"),
    (f"md5 key-chain {_KEY}", "",
     "authentication md5 key-chain"),
    (f"md5 {_KEY}", "", "authentication"),
])
def test_each_form_of_the_ios_xe_statement_is_read_or_said(statement, held, row):
    """Cisco: ``vrrp group authentication {text-string | text text-string
    | md5 {key-chain name | key-string [0 | 7] key [timeout seconds]}}``.
    Up to 0.8.2 only the second and the third form were read, and nothing
    said that another was not."""
    tree = get_codec("cisco_iosxe_cli").parse(_iosxe(statement))
    assert [g.authentication for i in tree.interfaces for g in i.vrrp_groups] == [held]
    rows = [r for r in tree.dropped_tier3_sections if r.startswith("vrrp ")]
    assert len(rows) == bool(row)
    assert all(r.startswith(f"vrrp {row}: GigabitEthernet1/0/1 group 7") for r in rows)
    assert not any(_KEY in r for r in rows)


@pytest.mark.parametrize(("scheme", "longest"), [("plain", 8), ("md5", 16)])
def test_a_key_longer_than_junos_takes_is_said(scheme, longest):
    """Juniper: 1 through 8 characters for ``simple``, 1 through 16 for
    ``md5``."""
    fits = _render("juniper_junos", f"{scheme}:{'k' * longest}")
    assert f"authentication-key {'k' * longest}\n" in fits
    over = _render("juniper_junos", f"{scheme}:{'k' * (longest + 1)}")
    assert "kkkk" not in over
    assert "authentication-type" not in over.replace(
        "takes for authentication-type", "",
    )
    assert f"longer than the {longest} characters Junos takes" in over


def _render(codec: str, authentication: str, **more) -> str:
    return get_codec(codec).render(CanonicalIntent(
        hostname="r1",
        interfaces=[CanonicalInterface(
            name=more.pop("name", "ge-0/0/1"),
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8::2", prefix_length=64)],
            vrrp_groups=[CanonicalVRRPGroup(
                group_id=7, mode="vrrp", virtual_ips=["192.0.2.1"],
                authentication=authentication, **more,
            )],
        )],
    ))


def test_routeros_writes_no_key_for_a_group_with_an_ipv6_address():
    """MikroTik gives authentication for version 2, which has no IPv6."""
    out = _render(
        "mikrotik_routeros", f"plain:{_KEY}", name="ether1",
        virtual_ipv6s=["2001:db8::1"],
    )
    assert "v3-protocol=ipv6" in out
    assert "version=2" not in out
    assert _KEY not in out
    assert "# review: RouterOS authenticates a group in version 2 of VRRP" in out


def test_routeros_writes_no_version_for_a_group_with_no_key():
    assert "version=2" not in _render("mikrotik_routeros", "", name="ether1")


def test_a_key_in_a_fortios_group_is_a_row():
    """No FortiOS page has the setting; up to 0.8.2 the codec wrote it."""
    text = (
        "config system interface\n"
        '    edit "port1"\n'
        "        set ip 192.0.2.2 255.255.255.0\n"
        "        config vrrp\n"
        "            edit 7\n"
        "                set vrip 192.0.2.1\n"
        f"                set authentication ENC {_KEY}\n"
        "            next\n"
        "        end\n"
        "    next\n"
        "end\n"
    )
    tree = get_codec("fortigate_cli").parse(text)
    assert [g.authentication for i in tree.interfaces for g in i.vrrp_groups] == [""]
    rows = [r for r in tree.dropped_tier3_sections if "set authentication" in r]
    assert len(rows) == 1
    assert "port1 vrrp 7" in rows[0]
    assert _KEY not in rows[0]


@pytest.mark.parametrize("codec", ["cisco_iosxe_cli", "cisco_nxos", "arista_eos", "juniper_junos"])
@pytest.mark.parametrize("held", ["zzNoScheme", "ah:zzNoScheme", "carp-key:zzNoScheme", "md5:"])
def test_a_key_of_no_scheme_the_target_has_is_said(codec, held):
    out = _render(codec, held, name="GigabitEthernet1/0/1" if codec == "cisco_iosxe_cli" else "Ethernet1")
    assert "zzNoScheme" not in out
    assert "review:" in out


def test_the_sanitiser_keeps_what_says_how_a_key_is_held():
    tree = get_codec("juniper_junos").parse(_junos("md5", _STORED))
    clean, _ = sanitize_intent(tree)
    held = clean.interfaces[0].vrrp_groups[0].authentication
    assert held.startswith("junos:md5:$9$")
    assert "zzFakeStored" not in held
    out = get_codec("juniper_junos").render(clean)
    assert "vrrp-group 7 authentication-type md5\n" in out
    assert get_codec("juniper_junos").parse(out).interfaces[0].vrrp_groups == (
        clean.interfaces[0].vrrp_groups
    )


@pytest.mark.parametrize(("held", "typed", "stored"), [
    ("", None, None),
    ("plain:a", ("plain", "a"), None),
    ("md5:a:b", ("md5", "a:b"), None),
    ("ah:a", ("ah", "a"), None),
    ("md5:", None, None),
    ("nothing", None, None),
    ("carp-key:a", None, None),
    ("junos:md5:$9$a", None, ("md5", "$9$a")),
    ("junos:md5", None, None),
])
def test_which_values_are_a_key(held, typed, stored):
    assert typed_key(held) == typed
    assert stored_by_junos(held) == stored
    assert "Junos stores" in why_not_written("junos:md5:$9$a", "EOS")
    assert "$9$" not in why_not_written("junos:md5:$9$a", "EOS")


def test_the_schemes_of_junos():
    assert key_of_junos("simple", "a") == "plain:a"
    assert key_of_junos("md5", "a") == "md5:a"
    assert key_of_junos("simple", "$9$a") == "junos:simple:$9$a"
