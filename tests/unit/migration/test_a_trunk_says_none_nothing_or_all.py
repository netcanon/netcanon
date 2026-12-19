"""A trunk that says none, nothing, or all carries that on every target.

The canonical tree had ONE value, an empty list, for three statements:
a trunk that allows no VLAN, a trunk that states no list, and AOS-CX's
own `all`.  Each renderer picked a reading for all three, and
`switchport trunk allowed vlan none` came out as a trunk of every VLAN
on four targets, in a job that said `completed`.  A list now means what
it says -- empty is none, every id is every VLAN -- and the parser,
which knows its platform, resolves "nothing stated" from one table.

Every public codec is a target here.  The sources say each statement in
their OWN grammar, and what each means is written out here by hand
(`NOTHING_MEANS`, `_means`): it is not taken from the table the parsers
read, which is compared with it in a test of its own.  The OUTPUT is
read two ways, and neither asks the code under test what a default is:

* as TEXT, by a reader written here for each target's grammar.  The
  target's own parser was blind to this defect: it read its own "no
  allowed line", and AOS-CX its own `all`, as the same empty list the
  source had, so a check that only parsed the output passed every wrong
  cell;
* with the target's parser, as ports in VLANs.

A trunk's list is what the trunk CARRIES, its native VLAN among
them.  So one statement here has a third meaning: an OS10 trunk with
an access VLAN and no allowed line carries that VLAN, untagged, and
no other (`ONLY_UNTAGGED`) -- OS10 states the untagged VLAN beside an
allowed line that names tagged VLANs only.  And a native VLAN beside
a list that leaves it out (`none`, native 999) is on no port of any
output.  What each platform's text says of the two is the subject of
``test_the_list_holds_the_native_vlan.py``.

Two things about WHO states a list follow from that, and have a
section each.  A stanza met twice is one interface: what it states is
kept by its name, not resolved a stanza, and a stanza of trunk lines
and no mode is a record of the trunk its interface says it is.  And a
trunk line with no mode line makes no trunk: the port keeps the line,
as IOS-XE, NX-OS and EOS do, and carries nothing by it.  (Up to 0.8.1
the NX-OS and EOS parsers took such a port for a trunk, and a second
stanza with no mode line was a record with no mode: two gaps that
were pinned here, and are closed.)  A third has a section near the
foot: a LAG member that says it is a trunk and states no list carries
what its port-channel carries, not every VLAN.

Two gaps are known and NOT closed by the code under test.  Each is a
named set that is compared for equality with what is measured, so the
change that closes one fails here until its pin is taken out:
`CANNOT_BE_TOLD_ALL` (OS10 has no word for every VLAN) and
`AOSS_WRITES_NO_PORT_OF` (AOS-S has no name for some sources' ports).
A third is pinned by a test of its own: `none` on a port that is not
a trunk is dropped.

At the foot: a public codec whose parser can make a trunk is in the
table or is named, with its reason, among those that have no allowed
list -- so the next codec cannot join without saying which.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalInterface, CanonicalVlan
from netcanon.migration.canonical.transforms import is_every_vlan
from netcanon.migration.codecs._helpers import (
    TRUNK_ALL,
    TRUNK_NONE,
    TRUNK_SOME,
    TRUNK_THAT_STATES_NO_LIST,
    VLAN_IDS,
    TrunksByName,
    merge_trunk_allowed,
    switchport_trunk_allowed_value,
    trunk_list_says,
    unstated_trunk_list,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.services.migration_pipeline import run_plan_with_checked_names, run_plan_with_overrides
from tests.unit.migration.test_a_vlan_left_out_stays_out import WRITES_A_TRUNKS_VLANS

pytestmark = pytest.mark.unit

NONE, ALL = "none", "all"
DECLARED = (10, 100, 999)
EVERY_ID = set(range(1, 4095))

# ---------------------------------------------------------------------------
# Sources: one trunk, one access port in VLAN 10, three declared VLANs
# ---------------------------------------------------------------------------


def _iosxe(*trunk: str) -> str:
    return "\n".join([
        "hostname sw1", "!",
        "vlan 10", " name users", "!", "vlan 100", " name secure", "!", "vlan 999", " name mgmt", "!",
        "interface GigabitEthernet1/0/1", " switchport mode trunk", *(f" {line}" for line in trunk), "!",
        "interface GigabitEthernet1/0/2", " switchport mode access", " switchport access vlan 10", "!",
        "end", "",
    ])


def _eos(*trunk: str) -> str:
    return "\n".join([
        "hostname sw1", "!",
        "vlan 10", "   name users", "!", "vlan 100", "   name secure", "!", "vlan 999", "   name mgmt", "!",
        "interface Ethernet1", "   switchport mode trunk", *(f"   {line}" for line in trunk), "!",
        "interface Ethernet2", "   switchport access vlan 10", "!",
        "end", "",
    ])


def _nxos(*trunk: str) -> str:
    return "\n".join([
        "hostname sw1", "",
        "vlan 10", "  name users", "vlan 100", "  name secure", "vlan 999", "  name mgmt", "",
        "interface Ethernet1/1", "  switchport mode trunk", *(f"  {line}" for line in trunk), "",
        "interface Ethernet1/2", "  switchport access vlan 10", "",
    ])


def _os10(*trunk: str) -> str:
    return "\n".join([
        "hostname sw1", "!",
        "interface vlan10", " description users", " no shutdown", "!",
        "interface vlan100", " description secure", " no shutdown", "!",
        "interface vlan999", " description mgmt", " no shutdown", "!",
        "interface ethernet1/1/1", " no shutdown", " switchport mode trunk", *(f" {line}" for line in trunk), "!",
        "interface ethernet1/1/2", " no shutdown", " switchport access vlan 10", "!",
        "",
    ])


def _aoscx(*trunk: str) -> str:
    return "\n".join([
        "hostname sw1",
        "vlan 10", "    name users", "vlan 100", "    name secure", "vlan 999", "    name mgmt",
        "interface 1/1/1", "    no shutdown", "    no routing", *(f"    {line}" for line in trunk),
        "interface 1/1/2", "    no shutdown", "    no routing", "    vlan access 10",
        "",
    ])


def _junos(*trunk: str) -> str:
    return "\n".join([
        "set system host-name sw1",
        "set vlans users vlan-id 10", "set vlans secure vlan-id 100", "set vlans mgmt vlan-id 999",
        "set interfaces ge-0/0/1 unit 0 family ethernet-switching interface-mode trunk",
        *(f"set interfaces ge-0/0/1 {line}" for line in trunk),
        "set interfaces ge-0/0/2 unit 0 family ethernet-switching interface-mode access",
        "set interfaces ge-0/0/2 unit 0 family ethernet-switching vlan members users",
        "",
    ])


_ALLOWED = "switchport trunk allowed vlan"
_NATIVE = "switchport trunk native vlan 999"

#: The statements the three platforms with the Cisco list grammar can
#: make: what follows `switchport mode trunk`, and what it means.
_CISCO_STATEMENTS: dict[str, tuple[str, ...]] = {
    "none": (f"{_ALLOWED} none",),
    "none, native 999": (_NATIVE, f"{_ALLOWED} none"),
    "a remove that empties": (f"{_ALLOWED} 100", f"{_ALLOWED} remove 100"),
    "except every id": (f"{_ALLOWED} except 1-4094",),
    "nothing": (),
    "native 999 only": (_NATIVE,),
    "add on the first line": (f"{_ALLOWED} add 100",),
    "all": (f"{_ALLOWED} all",),
}

#: (source codec, what the trunk says) -> the text, in that codec's
#: own grammar.
SOURCES: dict[tuple[str, str], str] = {
    **{
        (codec, says): write(*lines)
        for codec, write in (("cisco_iosxe_cli", _iosxe), ("arista_eos", _eos), ("cisco_nxos", _nxos))
        for says, lines in _CISCO_STATEMENTS.items()
    },
    # OS10 has no way to say every VLAN: no word, ids that end at 4093,
    # and a VLAN has to exist before it is listed.  Its native VLAN is
    # the access VLAN of a trunk.
    ("dell_os10", "nothing"): _os10(),
    ("dell_os10", "native 999 only"): _os10("switchport access vlan 999"),
    # AOS-CX has no way to say no VLAN.  A trunk there is a native line,
    # an allowed line, or both; the native line alone is "nothing".
    ("aruba_aoscx", "nothing"): _aoscx("vlan trunk native 1"),
    ("aruba_aoscx", "native 999 only"): _aoscx("vlan trunk native 999"),
    ("aruba_aoscx", "all"): _aoscx("vlan trunk native 1", "vlan trunk allowed all"),
    ("juniper_junos", "nothing"): _junos(),
    ("juniper_junos", "native 999 only"): _junos("native-vlan-id 999"),
    ("juniper_junos", "all"): _junos("unit 0 family ethernet-switching vlan members all"),
}

#: What a trunk that states NO allowed list carries on each platform.
#: Written here by hand from the vendors' own pages (the sentences and
#: their sources are in
#: docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md):
#: every VLAN on IOS-XE, EOS and NX-OS; every VLAN on AOS-CX, where
#: the switch adds `vlan trunk allowed all` itself; no tagged VLAN on
#: OS10; no VLAN on Junos.
NOTHING_MEANS = {
    "cisco_iosxe_cli": ALL,
    "arista_eos": ALL,
    "cisco_nxos": ALL,
    "aruba_aoscx": ALL,
    "dell_os10": NONE,
    "juniper_junos": NONE,
}

#: What each statement means that is not the platform's "nothing".
_STATED = {
    "none": NONE, "none, native 999": NONE, "a remove that empties": NONE, "except every id": NONE, "all": ALL,
}


#: What an OS10 trunk with an access VLAN and no allowed line carries:
#: that VLAN, untagged, and no tagged VLAN.  Its list in the tree is
#: that one id.
ONLY_UNTAGGED = "its untagged VLAN alone"


def _means(source: str, says: str) -> str:
    """NONE, ALL or ONLY_UNTAGGED.  A native VLAN alone, and `add` on
    a stanza's first allowed line, both leave the list at what the
    platform's trunk carries when it states none (`add` adds to that
    list).  On OS10 that is no TAGGED VLAN, and the untagged one is a
    statement beside the allowed line: the trunk carries it."""
    if source == "dell_os10" and _native(says):
        return ONLY_UNTAGGED
    return _STATED.get(says) or NOTHING_MEANS[source]


def _native(says: str) -> int | None:
    return 999 if "native 999" in says else None


#: The platforms whose trunk has native VLAN 1 when its text states
#: none (the vendor reference has each vendor's sentence).  By hand:
#: the codecs read their own table.
_NATIVE_ONE_UNSTATED = frozenset({"arista_eos", "aruba_aoscx", "cisco_iosxe_cli", "cisco_nxos"})


def _native_meant(source: str, says: str) -> int | None:
    """The native VLAN of the source's trunk: the one its text states
    (VLAN 999 in some statements; AOS-CX's "nothing" is `vlan trunk
    native 1`), and otherwise the platform's own -- VLAN 1 on four
    platforms, where the trunk's list holds it, which among these
    statements is where the list is every VLAN."""
    stated = _native(says) or (1 if "native 1" in SOURCES[(source, says)] else None)
    if stated is not None:
        return stated
    return 1 if source in _NATIVE_ONE_UNSTATED and _means(source, says) == ALL else None


# ``WRITES_A_TRUNKS_VLANS``: the targets whose output says which VLANs a
# trunk carries.  The rest (routers, firewalls, the NETCONF stub) write
# none, for any list.  The set is the one of the module it is imported
# from, which measures it: a codec that starts to write a trunk's VLANs
# fails there until it is listed, and fails here until it has a reader
# (`_says_in_text`).

#: KNOWN GAP, pinned.  Targets that cannot be told "every VLAN" and do
#: not yet write the nearest thing they have.  OS10 has no word for
#: it, its ids end at 4093, and a VLAN must exist before a port is put
#: in it; the renderer writes `1-4094` under a review line that says
#: so (`test_os10_says_so_beside_every_vlan`), and the job restates the
#: line and is `partial` (`test_the_job_says_what_a_target_cannot`).
#: The change that makes OS10 write the VLANs it declares takes it out
#: of here.
CANNOT_BE_TOLD_ALL = frozenset({"dell_os10"})

#: What the text reader below gives for the form that gap takes.
_IDS_OS10_HAS_NOT = "ids OS10 does not have"

#: KNOWN GAP, pinned, and not this module's subject.  AOS-S has no
#: name for a port of these sources (`Ethernet1/1`, `1/1/1`,
#: `ethernet1/1/1`) with no device declared: the AOS-S renderer writes
#: NO membership for the port, tagged or untagged.  The job lists the
#: name (`unresolved_ports`) and is `partial` on the path every plan
#: endpoint takes (`test_the_job_says_what_a_target_cannot`); the bare
#: pipeline stage this module's `_job` calls says `completed`.
#: Measured below, so that these cells are not skipped in silence; the
#: change that mends it takes the sources out of here.
AOSS_WRITES_NO_PORT_OF = frozenset({"aruba_aoscx", "cisco_nxos", "dell_os10"})

# ---------------------------------------------------------------------------
# The output, read as TEXT: one reader for each target grammar
# ---------------------------------------------------------------------------

#: Targets on which a trunk with no allowed line carries every VLAN.
_NO_LINE_IS_EVERY_VLAN = frozenset({"arista_eos", "cisco_iosxe_cli", "cisco_nxos"})

_IDS_SPELLED_OUT = "every id spelled out"
_THE_WORD_ALL = "the word all on a trunk"
_SOME = "some"


def _ids(text: str) -> set[int]:
    ids: set[int] = set()
    for part in text.replace(" ", "").split(","):
        low, _, high = part.partition("-")
        if low.isdigit() and (high.isdigit() or not high):
            ids.update(range(int(low), int(high or low) + 1))
    return ids


def _stanzas(rendered: str) -> list[list[str]]:
    """`interface ...` stanzas: the header and its indented lines."""
    out: list[list[str]] = []
    for line in rendered.splitlines():
        if line.startswith("interface "):
            out.append([line])
        elif out and line[:1] in (" ", "\t"):
            out[-1].append(line.strip())
        elif out and line.strip():
            out.append([])            # a column-0 line closes the stanza
    return [stanza for stanza in out if stanza]


def _the_trunk(target: str, rendered: str) -> list[str]:
    trunks = [stanza for stanza in _stanzas(rendered) if "switchport mode trunk" in stanza]
    assert len(trunks) == 1, f"{target}: {len(trunks)} trunk stanzas"
    return trunks[0]


def _switchport_text(target: str, rendered: str, declared: tuple[int, ...] = DECLARED) -> str:
    """IOS-XE, EOS, NX-OS and OS10: the `switchport trunk allowed vlan`
    line of the one trunk stanza, or the lack of one."""
    return _switchport_says(target, _the_trunk(target, rendered), declared)


def _untagged_stated(target: str, stanza: list[str]) -> int | None:
    """The VLAN a trunk stanza STATES untagged: the native line of
    IOS-XE, EOS and NX-OS; on OS10 the access line, which `no
    switchport access vlan` takes back."""
    lead = "switchport access vlan " if target == "dell_os10" else "switchport trunk native vlan "
    stated = None
    for line in stanza:
        if line.startswith(lead) and line.removeprefix(lead).isdigit():
            stated = int(line.removeprefix(lead))
        elif target == "dell_os10" and line == "no switchport access vlan":
            stated = None
    return stated


def _switchport_says(target: str, stanza: list[str], declared: tuple[int, ...] = DECLARED) -> str:
    """The same, of one trunk stanza."""
    allowed = [line for line in stanza if line.startswith(_ALLOWED + " ")]
    untagged = _untagged_stated(target, stanza)
    if not allowed:
        if target in _NO_LINE_IS_EVERY_VLAN:
            return ALL
        # OS10: no tagged VLAN.  The access VLAN is stated beside the
        # allowed line, and the trunk carries it.
        return NONE if untagged is None else ONLY_UNTAGGED
    assert len(allowed) == 1, allowed
    value = allowed[0].removeprefix(_ALLOWED + " ").strip()
    if value == "none":
        return NONE
    if target == "dell_os10":
        # The allowed line names tagged VLANs: no VLAN is on it and on
        # the access line.
        assert untagged not in _ids(value), stanza
        # No word for every VLAN and no id past 4093.  The nearest OS10
        # has is the VLANs the output declares.
        if value == "all" or max(_ids(value), default=0) > 4093:
            return _IDS_OS10_HAS_NOT
        carried = _ids(value) | ({untagged} if untagged is not None else set())
        return ALL if carried >= set(declared) else _SOME
    if value == "all":
        # Grammar, but not what the device prints, and not what makes a
        # trunk that stated no list come back as it went.
        return _THE_WORD_ALL
    if _ids(value) == EVERY_ID:
        # 19,000 characters on IOS-XE and EOS, and ids NX-OS keeps for
        # itself: every VLAN is the trunk with no allowed line.
        return _IDS_SPELLED_OUT
    if _ids(value) == {untagged}:
        return ONLY_UNTAGGED          # the list is the native VLAN and no other
    return _SOME


def _aoscx_text(rendered: str) -> str:
    """AOS-CX: the `vlan trunk` lines of the one L2 port that is not
    an access port."""
    l2 = _aoscx_trunks(rendered)
    assert len(l2) == 1, f"aruba_aoscx: {len(l2)} L2 stanzas that are not access ports"
    return _aoscx_says(l2[0])


def _aoscx_trunks(rendered: str) -> list[list[str]]:
    return [
        stanza for stanza in _stanzas(rendered)
        if "no routing" in stanza and not any(line.startswith("vlan access") for line in stanza)
    ]


def _aoscx_says(stanza: list[str]) -> str:
    """The same, of one such stanza."""
    allowed = [line for line in stanza if line.startswith("vlan trunk allowed ")]
    native = [line for line in stanza if line.startswith("vlan trunk native ")]
    if not allowed:
        # A native line alone makes the switch run `vlan trunk allowed
        # all` itself.  Neither line is no trunk at all.
        return ALL if native else NONE
    assert len(allowed) == 1, allowed
    value = allowed[0].removeprefix("vlan trunk allowed ").strip()
    if value == "all":
        return ALL
    if _ids(value) == EVERY_ID:
        return _IDS_SPELLED_OUT       # its word is `all`, and reads back otherwise
    if native and _ids(value) == {int(native[0].split()[3])}:
        return ONLY_UNTAGGED          # the list is the native VLAN and no other
    return _SOME


def _junos_text(rendered: str) -> str:
    # (A set: two records of one interface write its mode line twice,
    # and it is one trunk.)
    trunk = sorted(set(re.findall(
        r"^set interfaces (\S+) unit 0 family ethernet-switching interface-mode trunk$", rendered, re.M,
    )))
    assert len(trunk) == 1, f"juniper_junos: {len(trunk)} trunks"
    members = re.findall(
        rf"^set interfaces {re.escape(trunk[0])} unit 0 family ethernet-switching vlan members (\S+)$",
        rendered, re.M,
    )
    if not members:
        return NONE
    if members == ["all"]:
        return ALL
    named = {name: int(vid) for name, vid in re.findall(r"^set vlans (\S+) vlan-id (\d+)$", rendered, re.M)}
    native = re.findall(rf"^set interfaces {re.escape(trunk[0])} native-vlan-id (\d+)$", rendered, re.M)
    if native and [named.get(member) for member in members] == [int(native[0])]:
        return ONLY_UNTAGGED          # a member of its native VLAN and of no other
    return _SOME


def _aoss_ports(listed: str) -> set[str]:
    """The ports of an AOS-S port list: `1/1-1/3` runs over the last
    number of its two ends."""
    ports: set[str] = set()
    for part in listed.replace(" ", "").split(","):
        ends = re.fullmatch(r"(.*?)(\d+)-(.*?)(\d+)", part)
        if ends and ends.group(1) == ends.group(3):
            ports.update(f"{ends.group(1)}{n}" for n in range(int(ends.group(2)), int(ends.group(4)) + 1))
        elif part:
            ports.add(part)
    return ports


def _aoss_text(rendered: str, declared: tuple[int, ...] = DECLARED) -> str:
    """AOS-S says it VLAN by VLAN: the trunk is the port that is
    tagged somewhere, and it carries each VLAN the output declares --
    tagged, or untagged in the one that lists it so -- or none.  The
    VLAN it is untagged in is read from the text, like the rest."""
    tagged: dict[int, set[str]] = {}
    untagged: dict[int, set[str]] = {}
    vid = None
    for line in rendered.splitlines():
        stanza = re.match(r"^vlan (\d+)\s*$", line)
        words = line.split(None, 1)
        if stanza:
            vid = int(stanza.group(1))
        elif line.strip() == "exit":
            vid = None
        elif vid is not None and len(words) == 2 and words[0] in ("tagged", "untagged"):
            (tagged if words[0] == "tagged" else untagged).setdefault(vid, set()).update(_aoss_ports(words[1]))
    trunk = set().union(*tagged.values())
    if not trunk:
        return NONE
    carried = set(tagged) | {vid for vid, ports in untagged.items() if ports & trunk}
    return ALL if carried >= set(declared) else _SOME


def _says_in_text(target: str, rendered: str, declared: tuple[int, ...] = DECLARED) -> str:
    """What the TEXT of an output with one trunk says the trunk
    carries: NONE, ALL, ONLY_UNTAGGED, or the name of another form.
    *declared* is the VLANs the output declares, for the two targets
    whose nearest thing to "every VLAN" is those."""
    if target in ("arista_eos", "cisco_iosxe_cli", "cisco_nxos", "dell_os10"):
        return _switchport_text(target, rendered, declared)
    if target == "aruba_aoscx":
        return _aoscx_text(rendered)
    if target == "juniper_junos":
        return _junos_text(rendered)
    assert target == "aruba_aoss", target
    return _aoss_text(rendered, declared)


# ---------------------------------------------------------------------------
# The output, read with the target's parser
# ---------------------------------------------------------------------------


def _ports_in(parsed, vid: int) -> set[str]:
    """The ports the tree puts in VLAN *vid*, by either record.  A
    trunk's native VLAN is on the port where the trunk's list holds
    it, which the look in the list finds; one the list leaves out is
    stated and not carried, and is on no port.  A list on a port that
    is NOT a trunk (IOS-XE, NX-OS and EOS keep one, and do not act on
    it) puts the port in no VLAN, and so does an access VLAN on a
    trunk (the same three keep that line too)."""
    names = {
        iface.name for iface in parsed.interfaces
        if (iface.switchport_mode == "trunk" and vid in (iface.trunk_allowed_vlans or []))
        or (iface.switchport_mode != "trunk" and vid == iface.access_vlan)
    }
    for vlan in parsed.vlans:
        if vlan.id == vid:
            names.update(vlan.tagged_ports or [])
            names.update(vlan.untagged_ports or [])
    return names


def _job(source: str, says: str, target: str):
    job = run_plan_with_overrides(
        get_codec(source), get_codec(target), SOURCES[(source, says)], port_rename_map={}, force=True,
    )
    assert job.rendered, f"{source} ({says}) to {target}: nothing rendered ({job.status})"
    return job


_WORDS_FOR_EVERYTHING = ("vlan members all", "allowed vlan all", "vlan trunk allowed all", "allowed vlan 1-4094")


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize("source,says", sorted(SOURCES))
def test_the_output_says_what_the_source_did(source: str, says: str, target: str) -> None:
    means = _means(source, says)
    job = _job(source, says, target)
    if target not in WRITES_A_TRUNKS_VLANS:
        # A router, a firewall, the NETCONF stub: no trunk VLANs for any list.
        for word in _WORDS_FOR_EVERYTHING:
            assert word not in job.rendered, (source, says, target, word)
        return
    if target == "aruba_aoss" and source in AOSS_WRITES_NO_PORT_OF:
        return                      # the pinned gap above; see its own test
    # 1. As text.
    said = _says_in_text(target, job.rendered)
    if target in CANNOT_BE_TOLD_ALL and means == ALL:
        assert said == _IDS_OS10_HAS_NOT, (source, says, target, said)   # pinned; see its own test
    else:
        assert said == means, (
            f"{source} says {says!r} (which is {means}); the {target} output says {said}"
        )
    # 2. With the target's parser: VLANs 100 and 999 are on the trunk
    # alone, or on no port.  VLAN 999 is the native VLAN of some of
    # these trunks, and it is carried where the list holds it -- a
    # trunk of every VLAN, an OS10 trunk's access VLAN -- and on no
    # port where the list leaves it out (`none` beside a native line).
    parsed = get_codec(target).parse(job.rendered)
    for vid, carried in ((100, means == ALL), (999, means in (ALL, ONLY_UNTAGGED))):
        ports = _ports_in(parsed, vid)
        if carried:
            assert len(ports) == 1, f"{source} ({says}) to {target}: VLAN {vid} is on {sorted(ports)}"
        else:
            assert not ports, f"{source} ({says}) to {target}: VLAN {vid} is on {sorted(ports)}"


def test_each_source_parses_as_it_is_meant() -> None:
    """One trunk and one access port on its own parser, and the trunk's
    list is empty, every id, or its untagged VLAN alone, as the
    statement means."""
    for (source, says), text in SOURCES.items():
        parsed = get_codec(source).parse(text)
        modes = sorted(iface.switchport_mode for iface in parsed.interfaces if iface.switchport_mode)
        assert modes == ["access", "trunk"], (source, says, modes)
        # (AOS-CX: `vlan trunk native 1` makes VLAN 1 a VLAN of the tree too.)
        assert set(DECLARED) <= {vlan.id for vlan in parsed.vlans} <= {1, *DECLARED}, (source, says)
        trunk = next(iface for iface in parsed.interfaces if iface.switchport_mode == "trunk")
        listed = set(trunk.trunk_allowed_vlans)
        means = {ALL: EVERY_ID, NONE: set(), ONLY_UNTAGGED: {999}}[_means(source, says)]
        assert listed == means, (source, says, len(listed))
        assert trunk.trunk_native_vlan == _native_meant(source, says), (source, says)


def test_the_statements_reach_both_meanings() -> None:
    """Every source codec is among the statements, and the two meanings
    are each reached from a platform whose "nothing" is the other."""
    assert {source for source, _ in SOURCES} == set(NOTHING_MEANS)
    reached = {(NOTHING_MEANS[source], _means(source, says)) for source, says in SOURCES}
    assert (ALL, NONE) in reached and (ALL, ALL) in reached and (NONE, NONE) in reached and (NONE, ALL) in reached


_OWN_WORDS = {
    "cisco_iosxe_cli": _ALLOWED, "arista_eos": _ALLOWED, "cisco_nxos": _ALLOWED, "dell_os10": _ALLOWED,
    "aruba_aoscx": "vlan trunk allowed", "juniper_junos": "vlan members",
}


@pytest.mark.parametrize("source,says", sorted(SOURCES))
def test_the_same_vendor_text_is_as_stated(source: str, says: str) -> None:
    """A trunk that states no list comes back stating none (the device
    prints no line for its default), and `none` comes back as `none`."""
    job = _job(source, says, source)
    lines = [line.strip() for line in job.rendered.splitlines() if _OWN_WORDS[source] in line]
    # (Junos: the access port's own `vlan members users` is not the trunk's.)
    lines = [line for line in lines if not line.endswith("vlan members users")]
    means = _means(source, says)
    if source == "aruba_aoscx":
        # The one platform here that prints its default: a native line
        # alone is shown by the switch with `vlan trunk allowed all`.
        assert lines == ["vlan trunk allowed all"], (source, says, lines)
    elif means == NOTHING_MEANS[source]:
        assert lines == [], f"{source} ({says}): a trunk of its platform's own list came back with {lines}"
    elif means == ONLY_UNTAGGED:
        # OS10: no tagged VLAN, so no allowed line; the access line
        # states the one VLAN, and comes back as it went.
        assert lines == [] and "switchport access vlan 999" in _the_trunk(source, job.rendered), (source, says)
    elif means == NONE:
        assert lines == [f"{_ALLOWED} none"], (source, says, lines)
    else:
        assert source == "juniper_junos" and len(lines) == 1 and lines[0].endswith(" vlan members all"), (
            source, says, lines,
        )


def test_the_table_is_the_one_written_here() -> None:
    """Two places, on purpose: a correction to a platform's default is
    made in the code's table AND here, with the vendor's sentence."""
    assert TRUNK_THAT_STATES_NO_LIST == NOTHING_MEANS


# ---------------------------------------------------------------------------
# The two known gaps, measured
# ---------------------------------------------------------------------------


def test_what_is_not_told_all_is_as_pinned() -> None:
    measured = set()
    for target in sorted(WRITES_A_TRUNKS_VLANS):
        for source, says in sorted(SOURCES):
            if _means(source, says) != ALL or (target == "aruba_aoss" and source in AOSS_WRITES_NO_PORT_OF):
                continue
            if _says_in_text(target, _job(source, says, target).rendered) != ALL:
                measured.add(target)
    assert measured == CANNOT_BE_TOLD_ALL


def test_the_aoss_port_name_gap_is_as_pinned() -> None:
    measured = set()
    for source in sorted({source for source, _ in SOURCES}):
        # Every source has an access port in VLAN 10: `untagged <port>` at the least.
        if "tagged " not in _job(source, "nothing", "aruba_aoss").rendered:    # matches `untagged ` as well
            measured.add(source)
    assert measured == AOSS_WRITES_NO_PORT_OF


# ---------------------------------------------------------------------------
# Where a target cannot say it, the JOB says so too
# ---------------------------------------------------------------------------
#
# A line in the output is read by whoever reads the output.  A job that
# says `completed` is read by everyone else, and is clicked through.
# Each gap above is therefore held to the job as well, on the path every
# plan endpoint takes (`run_translation` -> `run_plan_with_checked_names`):
# the job is `partial`, and says each trunk as data -- the review line
# restated as a warning of the job, or the port's name among
# `unresolved_ports`.  The checks read the output's text and the job's
# fields, and are each handed the job with its defect.

#: The words that open the review line a target writes where it cannot
#: say what the source's trunk said, by target.
_CANNOT_SAY = {
    "dell_os10": "! review: the source trunk allows every VLAN;",
    "aruba_aoscx": "! review: the source trunk allows no VLAN",
}


def _cells_a_target_cannot_say() -> list[tuple[str, str, str]]:
    """(source, says, target) of every cell above that a target cannot
    write as the source said it."""
    cells = [(source, says, "dell_os10") for source, says in SOURCES if _means(source, says) == ALL]
    cells += [(source, says, "aruba_aoscx") for source, says in SOURCES if _means(source, says) == NONE]
    cells += [(source, says, "aruba_aoss") for source, says in SOURCES if source in AOSS_WRITES_NO_PORT_OF]
    return sorted(cells)


def _checked_job(source: str, says: str, target: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), SOURCES[(source, says)], port_rename_map={},
    )


def _unsaid(job, source: str, says: str, target: str) -> list[str]:
    """What *job* leaves unsaid of a trunk its target cannot write, as
    complaints; ``[]`` when it says all of it."""
    problems: list[str] = []
    if job.status.value == "completed":
        problems.append("the job says completed")
    if target in _CANNOT_SAY:
        stanzas = [
            stanza for stanza in _stanzas(job.rendered)
            if any(line.startswith(_CANNOT_SAY[target]) for line in stanza)
        ]
        if len(stanzas) != 1:
            return [*problems, f"{len(stanzas)} stanzas hold the review line"]
        (stanza,) = stanzas
        words = next(line for line in stanza if line.startswith(_CANNOT_SAY[target])).removeprefix("! review: ")
        if f"Review: {stanza[0]} -- {words}." not in job.warnings:
            problems.append(f"no warning of the job restates the review line of {stanza[0]}")
        return problems
    # AOS-S: each port of the source that no line of the output names
    # is a name the job lists.
    ports = [i.name for i in get_codec(source).parse(SOURCES[(source, says)]).interfaces if i.switchport_mode]
    written = re.findall(r"\S+", job.rendered)
    for port in ports:
        if port not in written and port not in (job.unresolved_ports or []):
            problems.append(f"{port} is on no line of the output and the job does not list it")
    return problems


@pytest.mark.parametrize("source,says,target", _cells_a_target_cannot_say())
def test_the_job_says_what_a_target_cannot(source: str, says: str, target: str) -> None:
    assert _unsaid(_checked_job(source, says, target), source, says, target) == []


@pytest.mark.parametrize(
    "source,says,target",
    [("cisco_iosxe_cli", "nothing", "dell_os10"), ("cisco_nxos", "none", "aruba_aoscx"),
     ("cisco_nxos", "all", "aruba_aoss"), ("dell_os10", "nothing", "aruba_aoss")],
)
def test_each_check_fails_on_the_defect(source: str, says: str, target: str) -> None:
    """The job as it would be with nothing said: no warning of the line,
    no name listed, and `completed`."""
    job = _checked_job(source, says, target)
    defect = SimpleNamespace(
        rendered=job.rendered,
        warnings=[w for w in job.warnings if not w.startswith("Review: ")],
        unresolved_ports=[],
        status=SimpleNamespace(value="completed"),
    )
    problems = _unsaid(defect, source, says, target)
    assert "the job says completed" in problems
    if target in _CANNOT_SAY:
        assert any(p.startswith("no warning of the job restates") for p in problems), problems
    else:
        assert any("the job does not list it" in p for p in problems), problems


def test_the_cells_are_the_gaps() -> None:
    """Each kind of cell is there, so a change to the tables above that
    emptied one kind is seen here."""
    assert {target for _, _, target in _cells_a_target_cannot_say()} == {"dell_os10", "aruba_aoscx", "aruba_aoss"}


# ---------------------------------------------------------------------------
# Where a target cannot say it, the output says so
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("source,says", sorted(key for key in SOURCES if _means(*key) == ALL))
def test_os10_says_so_beside_every_vlan(source: str, says: str) -> None:
    """OS10 cannot be told "every VLAN".  The range it is given is
    written under a line that tells the operator why it will not do.
    It is every id but the trunk's untagged VLAN, which stands on the
    access line: no VLAN is on both.  (It has one where the source
    states one, or has VLAN 1 by its platform's default -- a trunk of
    every VLAN holds VLAN 1.  A Junos trunk of every VLAN has none.)"""
    trunk = _the_trunk("dell_os10", _job(source, says, "dell_os10").rendered)
    (at,) = [n for n, line in enumerate(trunk) if line.startswith(_ALLOWED + " ")]
    untagged = _untagged_stated("dell_os10", trunk)
    assert untagged == _native_meant(source, says), trunk
    assert _ids(trunk[at].removeprefix(_ALLOWED + " ")) == EVERY_ID - {untagged}, trunk[at][:60]
    review = trunk[at - 1]
    assert review.startswith("! review: "), trunk
    for words in ("allows every VLAN", "no word", "4093", "must exist"):
        assert words in review, (words, review)


#: The review line above an OS10 trunk's ``no switchport access vlan``
#: where the tree gives the trunk no native VLAN, whole, as it is typed
#: here: with neither line the trunk would be an untagged member of
#: the switch's default VLAN, and Dell's pages disagree on what the
#: line leaves it with.  ``{vlan_1}`` is the clause for an allowed line
#: that holds VLAN 1.
_NO_UNTAGGED_ON_OS10 = (
    "! review: no untagged VLAN is stated for this trunk; an OS10 trunk with neither an access line nor the next "
    "line is an untagged member of the switch's default VLAN, and Dell's pages disagree on whether the next line "
    "leaves it with no untagged VLAN or with VLAN 1{vlan_1} -- check what this port is to carry untagged"
)


def _no_untagged_on_os10(stanza: list[str]) -> str:
    """:data:`_NO_UNTAGGED_ON_OS10` for *stanza*'s allowed line."""
    holds_1 = any(1 in _ids(line.removeprefix(_ALLOWED + " ")) for line in stanza if line.startswith(_ALLOWED + " "))
    return _NO_UNTAGGED_ON_OS10.format(
        vlan_1="; no Dell page shows VLAN 1 on an OS10 trunk's allowed line" if holds_1 else "",
    )


@pytest.mark.parametrize("source,says", sorted(key for key in SOURCES if _means(*key) != ALL))
def test_os10_says_nothing_of_the_rest(source: str, says: str) -> None:
    """...but for two things.  A native VLAN beside a list that leaves
    it out is, in the tree, stated and not carried: OS10 is not
    written it as an access VLAN, which its trunk carries untagged,
    and the line that takes the access VLAN back stands under a line
    that says why -- the whole of it, as it is typed here.  And a
    trunk with no native VLAN, which carries none untagged, is written
    the same line under a line of its own: with neither line OS10
    makes it an untagged member of its switch's default VLAN."""
    trunk = _the_trunk("dell_os10", _job(source, says, "dell_os10").rendered)
    reviews = [n for n, line in enumerate(trunk) if "review" in line]
    if _means(source, says) == NONE and _native(says):
        (at,) = reviews
        assert trunk[at] == (
            "! review: native VLAN 999 is stated for this trunk and its allowed list leaves it out, so no "
            "untagged VLAN is written for this port; Dell's pages disagree on whether the next line leaves an "
            "OS10 trunk with no untagged VLAN or with VLAN 1 -- check what this port is to carry untagged"
        ), trunk
        assert trunk[at + 1] == "no switchport access vlan", trunk
        assert _untagged_stated("dell_os10", trunk) is None, trunk
    elif _native_meant(source, says) is None:
        (at,) = reviews
        assert trunk[at] == _no_untagged_on_os10(trunk), trunk
        assert trunk[at - 1:at + 2] == ["switchport mode trunk", trunk[at], "no switchport access vlan"], trunk
    else:
        assert not reviews, trunk


@pytest.mark.parametrize("source,says", sorted(key for key in SOURCES if _means(*key) == NONE))
def test_aoscx_says_so_for_no_vlan(source: str, says: str) -> None:
    """AOS-CX has no form for a trunk that allows no VLAN: a native line
    alone is every VLAN there.  Neither `vlan trunk` line is written,
    and a line in the stanza says what the source said."""
    rendered = _job(source, says, "aruba_aoscx").rendered
    stanza = next(
        stanza for stanza in _stanzas(rendered)
        if "no routing" in stanza and not any(line.startswith("vlan access") for line in stanza)
    )
    assert not [line for line in stanza if line.startswith("vlan trunk")], stanza
    review = [line for line in stanza if line.startswith("! review: ")]
    assert len(review) == 1, stanza
    assert "the source trunk allows no VLAN" in review[0] and "AOS-CX has no form" in review[0], review
    assert ("(native VLAN 999)" in review[0]) is (_native(says) == 999), review
    # Indented, so that it is a line of the stanza and not the end of it.
    written = next(line for line in rendered.splitlines() if "! review: the source trunk" in line)
    assert written.startswith("    !"), written


def test_aoscx_says_nothing_of_the_rest() -> None:
    for source, says in sorted(SOURCES):
        if _means(source, says) != NONE:
            assert "review: the source trunk" not in _job(source, says, "aruba_aoscx").rendered, (source, says)


# ---------------------------------------------------------------------------
# The readers are handed each form, and have to tell them apart
# ---------------------------------------------------------------------------

_SPELLED = ",".join(str(vid) for vid in range(1, 4095))


def _stanza(*lines: str) -> str:
    return "\n".join(["interface X", *(f" {line}" for line in lines), "!", ""])


@pytest.mark.parametrize("target,rendered,says", [
    ("cisco_iosxe_cli", _stanza("switchport mode trunk"), ALL),
    ("cisco_iosxe_cli", _stanza("switchport mode trunk", _NATIVE), ALL),
    ("cisco_iosxe_cli", _stanza("switchport mode trunk", f"{_ALLOWED} none"), NONE),
    ("cisco_iosxe_cli", _stanza("switchport mode trunk", f"{_ALLOWED} {_SPELLED}"), _IDS_SPELLED_OUT),
    ("cisco_nxos", _stanza("switchport mode trunk", f"{_ALLOWED} 1-4094"), _IDS_SPELLED_OUT),
    ("arista_eos", _stanza("switchport mode trunk", f"{_ALLOWED} all"), _THE_WORD_ALL),
    ("arista_eos", _stanza("switchport mode trunk", f"{_ALLOWED} 10,999"), _SOME),
    ("arista_eos", _stanza("switchport mode trunk", _NATIVE, f"{_ALLOWED} 999"), ONLY_UNTAGGED),
    ("arista_eos", _stanza("switchport mode trunk", _NATIVE, f"{_ALLOWED} 10,999"), _SOME),
    ("cisco_nxos", _stanza("switchport mode trunk", _NATIVE, f"{_ALLOWED} 100"), _SOME),
    ("dell_os10", _stanza("switchport mode trunk"), NONE),
    ("dell_os10", _stanza("switchport mode trunk", "switchport access vlan 999"), ONLY_UNTAGGED),
    ("dell_os10", _stanza("switchport mode trunk", "switchport access vlan 999", "no switchport access vlan"), NONE),
    ("dell_os10", _stanza("switchport mode trunk", "switchport access vlan 999", f"{_ALLOWED} 10,100"), ALL),
    ("dell_os10", _stanza("switchport mode trunk", f"{_ALLOWED} 1-4094"), _IDS_OS10_HAS_NOT),
    ("dell_os10", _stanza("switchport mode trunk", f"{_ALLOWED} 10,100,999"), ALL),
    ("dell_os10", _stanza("switchport mode trunk", f"{_ALLOWED} 10"), _SOME),
    ("aruba_aoscx", _stanza("no routing"), NONE),
    ("aruba_aoscx", _stanza("no routing", "vlan trunk native 999"), ALL),
    ("aruba_aoscx", _stanza("no routing", "vlan trunk native 1", "vlan trunk allowed all"), ALL),
    ("aruba_aoscx", _stanza("no routing", "vlan trunk allowed 1-4094"), _IDS_SPELLED_OUT),
    ("aruba_aoscx", _stanza("no routing", "vlan trunk allowed 10"), _SOME),
    ("aruba_aoscx", _stanza("no routing", "vlan trunk native 999", "vlan trunk allowed 999"), ONLY_UNTAGGED),
    ("aruba_aoscx", _stanza("no routing", "vlan trunk native 999", "vlan trunk allowed 100"), _SOME),
    ("juniper_junos", "set interfaces a unit 0 family ethernet-switching interface-mode trunk\n", NONE),
    ("juniper_junos", "set interfaces a unit 0 family ethernet-switching interface-mode trunk\n"
                      "set interfaces a unit 0 family ethernet-switching vlan members all\n", ALL),
    ("juniper_junos", "set interfaces a unit 0 family ethernet-switching interface-mode trunk\n"
                      "set interfaces a unit 0 family ethernet-switching vlan members 1-4094\n", _SOME),
    ("juniper_junos", "set vlans mgmt vlan-id 999\n"
                      "set interfaces a unit 0 family ethernet-switching interface-mode trunk\n"
                      "set interfaces a unit 0 family ethernet-switching vlan members mgmt\n"
                      "set interfaces a native-vlan-id 999\n", ONLY_UNTAGGED),
    ("juniper_junos", "set vlans mgmt vlan-id 999\n"
                      "set interfaces a unit 0 family ethernet-switching interface-mode trunk\n"
                      "set interfaces a unit 0 family ethernet-switching vlan members mgmt\n", _SOME),
    ("aruba_aoss", "vlan 10\n   untagged 2\n   exit\nvlan 100\n   exit\n", NONE),
    # The trunk is port 1: tagged in two VLANs and untagged in the third,
    ("aruba_aoss", "vlan 10\n   untagged 2\n   tagged 1\n   exit\nvlan 100\n   tagged 1\n   exit\n"
                   "vlan 999\n   untagged 1\n   exit\n", ALL),
    # ... which another port's `untagged` does not make it.
    ("aruba_aoss", "vlan 10\n   untagged 2\n   tagged 1\n   exit\nvlan 100\n   tagged 1\n   exit\n"
                   "vlan 999\n   untagged 2-3\n   exit\n", _SOME),
    ("aruba_aoss", "".join(f"vlan {vid}\n   tagged 1\n   exit\n" for vid in DECLARED), ALL),
    ("aruba_aoss", "vlan 10\n   tagged 1\n   exit\nvlan 100\n   exit\n", _SOME),
])
def test_the_readers_tell_the_forms_apart(target: str, rendered: str, says: str) -> None:
    assert _says_in_text(target, rendered) == says


# ---------------------------------------------------------------------------
# A list stated on a port that is not a trunk (IOS-XE keeps one)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("stated,kept", [("all", "all"), ("1-4094", "all"), ("10,999", "10,999"), ("none", None)])
def test_a_list_on_a_port_that_is_no_trunk(stated: str, kept: str | None) -> None:
    """IOS-XE keeps an allowed list on an access port for the day its
    mode is flipped, and a list that names VLANs comes back as it
    was.  There the word for every id is written: no line would be no
    statement at all.

    KNOWN LIMITATION, pinned by the last case: `none` does NOT come
    back.  On an access port, or one in no mode, the tree has one
    value, an empty list, for `none` and for no list at all, and no
    line is written for it (`test_none_on_a_port_in_no_mode_is_lost`).
    A port that negotiates a trunk keeps it
    (`test_a_port_that_negotiates_keeps_what_it_carries`)."""
    text = _iosxe().replace(
        " switchport access vlan 10\n", f" switchport access vlan 10\n {_ALLOWED} {stated}\n", 1,
    )
    codec = get_codec("cisco_iosxe_cli")
    rendered = codec.render(codec.parse(text))
    access = next(stanza for stanza in _stanzas(rendered) if "switchport mode access" in stanza)
    assert [line for line in access if line.startswith(_ALLOWED)] == ([f"{_ALLOWED} {kept}"] if kept else [])


def _one_port(*lines: str) -> str:
    """An IOS-XE config of VLANs 10 and 20 and one port of *lines*."""
    return "\n".join([
        "hostname sw1", "!", "vlan 10", " name users", "!", "vlan 20", " name voice", "!",
        "interface GigabitEthernet1/0/1", " switchport", *(f" {line}" for line in lines), "!", "end", "",
    ])


#: The modes in which an IOS-XE port negotiates whether it is a trunk
#: (Cisco's `switchport mode` page for the Catalyst 9300), by hand.
_NEGOTIATES = ("dynamic auto", "dynamic desirable")

#: What an IOS-XE port that negotiates a trunk states -> what it
#: carries once it is a trunk, and the allowed line IOS-XE prints for
#: it, by hand.  Such a port's list is a trunk's: no line is every
#: VLAN, the platform's default (the line Catalyst prints for neither).
_A_PORT_THAT_NEGOTIATES: dict[str | None, tuple[str, str | None]] = {
    "none": ("none", f"{_ALLOWED} none"),
    None: ("all", None),
    "all": ("all", None),
    "1-4094": ("all", None),
    "10,20": ("10,20", f"{_ALLOWED} 10,20"),
}


def _carried(allowed: list[int]) -> str:
    """What a list the tree holds says, in the words of the table."""
    if not allowed:
        return "none"
    if is_every_vlan(allowed):
        return "all"
    return ",".join(str(vid) for vid in allowed)


@pytest.mark.parametrize("stated", sorted(_A_PORT_THAT_NEGOTIATES, key=str))
@pytest.mark.parametrize("mode", _NEGOTIATES)
def test_a_port_that_negotiates_keeps_what_it_carries(mode: str, stated: str | None) -> None:
    """A port that negotiates whether it is a trunk carries its list
    once it is one, so its list means what a trunk's means.  Up to
    0.8.1 its `none` was read as no list at all -- every VLAN, the
    day it negotiated a trunk -- and was written as no line, onto
    IOS-XE as well."""
    carried, line = _A_PORT_THAT_NEGOTIATES[stated]
    lines = [f"switchport mode {mode}"] + ([f"{_ALLOWED} {stated}"] if stated else [])
    codec = get_codec("cisco_iosxe_cli")
    parsed = codec.parse(_one_port(*lines))
    (port,) = parsed.interfaces
    assert (port.switchport_mode, _carried(port.trunk_allowed_vlans)) == (mode, carried)
    rendered = codec.render(parsed)
    (stanza,) = [stanza for stanza in _stanzas(rendered) if stanza[0] == "interface GigabitEthernet1/0/1"]
    assert f"switchport mode {mode}" in stanza
    assert [entry for entry in stanza if entry.startswith(_ALLOWED)] == ([line] if line else [])
    (again,) = codec.parse(rendered).interfaces
    assert (again.switchport_mode, _carried(again.trunk_allowed_vlans)) == (mode, carried)


#: The targets that write a port that negotiates in no mode and keep
#: its trunk lines, in their grammar: on both a port in no mode is an
#: access port, which keeps a trunk line without acting on it, and a
#: trunk with no allowed line carries every VLAN.
_KEEP_THE_LINES = {"cisco_nxos": "Ethernet1/0/1", "arista_eos": "Ethernet1"}


@pytest.mark.parametrize("stated", sorted(_A_PORT_THAT_NEGOTIATES, key=str))
@pytest.mark.parametrize("target", sorted(_KEEP_THE_LINES))
def test_what_it_carries_is_kept_where_its_mode_is_not(target: str, stated: str | None) -> None:
    """NX-OS and EOS have no mode that negotiates: the port is written
    in no mode under a review line, and its list as a trunk's, so that
    `none` is still no VLAN should the port be made a trunk."""
    _carried_words, line = _A_PORT_THAT_NEGOTIATES[stated]
    lines = ["switchport mode dynamic desirable"] + ([f"{_ALLOWED} {stated}"] if stated else [])
    job = run_plan_with_overrides(
        get_codec("cisco_iosxe_cli"), get_codec(target), _one_port(*lines), port_rename_map={}, force=True,
    )
    (stanza,) = [
        stanza for stanza in _stanzas(job.rendered)
        if stanza[0] == f"interface {_KEEP_THE_LINES[target]}"
    ]
    assert [entry for entry in stanza if entry.startswith(_ALLOWED)] == ([line] if line else []), stanza
    assert not [entry for entry in stanza if entry.startswith("switchport mode")], stanza


@pytest.mark.parametrize("mode", _NEGOTIATES)
def test_a_drop_that_empties_it_is_said(mode: str) -> None:
    """A VLAN drop that empties the list of a port that negotiates a
    trunk leaves it `none`, and the job says so, as it does for a
    trunk.  Up to 0.8.1 the list was then no line at all."""
    text = _one_port(f"switchport mode {mode}", f"{_ALLOWED} 10")
    job = run_plan_with_overrides(
        get_codec("cisco_iosxe_cli"), get_codec("cisco_iosxe_cli"), text,
        port_rename_map={}, vlan_rename_map={10: None}, force=True,
    )
    (stanza,) = [stanza for stanza in _stanzas(job.rendered) if stanza[0] == "interface GigabitEthernet1/0/1"]
    assert f"{_ALLOWED} none" in stanza, stanza
    said = [str(text) for text in job.warnings if "now allows no VLAN" in str(text)]
    assert said == [
        "vlan_rename: interface 'GigabitEthernet1/0/1' negotiates a trunk that allowed only "
        "VLAN 10 which was dropped — the trunk now allows no VLAN",
    ], job.warnings


def test_none_on_a_port_in_no_mode_is_lost() -> None:
    """KNOWN LIMITATION, pinned, and in the CHANGELOG.  `switchport
    trunk allowed vlan none` on a port that states no mode is
    dropped, same vendor included: the tree has one value, an empty
    list, for `none` and for no list at all on a port that is neither
    a trunk nor a port that negotiates one, and the parser cannot hold
    a mode the text does not state (a Catalyst port in no mode is in
    `dynamic auto`; a router's is routed).  The change that keeps it
    fails here."""
    codec = get_codec("cisco_iosxe_cli")
    parsed = codec.parse(_one_port(f"{_ALLOWED} none"))
    assert [(iface.switchport_mode, iface.trunk_allowed_vlans) for iface in parsed.interfaces] == [(None, [])]
    assert _ALLOWED not in codec.render(parsed)


# ---------------------------------------------------------------------------
# A stanza met twice
# ---------------------------------------------------------------------------
#
# A config can hold the stanza of one interface more than once, and the
# device applies every line under the name to ONE interface.  Whether
# an interface states an allowed list is a fact about the interface.
# Four parsers make a record a stanza, and resolved "no allowed line"
# a stanza: a trunk of VLAN 10 whose stanza was met again with only
# its mode line came out with a second record of every VLAN (from
# OS10: of none), and `add` in a second stanza was added to the
# platform's list and not to the interface's.

_MODE = "switchport mode trunk"
_WRITERS = {
    "cisco_iosxe_cli": _iosxe, "arista_eos": _eos, "cisco_nxos": _nxos,
    "dell_os10": _os10, "aruba_aoscx": _aoscx, "juniper_junos": _junos,
}

#: The header of each source's trunk, the indent of its lines, and
#: what closes its stanza.
_TRUNK_STANZA = {
    "cisco_iosxe_cli": ("interface GigabitEthernet1/0/1", " ", ("!",)),
    "arista_eos": ("interface Ethernet1", "   ", ("!",)),
    "cisco_nxos": ("interface Ethernet1/1", "  ", ("",)),
    "dell_os10": ("interface ethernet1/1/1", " ", ("!",)),
    "aruba_aoscx": ("interface 1/1/1", "    ", ()),
}


def _met_again(source: str, text: str, *lines: str) -> str:
    """*text* with the stanza of its trunk met a second time, holding
    *lines*.  (Junos has no stanzas: the lines are stated again.)"""
    if source == "juniper_junos":
        return text + "".join(f"set interfaces ge-0/0/1 {line}\n" for line in lines)
    header, indent, close = _TRUNK_STANZA[source]
    again = "\n".join([header, *(indent + line for line in lines), *close]) + "\n"
    if text.endswith("end\n"):
        return text.removesuffix("end\n") + again + "end\n"
    return text + again


_CISCO_TWICE: dict[str, tuple[tuple[str, ...], tuple[str, ...], set[int]]] = {
    "its list, then the mode line again": ((f"{_ALLOWED} 10",), (_MODE,), {10}),
    "its list, then an add": ((f"{_ALLOWED} 10",), (f"{_ALLOWED} add 100",), {10, 100}),
    "the mode line, then its list": ((), (f"{_ALLOWED} 10",), {10}),
}

#: Two stanzas that each state a list outright.  On IOS-XE, NX-OS and
#: EOS an outright `switchport trunk allowed vlan` line replaces the
#: list (`add` and `remove` change it), so the trunk carries the
#: second.  Up to 0.8.1 the IOS-XE and NX-OS parsers, which make a
#: record of each stanza, gave each record the list as it stood when
#: its stanza ended: the first record carried VLAN 10, and a target
#: whose lines add up (Junos `vlan members`, AOS-S `tagged`) carried
#: both.  (EOS keeps one record a name, and read it so already.)
#: OS10 is not asked: no Dell page this test can quote says whether
#: its outright line replaces the list or adds to it.
_OUTRIGHT_TWICE: tuple[tuple[str, ...], tuple[str, ...], set[int]] = (
    (f"{_ALLOWED} 10",), (f"{_ALLOWED} 100",), {100},
)
_REPLACES_THE_LIST = ("cisco_iosxe_cli", "arista_eos", "cisco_nxos")

#: (source codec, what its two stanzas hold) -> (the trunk's lines in
#: the first, in the second, the declared VLANs the device then has on
#: the trunk).  Every one of the six parsers of the table is here: the
#: four that make a record a stanza, and the two that keep one record
#: a name and read these as the device does already.
TWICE: dict[tuple[str, str], tuple[tuple[str, ...], tuple[str, ...], set[int]]] = {
    **{
        (source, title): case
        for source in ("cisco_iosxe_cli", "arista_eos", "cisco_nxos", "dell_os10")
        for title, case in _CISCO_TWICE.items()
    },
    **{(source, "its list, then another list"): _OUTRIGHT_TWICE for source in _REPLACES_THE_LIST},
    ("aruba_aoscx", "its list, then the native line again"): (
        ("vlan trunk native 1", "vlan trunk allowed 10"), ("vlan trunk native 1",), {10},
    ),
    ("aruba_aoscx", "the native line, then its list"): (
        ("vlan trunk native 1",), ("vlan trunk allowed 10",), {10},
    ),
    ("juniper_junos", "its members, then the mode line again"): (
        ("unit 0 family ethernet-switching vlan members users",),
        ("unit 0 family ethernet-switching interface-mode trunk",), {10},
    ),
}


#: A stanza met twice is still two records for everything but the
#: allowed list.  In "its list, then an add" the interface says
#: `switchport mode trunk` in its first stanza and `add 100` in a
#: second that states no mode.  Up to 0.8.1 the second record was of
#: no mode on IOS-XE -- and on NX-OS a trunk only by the inference
#: the next section takes out -- and VLAN 100 was carried on no target
#: that writes a list for a trunk alone (AOS-CX, AOS-S, NX-OS, OS10).
#: A stanza of trunk lines and no mode, of an interface whose mode
#: stated last is trunk, is now a record of that trunk
#: (`TrunksByName`), and VLAN 100 is carried on every target below.


def _twice(source: str, title: str) -> str:
    first, second, _carried = TWICE[(source, title)]
    return _met_again(source, _WRITERS[source](*first), *second)


def test_twice_asks_each_parser_of_the_table() -> None:
    assert {source for source, _ in TWICE} == set(TRUNK_THAT_STATES_NO_LIST)


@pytest.mark.parametrize("source,title", sorted(TWICE))
def test_a_stanza_met_twice_is_one_interface(source: str, title: str) -> None:
    """No record of the interface holds a VLAN its interface does not
    carry, and between them they hold the ones it does."""
    carried = TWICE[(source, title)][2]
    parsed = get_codec(source).parse(_twice(source, title))
    records = [iface for iface in parsed.interfaces if iface.switchport_mode != "access"]
    lists = [set(iface.trunk_allowed_vlans) for iface in records if iface.switchport_mode == "trunk"]
    assert lists, (source, title)
    for listed in lists:
        assert listed and listed <= carried, f"{source} ({title}): a record of {len(listed)} VLANs"
    assert set().union(*(set(iface.trunk_allowed_vlans) for iface in records)) == carried, (source, title)


def _each_trunk_says(target: str, rendered: str) -> list[str]:
    """What each trunk stanza of an output says, as text: an interface
    whose stanza was met twice is written twice by some targets."""
    if target in ("arista_eos", "cisco_iosxe_cli", "cisco_nxos", "dell_os10"):
        trunks = [stanza for stanza in _stanzas(rendered) if _MODE in stanza]
        return [_switchport_says(target, stanza) for stanza in trunks]
    if target == "aruba_aoscx":
        return [_aoscx_says(stanza) for stanza in _aoscx_trunks(rendered)]
    return [_says_in_text(target, rendered)]


@pytest.mark.parametrize("target", sorted(WRITES_A_TRUNKS_VLANS))
@pytest.mark.parametrize("source,title", sorted(TWICE))
def test_a_stanza_met_twice_on_each_target(source: str, title: str, target: str) -> None:
    if target == "aruba_aoss" and source in AOSS_WRITES_NO_PORT_OF:
        return                      # the pinned gap above
    carried = TWICE[(source, title)][2]
    job = run_plan_with_overrides(
        get_codec(source), get_codec(target), _twice(source, title), port_rename_map={}, force=True,
    )
    assert job.rendered, (source, title, target, job.status)
    # 1. As text: every trunk stanza of the output states a list, and
    # none of them says every VLAN, or none.
    said = _each_trunk_says(target, job.rendered)
    assert said and set(said) == {_SOME}, f"{source} ({title}) to {target}: its trunk stanzas say {said}"
    # 2. With the target's parser: the VLANs the device has on the
    # trunk, and the access port in VLAN 10 beside it.
    parsed = get_codec(target).parse(job.rendered)
    for vid in DECLARED:
        assert len(_ports_in(parsed, vid)) == (vid in carried) + (vid == 10), (
            f"{source} ({title}) to {target}: VLAN {vid} is on {sorted(_ports_in(parsed, vid))}"
        )


def test_a_stanza_that_is_no_trunk_has_none() -> None:
    """What the interface states goes to the records that are TRUNKS.
    A second stanza that states no mode and no list (a description
    added later, say) is a record with no mode, and is given no list
    in the tree: an access stanza of the same name would otherwise
    come back with an allowed line its text never had.  (A stanza
    that is no trunk keeps a list it states itself, as IOS-XE does:
    `test_a_list_on_a_port_that_is_no_trunk`.)"""
    for second, mode in (("description uplink", None), ("switchport mode access", "access")):
        text = _met_again("cisco_iosxe_cli", _iosxe(f"{_ALLOWED} 10"), second)
        parsed = get_codec("cisco_iosxe_cli").parse(text)
        records = [iface for iface in parsed.interfaces if iface.name == "GigabitEthernet1/0/1"]
        assert [(iface.switchport_mode, iface.trunk_allowed_vlans) for iface in records] == [
            ("trunk", [10]), (mode, []),
        ], second


def test_each_record_has_a_list_of_its_own() -> None:
    """Two records of one interface are not handed one list object: a
    pass that edits one in place would edit both.  The second stanza
    states a description as well, so the two records differ and both
    are kept: two records equal in every field are one entry stated
    twice, which the parse makes one (`_stated_twice`), and the hazard
    is the records that stay two."""
    first_lines, _second, _carried = TWICE[("cisco_nxos", "its list, then the mode line again")]
    text = _met_again("cisco_nxos", _WRITERS["cisco_nxos"](*first_lines), _MODE, "description again")
    parsed = get_codec("cisco_nxos").parse(text)
    first, second = (iface for iface in parsed.interfaces if iface.switchport_mode == "trunk")
    assert first.trunk_allowed_vlans == second.trunk_allowed_vlans == [10]
    assert first.trunk_allowed_vlans is not second.trunk_allowed_vlans


#: Two port-channels written with a space before the number, as an
#: operator types them.  The IOS-XE and NX-OS parsers each read both
#: headers as one name, the type (`Port-channel`, `port-channel`: the
#: name was the header's first word), until they read a type and its
#: number written apart as the one name they are.  It is kept here
#: because, read as one name or as two, they are two interfaces and
#: what one states is not the other's.
_TWO_PORTS_ONE_NAME = {
    "cisco_iosxe_cli": ("interface Port-channel {n}", " ", ("!",)),
    "cisco_nxos": ("interface port-channel {n}", "  ", ("",)),
}

#: The names each parser reads the two headers as.
_READ_AS = {
    "cisco_iosxe_cli": ["Port-channel1", "Port-channel2"],
    "cisco_nxos": ["port-channel1", "port-channel2"],
}


def _two_port_channels(source: str, first: tuple[str, ...], second: tuple[str, ...]) -> str:
    header, indent, close = _TWO_PORTS_ONE_NAME[source]
    text = _WRITERS[source]().replace(_TRUNK_STANZA[source][1] + _MODE + "\n", "", 1)   # no other trunk
    for number, lines in ((1, first), (2, second)):
        stanza = "\n".join([header.format(n=number), *(indent + line for line in lines), *close]) + "\n"
        text = text.removesuffix("end\n") + stanza + ("end\n" if text.endswith("end\n") else "")
    return text


@pytest.mark.parametrize("source", sorted(_TWO_PORTS_ONE_NAME))
def test_two_ports_read_as_one_name_are_two(source: str) -> None:
    """The first states its list; the second states the mode alone,
    then an `add`, then a `remove`.  Each is read against the second
    port's OWN list -- every VLAN, the platform's -- and not the
    first port's."""
    for second, listed in (
        ((_MODE,), EVERY_ID),
        ((_MODE, f"{_ALLOWED} add 100"), EVERY_ID),
        ((_MODE, f"{_ALLOWED} remove 100"), EVERY_ID - {100}),
    ):
        parsed = get_codec(source).parse(_two_port_channels(source, (_MODE, f"{_ALLOWED} 10"), second))
        trunks = _trunks(parsed)
        # Pinned, so that a parser that comes to read the headers
        # another way says so here.  (IOS-XE and NX-OS read one name,
        # the type, and the line below stood on that; the lists were
        # the interfaces' own then as they are now.)
        assert [iface.name for iface in trunks] == _READ_AS[source], source
        assert [set(iface.trunk_allowed_vlans) for iface in trunks] == [{10}, listed], (source, second)


def test_the_key_of_a_header() -> None:
    key = TrunksByName.key
    assert key("interface Vlan 10") == key("interface vlan10") == key("interface  VLAN10 ")
    assert key("interface port-channel 1") != key("interface port-channel 2")
    assert key("interface GigabitEthernet1/0/1") != key("interface GigabitEthernet1/0/11")


# ---------------------------------------------------------------------------
# A trunk line and no mode line
# ---------------------------------------------------------------------------

#: The parsers of the Cisco trunk grammar.  An NX-OS or EOS port is an
#: access port until it is told otherwise, and an IOS-XE port is in
#: `dynamic auto`; each platform keeps a trunk line on a port that is
#: not a trunk, and does not act on it.  None of the three parsers
#: takes such a port for a trunk.  (The NX-OS and EOS parsers did, up
#: to 0.8.1: a port with a trunk line and no mode line was a trunk on
#: every target, and an EOS access port in VLAN 10 that had kept a
#: trunk line lost VLAN 10.)
_KEEPS_A_TRUNK_LINE = ("arista_eos", "cisco_iosxe_cli", "cisco_nxos")


def _no_mode_line(source: str, *trunk: str) -> str:
    """The source's text with *trunk* as its trunk's lines and the
    `switchport mode trunk` line that the writer puts first taken out."""
    text = _WRITERS[source](*trunk)
    mode = _TRUNK_STANZA[source][1] + _MODE + "\n"
    assert mode in text, source
    return text.replace(mode, "", 1)


def _trunks(parsed) -> list:
    return [iface for iface in parsed.interfaces if iface.switchport_mode == "trunk"]


def _the_port(source: str) -> str:
    """The name of the port the writers make the trunk of."""
    return _TRUNK_STANZA[source][0].split(None, 1)[1]


def _records(parsed, name: str) -> list:
    return [iface for iface in parsed.interfaces if iface.name == name]


def _a_trunk_in_text(target: str, rendered: str) -> bool:
    """Whether the TEXT of an output says some port is a trunk, in the
    target's grammar."""
    lines = [line.strip() for line in rendered.splitlines()]
    if target == "aruba_aoscx":
        return any(line.startswith("vlan trunk") for line in lines)
    if target == "juniper_junos":
        return any("interface-mode trunk" in line for line in lines)
    if target == "aruba_aoss":
        return any(line.startswith("tagged") for line in lines)
    return "switchport mode trunk" in lines


#: What the port's lines are -> (the list it keeps, the native VLAN it
#: keeps).  Neither is carried: the port is no trunk.
_KEPT: dict[str, tuple[tuple[str, ...], list[int], int | None]] = {
    "a native line": ((_NATIVE,), [], 999),
    "a list": ((f"{_ALLOWED} 10,100",), [10, 100], None),
    "a native line and a list": ((_NATIVE, f"{_ALLOWED} 10,100"), [10, 100], 999),
}


@pytest.mark.parametrize("title", sorted(_KEPT))
@pytest.mark.parametrize("source", _KEEPS_A_TRUNK_LINE)
def test_a_trunk_line_makes_no_trunk(source: str, title: str) -> None:
    """The record is no trunk and keeps what its lines state; and the
    codec's own output gives the lines back, as the platform keeps
    them."""
    lines, listed, native = _KEPT[title]
    codec = get_codec(source)
    parsed = codec.parse(_no_mode_line(source, *lines))
    assert not _trunks(parsed), (source, title)
    (port,) = _records(parsed, _the_port(source))
    assert (port.switchport_mode, port.trunk_allowed_vlans, port.trunk_native_vlan) == (None, listed, native)
    again = codec.parse(codec.render(parsed))
    (port,) = _records(again, _the_port(source))
    assert (port.switchport_mode, port.trunk_allowed_vlans, port.trunk_native_vlan) == (None, listed, native)


@pytest.mark.parametrize("target", sorted(WRITES_A_TRUNKS_VLANS))
@pytest.mark.parametrize("title", sorted(_KEPT))
@pytest.mark.parametrize("source", _KEEPS_A_TRUNK_LINE)
def test_a_trunk_line_carries_nothing_on_each_target(source: str, title: str, target: str) -> None:
    """On every target: no trunk, as text or with the target's parser;
    VLANs 100 and 999 on no port, and VLAN 10 on the access port
    beside it alone.  The three targets that keep such a line give it
    back, on the port the job says it went to."""
    if target == "aruba_aoss" and source in AOSS_WRITES_NO_PORT_OF:
        return                      # the pinned gap above
    lines, listed, native = _KEPT[title]
    job = run_plan_with_overrides(
        get_codec(source), get_codec(target), _no_mode_line(source, *lines), port_rename_map={}, force=True,
    )
    assert job.rendered, (source, title, target, job.status)
    assert not _a_trunk_in_text(target, job.rendered), f"{source} ({title}) to {target}: a trunk in the text"
    parsed = get_codec(target).parse(job.rendered)
    assert not _trunks(parsed), f"{source} ({title}) to {target}: a trunk in the tree"
    for vid in DECLARED:
        assert len(_ports_in(parsed, vid)) == (vid == 10), (
            f"{source} ({title}) to {target}: VLAN {vid} is on {sorted(_ports_in(parsed, vid))}"
        )
    if target in _KEEPS_A_TRUNK_LINE:
        name = job.port_renames.get(_the_port(source), _the_port(source))
        (port,) = _records(parsed, name)
        assert (port.trunk_allowed_vlans, port.trunk_native_vlan) == (listed, native), (source, title, target)


@pytest.mark.parametrize("source", _KEEPS_A_TRUNK_LINE)
def test_the_mode_line_may_come_second(source: str) -> None:
    """The mode line may come after the trunk line: the interface says
    it is a trunk, and its list is the platform's."""
    trunks = _trunks(get_codec(source).parse(_no_mode_line(source, _NATIVE, _MODE)))
    assert [set(iface.trunk_allowed_vlans) for iface in trunks] == [EVERY_ID], source


@pytest.mark.parametrize("source", _KEEPS_A_TRUNK_LINE)
def test_the_mode_line_in_another_stanza(source: str) -> None:
    """The trunk line in one stanza and the mode line in the next is
    one interface, which says it is a trunk.  IOS-XE and NX-OS make a
    record a stanza, and the record of the stanza that states no mode
    is that trunk as well: every record of the name is a trunk of the
    platform's list."""
    parsed = get_codec(source).parse(_met_again(source, _no_mode_line(source, _NATIVE), _MODE))
    records = _records(parsed, _the_port(source))
    assert records, source
    assert [(iface.switchport_mode, set(iface.trunk_allowed_vlans)) for iface in records] == (
        [("trunk", EVERY_ID)] * len(records)
    ), source


@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "cisco_nxos"])
def test_the_mode_stated_last_decides(source: str) -> None:
    """...where the mode stated LAST is trunk.  A trunk, then an `add`
    in a stanza of no mode, then `switchport mode access`: the device
    has an access port at the end, and the record of the `add` is
    made no trunk.  (The record of the first stanza is still a trunk,
    by its own mode line: a record a stanza, as before.)"""
    text = _met_again(source, _met_again(source, _WRITERS[source](f"{_ALLOWED} 10"), f"{_ALLOWED} add 100"),
                      "switchport mode access")
    records = _records(get_codec(source).parse(text), _the_port(source))
    assert [iface.switchport_mode for iface in records] == ["trunk", None, "access"], source


@pytest.mark.parametrize("source", ["arista_eos", "cisco_nxos"])
def test_an_access_port_that_keeps_a_trunk_line(source: str) -> None:
    """`switchport access vlan 10` and a trunk line left behind, with
    `switchport mode access` and without it: an access port in VLAN 10
    on every target, where it was a trunk of no VLAN up to 0.8.1."""
    for lines in (
        ("switchport access vlan 10", _NATIVE),
        ("switchport mode access", "switchport access vlan 10", _NATIVE),
        ("switchport access vlan 10", f"{_ALLOWED} 10,100"),
    ):
        text = _no_mode_line(source, *lines)
        (port,) = _records(get_codec(source).parse(text), _the_port(source))
        assert (port.switchport_mode, port.access_vlan) == ("access", 10), (source, lines)
        for target in sorted(WRITES_A_TRUNKS_VLANS):
            if target == "aruba_aoss" and source in AOSS_WRITES_NO_PORT_OF:
                continue            # the pinned gap above
            job = run_plan_with_overrides(
                get_codec(source), get_codec(target), text, port_rename_map={}, force=True,
            )
            parsed = get_codec(target).parse(job.rendered)
            assert not _a_trunk_in_text(target, job.rendered) and not _trunks(parsed), (source, lines, target)
            for vid in DECLARED:
                assert len(_ports_in(parsed, vid)) == 2 * (vid == 10), (
                    f"{source} {lines} to {target}: VLAN {vid} is on {sorted(_ports_in(parsed, vid))}"
                )


# ---------------------------------------------------------------------------
# An access line on a trunk
# ---------------------------------------------------------------------------

#: A trunk of VLAN 10 that keeps an access line for VLAN 100, with the
#: mode line first (as the writers put it and NX-OS prints it) and last
#: (as EOS prints it).
_ACCESS_ON_A_TRUNK = ("switchport access vlan 100", f"{_ALLOWED} 10")


def _access_on_a_trunk(source: str, mode_last: bool) -> str:
    if mode_last:
        return _no_mode_line(source, *_ACCESS_ON_A_TRUNK, _MODE)
    return _WRITERS[source](*_ACCESS_ON_A_TRUNK)


@pytest.mark.parametrize("mode_last", [False, True])
@pytest.mark.parametrize("source", _KEEPS_A_TRUNK_LINE)
def test_a_trunk_keeps_its_access_line(source: str, mode_last: bool) -> None:
    """The three platforms keep an access line on a trunk, and do not
    act on it.  The record is a trunk of VLAN 10 that keeps VLAN 100;
    on every target VLAN 100 is on no port, and VLAN 10 is on the trunk
    and the access port; the three that keep the line write it back
    under the trunk, and their parser reads it back on a trunk.  (Up to
    0.8.1 the EOS parser dropped the line where the mode line came
    after it, and the NX-OS and EOS renderers wrote none.)"""
    text = _access_on_a_trunk(source, mode_last)
    (port,) = _records(get_codec(source).parse(text), _the_port(source))
    assert (port.switchport_mode, port.access_vlan, port.trunk_allowed_vlans) == ("trunk", 100, [10]), source
    for target in sorted(WRITES_A_TRUNKS_VLANS):
        if target == "aruba_aoss" and source in AOSS_WRITES_NO_PORT_OF:
            continue                # the pinned gap above
        job = run_plan_with_overrides(get_codec(source), get_codec(target), text, port_rename_map={}, force=True)
        assert job.rendered, (source, target, job.status)
        parsed = get_codec(target).parse(job.rendered)
        for vid in DECLARED:
            assert len(_ports_in(parsed, vid)) == 2 * (vid == 10), (
                f"{source} to {target}: VLAN {vid} is on {sorted(_ports_in(parsed, vid))}"
            )
        if target in _KEEPS_A_TRUNK_LINE:
            assert "switchport access vlan 100" in _the_trunk(target, job.rendered), (source, target)
            name = job.port_renames.get(_the_port(source), _the_port(source))
            (port,) = _records(parsed, name)
            assert (port.switchport_mode, port.access_vlan) == ("trunk", 100), (source, target)


# ---------------------------------------------------------------------------
# Lists that are not every VLAN, and every VLAN in another order
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("listed", ["10,100", "10", "2-4094"])
def test_os10_says_nothing_above_some_list(listed: str) -> None:
    """The review line for every VLAN is for a trunk of every VLAN and
    for no other.  (`2-4094` names ids OS10 does not have as well, and
    VLANs the output does not declare: it is written as it always was,
    with no such line -- the older half of `CANNOT_BE_TOLD_ALL`, in
    Known limitations.)  None of these lists holds VLAN 1, so the
    IOS-XE trunk carries no VLAN untagged, and its one review line is
    the one above `no switchport access vlan`."""
    job = run_plan_with_overrides(
        get_codec("cisco_iosxe_cli"), get_codec("dell_os10"), _iosxe(f"{_ALLOWED} {listed}"),
        port_rename_map={}, force=True,
    )
    trunk = _the_trunk("dell_os10", job.rendered)
    assert [line for line in trunk if line.startswith(_ALLOWED)] == [f"{_ALLOWED} {listed}"], trunk
    assert [line for line in trunk if "review" in line] == [_no_untagged_on_os10(trunk)], trunk


def test_os10_first_line_add_on_each_target() -> None:
    """An OS10 trunk carries no tagged VLAN until a line names one, so
    `add 100` on its first allowed line is VLAN 100 and no more."""
    assert "dell_os10" in AOSS_WRITES_NO_PORT_OF
    for target in sorted(WRITES_A_TRUNKS_VLANS - {"aruba_aoss"}):
        job = run_plan_with_overrides(
            get_codec("dell_os10"), get_codec(target), _os10(f"{_ALLOWED} add 100"), port_rename_map={}, force=True,
        )
        assert _says_in_text(target, job.rendered) == _SOME, target
        parsed = get_codec(target).parse(job.rendered)
        assert len(_ports_in(parsed, 100)) == 1 and not _ports_in(parsed, 999), target


#: A port name each renderer writes switchport lines for.
_A_PORT = {
    "arista_eos": "Ethernet1", "aruba_aoscx": "1/1/1", "cisco_iosxe_cli": "GigabitEthernet1/0/1",
    "cisco_nxos": "Ethernet1/1", "dell_os10": "ethernet1/1/1", "juniper_junos": "ge-0/0/1",
}


@pytest.mark.parametrize("target", sorted(_A_PORT))
@pytest.mark.parametrize("order", ["backwards", "VLAN 1 last", "an id twice"])
def test_every_vlan_in_any_order_is_written(order: str, target: str) -> None:
    """A tree that was posted, or built by hand, need not list the ids
    in their order.  Every id is every VLAN however it is written."""
    allowed = {
        "backwards": list(range(4094, 0, -1)),
        "VLAN 1 last": [*range(2, 4095), 1],
        "an id twice": [*range(1, 4095), 7],
    }[order]
    tree = CanonicalIntent(
        hostname="sw1",
        vlans=[CanonicalVlan(id=vid) for vid in DECLARED],
        interfaces=[CanonicalInterface(
            name=_A_PORT[target], interface_type="ianaift:ethernetCsmacd",
            switchport_mode="trunk", trunk_allowed_vlans=allowed,
        )],
    )
    said = _says_in_text(target, get_codec(target).render(tree))
    assert said == (_IDS_OS10_HAS_NOT if target in CANNOT_BE_TOLD_ALL else ALL), (target, order, said)


def test_a_port_is_named_for_each_writer() -> None:
    assert set(_A_PORT) == WRITES_A_TRUNKS_VLANS - {"aruba_aoss"}   # AOS-S has no list to write


# ---------------------------------------------------------------------------
# The shared pieces, one at a time
# ---------------------------------------------------------------------------


class TestTheTableAndItsReaders:
    def test_what_a_list_says(self) -> None:
        assert trunk_list_says([]) == TRUNK_NONE
        assert trunk_list_says(list(range(1, 4095))) == TRUNK_ALL
        assert trunk_list_says(list(range(4094, 0, -1))) == TRUNK_ALL            # any order
        assert trunk_list_says([*range(1, 4095), 7, 7]) == TRUNK_ALL             # an id written twice
        for some in ([1], list(range(2, 4095)), list(range(1, 4094)), [*range(1, 4094), 4093]):
            assert trunk_list_says(some) == TRUNK_SOME, len(some)
        assert is_every_vlan(tuple(range(1, 4095))) and not is_every_vlan(())

    def test_an_unstated_list_is_the_platforms(self) -> None:
        for codec, default in TRUNK_THAT_STATES_NO_LIST.items():
            assert trunk_list_says(unstated_trunk_list(codec)) == default, codec
        one, two = unstated_trunk_list("cisco_nxos"), unstated_trunk_list("cisco_nxos")
        assert one == two and one is not two, "each trunk has a list of its own"
        assert all(vid is VLAN_IDS[vid] for vid in one), "and its ints are the shared ones"
        with pytest.raises(KeyError):
            unstated_trunk_list("a_codec_nobody_listed")

    @pytest.mark.parametrize("codec", ["arista_eos", "cisco_iosxe_cli", "cisco_nxos"])
    def test_what_the_three_write_for_a_list(self, codec: str) -> None:
        assert switchport_trunk_allowed_value(codec, [], coalesce=True) == "none"
        assert switchport_trunk_allowed_value(codec, list(range(1, 4095)), coalesce=True) is None
        assert switchport_trunk_allowed_value(codec, [30, 10, 11, 12], coalesce=True) == "10-12,30"
        assert switchport_trunk_allowed_value(codec, [30, 10, 11, 12], coalesce=False) == "30,10,11,12"

    def test_what_os10_writes_after_allowed_vlan(self) -> None:
        assert switchport_trunk_allowed_value("dell_os10", [], coalesce=True) is None
        assert switchport_trunk_allowed_value("dell_os10", list(range(1, 4095)), coalesce=True) == "1-4094"
        assert switchport_trunk_allowed_value("dell_os10", [30, 10, 11, 12], coalesce=True) == "10-12,30"

    def test_add_and_remove_start_from_that_list(self) -> None:
        every = tuple(range(1, 4095))
        # No allowed line yet (`None`) on a platform whose trunk carries every VLAN.
        assert merge_trunk_allowed(None, "add 30", unstated=every) == list(every)
        assert merge_trunk_allowed(None, "remove 10", unstated=every) == [vid for vid in every if vid != 10]
        # ... and on one whose trunk carries none.
        assert merge_trunk_allowed(None, "add 30") == [30]
        assert merge_trunk_allowed(None, "remove 10") == []
        # A line WAS stated, and emptied the list: `add` adds to nothing.
        assert merge_trunk_allowed([], "add 30", unstated=every) == [30]
        assert merge_trunk_allowed([], "remove 10", unstated=every) == []
        # The words that set a list do not look at what was there.
        for existing in (None, [], [5]):
            assert merge_trunk_allowed(existing, "none", unstated=every) == []
            assert merge_trunk_allowed(existing, "all", unstated=every) == list(every)
            assert merge_trunk_allowed(existing, "10,20", unstated=every) == [10, 20]

    @pytest.mark.parametrize("codec,write", [("cisco_iosxe_cli", _iosxe), ("arista_eos", _eos), ("cisco_nxos", _nxos)])
    def test_a_first_line_remove_is_all_but_that(self, codec: str, write) -> None:
        parsed = get_codec(codec).parse(write(f"{_ALLOWED} remove 100"))
        trunk = next(iface for iface in parsed.interfaces if iface.switchport_mode == "trunk")
        assert set(trunk.trunk_allowed_vlans) == EVERY_ID - {100}
        assert not _ports_in(parsed, 100) and len(_ports_in(parsed, 999)) == 1

    def test_os10_add_and_remove_start_empty(self) -> None:
        for line, listed in ((f"{_ALLOWED} add 100", [100]), (f"{_ALLOWED} remove 100", [])):
            parsed = get_codec("dell_os10").parse(_os10(line))
            trunk = next(iface for iface in parsed.interfaces if iface.switchport_mode == "trunk")
            assert trunk.trunk_allowed_vlans == listed, line


class TestWhatAnInterfaceStates:
    """`TrunksByName`, on records built by hand: what a parser tells
    it, and the list each record is then given."""

    @staticmethod
    def _port(mode: str | None = "trunk") -> CanonicalInterface:
        return CanonicalInterface(name="Port1", switchport_mode=mode)

    def test_a_stated_trunk_has_the_platforms(self) -> None:
        for codec, default in TRUNK_THAT_STATES_NO_LIST.items():
            trunks = TrunksByName(codec)
            trunks.mode_line("Port1", "trunk")
            port = trunks.made("Port1", self._port())
            trunks.settle()
            assert trunk_list_says(port.trunk_allowed_vlans) == default, codec

    def test_an_inferred_trunk_has_none_of_it(self) -> None:
        trunks = TrunksByName("cisco_nxos")
        trunks.mode_line("Port1", "access")          # a mode, and not trunk
        port = trunks.made("Port1", self._port())
        trunks.settle()
        assert port.trunk_allowed_vlans == []
        # Its lines count, and an `add` on the first of them adds to nothing.
        trunks = TrunksByName("cisco_nxos")
        assert set(trunks.allowed_line("Port1", "add 30")) == EVERY_ID     # what a trunk would have
        assert trunks.allowed_line("Port1", "add 40,50") and trunks.allowed_line("Port1", "remove 40")
        port = trunks.made("Port1", self._port())
        trunks.settle()
        assert port.trunk_allowed_vlans == [30, 50]

    def test_a_stated_list_ends_the_adding(self) -> None:
        """After `add 30`, a line that states the list is the list, on
        a port that is not (yet) a trunk as on any other; a later
        `add` adds to it."""
        trunks = TrunksByName("arista_eos")
        for line in ("add 30", "10,20", "add 40"):
            trunks.allowed_line("Port1", line)
        port = trunks.made("Port1", self._port())
        trunks.settle()
        assert port.trunk_allowed_vlans == [10, 20, 40]

    def test_saying_so_may_come_last(self) -> None:
        trunks = TrunksByName("cisco_iosxe_cli")
        trunks.allowed_line("Port1", "remove 10")
        first = trunks.made("Port1", self._port())
        trunks.says_trunk("Port1")                    # a later stanza
        second = trunks.made("Port1", self._port())
        trunks.settle()
        assert set(first.trunk_allowed_vlans) == set(second.trunk_allowed_vlans) == EVERY_ID - {10}
        assert first.trunk_allowed_vlans is not second.trunk_allowed_vlans

    def test_a_port_that_is_no_trunk(self) -> None:
        trunks = TrunksByName("cisco_iosxe_cli")
        trunks.allowed_line("Port1", "10,20")
        keeps = trunks.made("Port1", self._port(None))         # its own stanza states the list
        other = trunks.made("Port1", self._port("access"))     # another stanza of the name states none
        trunks.settle()
        assert keeps.trunk_allowed_vlans == [10, 20] and other.trunk_allowed_vlans == []

    def test_a_platform_of_none_adds_to_nothing(self) -> None:
        trunks = TrunksByName("dell_os10")
        trunks.mode_line("Port1", "trunk")
        trunks.allowed_line("Port1", "add 30")
        port = trunks.made("Port1", self._port())
        bare = trunks.made("Port2", CanonicalInterface(name="Port2", switchport_mode="trunk"))
        trunks.settle()
        assert port.trunk_allowed_vlans == [30] and bare.trunk_allowed_vlans == []

    def test_a_codec_nobody_listed(self) -> None:
        with pytest.raises(KeyError):
            TrunksByName("a_codec_nobody_listed")


# ---------------------------------------------------------------------------
# The next codec says which it is
# ---------------------------------------------------------------------------

#: Public codecs that are NOT in `TRUNK_THAT_STATES_NO_LIST`, each with
#: the reason: its platform has no allowed list that a trunk could leave
#: unstated, or its parser reads none.  A codec whose parser can make a
#: trunk with a list of its own belongs in the table instead.
NO_ALLOWED_LIST: dict[str, str] = {
    "aruba_aoss": (
        "no allowed list: a port is a trunk only by being tagged in a VLAN, and its list is those VLANs"
    ),
    "cisco_iosxe": "the NETCONF parser reads no switchport state",
    "cisco_iosxr": "no trunks: a VLAN is an l2transport sub-interface with its own encapsulation",
    "fortigate_cli": "no trunks: a VLAN is a sub-interface on a parent",
    "mikrotik_routeros": "the bridge VLAN table is not read",
    "opnsense": "no trunks: a VLAN is a device on a parent interface",
    "vyos": "a bridge member's allowed-vlan is not read; only vif sub-interfaces are",
}


def _in_neither_or_both(codecs: list[str]) -> list[str]:
    return sorted(
        codec for codec in codecs
        if (codec in TRUNK_THAT_STATES_NO_LIST) == (codec in NO_ALLOWED_LIST)
    )


def test_each_codec_is_in_the_table_or_named() -> None:
    """A parser that can make a trunk has to state the trunk's list when
    the text states none, and only the platform's own default is right.
    A new codec is in the table, or is named here with its reason."""
    assert not _in_neither_or_both(list_public_codecs()), (
        "say what a trunk that states no allowed list carries on this platform "
        "(TRUNK_THAT_STATES_NO_LIST in codecs/_helpers.py), or name it in NO_ALLOWED_LIST with the reason"
    )
    assert not set(TRUNK_THAT_STATES_NO_LIST) - set(list_public_codecs())
    assert not set(NO_ALLOWED_LIST) - set(list_public_codecs())
    assert all(NO_ALLOWED_LIST.values())


def test_a_codec_in_neither_is_reported() -> None:
    """The check above, handed a fourteenth codec nobody placed, and one
    that somebody placed twice."""
    assert _in_neither_or_both([*list_public_codecs(), "a_fourteenth"]) == ["a_fourteenth"]
    doubled = {**NO_ALLOWED_LIST, "dell_os10": "also named here"}
    assert [codec for codec in list_public_codecs() if codec in TRUNK_THAT_STATES_NO_LIST and codec in doubled] == [
        "dell_os10",
    ]


_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
_CAPTURE_SUFFIXES = {".txt", ".cfg", ".xml", ".conf", ".rsc", ".set"}


def _captures_of(codec: str) -> list[Path]:
    """The committed captures of *codec*: the synthetic ones, in a
    directory of the codec's name, and the real ones, in the
    directories the repository's one table maps to it."""
    directories = [_FIXTURES / "synthetic" / codec]
    directories += [_FIXTURES / "real" / label for label, name in DIR_TO_CODEC_NAME.items() if name == codec]
    return [
        path for directory in directories if directory.is_dir() for path in sorted(directory.iterdir())
        if path.is_file() and path.suffix.lower() in _CAPTURE_SUFFIXES
    ]


def _trunks_of(codec: str) -> list:
    captures = _captures_of(codec)
    assert captures, f"{codec}: no committed capture to read"
    return [
        iface for path in captures for iface in get_codec(codec).parse(path.read_text(encoding="utf-8")).interfaces
        if iface.switchport_mode == "trunk"
    ]


@pytest.mark.parametrize("codec", sorted(NO_ALLOWED_LIST))
def test_the_codecs_named_make_no_bare_trunk(codec: str) -> None:
    """What the reasons claim, measured on the committed captures: no
    parser named there makes a trunk whose list is empty.  (AOS-S makes
    trunks; each has the VLANs that tag it.  The rest make none.)"""
    trunks = _trunks_of(codec)
    empty = [iface.name for iface in trunks if not iface.trunk_allowed_vlans]
    assert not empty, f"{codec}: {len(empty)} of {len(trunks)} trunks have an empty list"
    if codec == "aruba_aoss":
        assert trunks, "aruba_aoss: no trunk in any capture, so nothing was measured"
    else:
        assert not trunks, f"{codec}: its parser makes trunks ({len(trunks)}); what does one with no list carry?"


def test_the_codecs_of_the_table_make_trunks() -> None:
    """And the other way round: each codec of the table makes trunks
    from its captures, so the check above is not passing on nothing."""
    for codec in TRUNK_THAT_STATES_NO_LIST:
        assert _trunks_of(codec), codec


# ---------------------------------------------------------------------------
# A LAG member that says trunk and states no list
# ---------------------------------------------------------------------------

#: Each source whose LAG member can say `switchport mode trunk`: the
#: port-channel's header, a member's (``{n}``), the indent, and what
#: closes a stanza.  (The other parsers of the table are not here:
#: AOS-CX reads no mode on a member, and an OS10 trunk with no list
#: carries none, so a member of either was never every VLAN.)
_LAG = {
    "cisco_iosxe_cli": ("interface Port-channel1", "interface GigabitEthernet1/0/{n}", " ", ("!",)),
    "cisco_nxos": ("interface port-channel1", "interface Ethernet1/{n}", "  ", ("",)),
    "arista_eos": ("interface Port-Channel1", "interface Ethernet{n}", "   ", ("!",)),
}
_MEMBER = "channel-group 1 mode active"

#: What the port-channel states (``None``: it has no stanza), what each
#: member states beside its channel-group line, and what each member
#: carries -- written out here, not taken from the code under test.
MEMBER_OF = {
    "the LAG's list": ((_MODE, f"{_ALLOWED} 10"), (_MODE,), {10}),
    "the LAG's list, from a remove": ((_MODE, f"{_ALLOWED} remove 100"), (_MODE,), EVERY_ID - {100}),
    "a LAG of every VLAN": ((_MODE,), (_MODE,), EVERY_ID),
    "a LAG that is an access port": (("switchport mode access", "switchport access vlan 10"), (_MODE,), set()),
    "a list of the member's own": ((_MODE, f"{_ALLOWED} 10"), (_MODE, f"{_ALLOWED} 10,100"), {10, 100}),
    "a LAG with no stanza": (None, (_MODE,), EVERY_ID),
    "a LAG with no mode line": (("description uplink",), (_MODE,), EVERY_ID),
}


def _bundle(source: str, lag_lines: tuple[str, ...] | None, *member: str, lag_last: bool = False) -> str:
    """The source's config with no trunk of its own, a port-channel
    stating *lag_lines*, and two members of it, each stating *member*
    and then its channel-group line; the port-channel's stanza first,
    or after the members' (*lag_last*)."""
    lag_header, member_header, indent, close = _LAG[source]
    text = _WRITERS[source]().replace(_TRUNK_STANZA[source][1] + _MODE + "\n", "", 1)   # no other trunk
    stanzas = [[member_header.format(n=n), *(indent + line for line in (*member, _MEMBER)), *close] for n in (5, 6)]
    if lag_lines is not None:
        lag = [lag_header, *(indent + line for line in lag_lines), *close]
        stanzas = [*stanzas, lag] if lag_last else [lag, *stanzas]
    more = "".join("\n".join(stanza) + "\n" for stanza in stanzas)
    if text.endswith("end\n"):
        return text.removesuffix("end\n") + more + "end\n"
    return text + more


def _members(parsed) -> list:
    return [iface for iface in parsed.interfaces if iface.lag_member_of]


@pytest.mark.parametrize("lag_last", [False, True])
@pytest.mark.parametrize("title", sorted(MEMBER_OF))
@pytest.mark.parametrize("source", sorted(_LAG))
def test_a_member_carries_what_its_lag_carries(source: str, title: str, lag_last: bool) -> None:
    """A member that says it is a trunk and states no list carries its
    port-channel's list, wherever the port-channel's stanza is.  Its
    own list stays its own; and where nothing the parser reads states
    what the bundle carries (no stanza, no mode line) it keeps the
    platform's list."""
    lag_lines, member, carried = MEMBER_OF[title]
    parsed = get_codec(source).parse(_bundle(source, lag_lines, *member, lag_last=lag_last))
    members = _members(parsed)
    assert len(members) == 2, (source, title, [iface.name for iface in members])
    for iface in members:
        assert iface.switchport_mode == "trunk", (source, title, iface.name)
        assert set(iface.trunk_allowed_vlans) == carried, (
            f"{source} ({title}): {iface.name} carries {len(iface.trunk_allowed_vlans)} VLANs"
        )


@pytest.mark.parametrize("source", sorted(_LAG))
def test_without_the_member_line_a_member_is_every_vlan(source: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The check above fails on the defect: with no member line handed
    over, a member of a port-channel of VLAN 10 is a trunk of every
    VLAN, as it was up to 0.8.1."""
    monkeypatch.setattr(TrunksByName, "member_line", lambda self, key, lag_key: None)
    lag_lines, member, _carried = MEMBER_OF["the LAG's list"]
    parsed = get_codec(source).parse(_bundle(source, lag_lines, *member))
    assert [set(iface.trunk_allowed_vlans) == EVERY_ID for iface in _members(parsed)] == [True, True], source


@pytest.mark.parametrize("target", sorted(WRITES_A_TRUNKS_VLANS))
@pytest.mark.parametrize("source", sorted(_LAG))
def test_no_member_carries_a_vlan_its_lag_leaves_out(source: str, target: str) -> None:
    """Onto every target that writes a trunk's VLANs: VLANs 100 and
    999, which the port-channel leaves out, are on no port of the
    output -- as text, and by the target's parser."""
    if target == "aruba_aoss" and source in AOSS_WRITES_NO_PORT_OF:
        return                      # the pinned gap above
    lag_lines, member, _carried = MEMBER_OF["the LAG's list"]
    job = run_plan_with_overrides(
        get_codec(source), get_codec(target), _bundle(source, lag_lines, *member), port_rename_map={}, force=True,
    )
    assert job.rendered, (source, target, job.status)
    for word in _WORDS_FOR_EVERYTHING:
        assert word not in job.rendered, f"{source} to {target}: {word!r}"
    if target not in ("juniper_junos", "aruba_aoss"):
        said = _each_trunk_says(target, job.rendered)
        assert said and set(said) == {_SOME}, f"{source} to {target}: its trunk stanzas say {said}"
    parsed = get_codec(target).parse(job.rendered)
    for vid in (100, 999):
        assert not _ports_in(parsed, vid), f"{source} to {target}: VLAN {vid} is on {sorted(_ports_in(parsed, vid))}"
    assert len(_ports_in(parsed, 10)) >= 2, f"{source} to {target}: VLAN 10 is on {sorted(_ports_in(parsed, 10))}"
