# Migration codecs — authorship guide

A **codec** translates between a vendor's native config format and the
shared `CanonicalIntent` tree.  Every new vendor parser/renderer lives
here as a subpackage.

This README is the codec-writing cookbook.  If you're fixing a bug in
an existing codec, start by reading that codec's `codec.py` + the
matching `tests/unit/migration/test_<vendor>.py`.

---

## Shape of a codec

The codecs that have shipped (see `RESULTS.md` for the authoritative
roster): the Cisco family `cisco_iosxe_cli` / `cisco_iosxe` /
`cisco_nxos` / `cisco_iosxr`, `arista_eos`, `aruba_aoss` / `aruba_aoscx`,
`dell_os10`, `juniper_junos`, `vyos`, `opnsense`, `mikrotik_routeros`, and
`fortigate_cli` (plus `_mock`).  The first one you should copy is
whichever vendor is closest in structure to yours:

| Wire format | Reference codec |
|---|---|
| Line-oriented indented CLI with `!` delimiters (Cisco-family) | `cisco_iosxe_cli`, `arista_eos` |
| Line-oriented CLI with section headers like `/ip address` | `mikrotik_routeros` |
| Nested `config/edit/set/next/end` CLI | `fortigate_cli` |
| XML (config.xml dialect) | `opnsense` |
| NETCONF XML | `cisco_iosxe` |
| Banner + positional port lists | `aruba_aoss` |
| Flat `set`-form command text (Junos) | `juniper_junos` |

For Cisco-family dialects (EOS, NX-OS, IOS-XR), start from
`arista_eos` rather than `cisco_iosxe_cli` — the Arista codec is
lighter-weight (no Cat9k CPP grammar, no type-9 password variants)
and the shape is closer to what you'll need for other
IOS-dialect vendors.

Each codec subpackage contains at minimum:

```
netcanon/migration/codecs/<vendor>/
├── __init__.py         # exports the codec class; usually one line
└── codec.py            # parse + render + probe + metadata
```

Larger codecs additionally split out pure helpers into sibling
modules — this is an established repo-wide convention, not optional
flair.  The `codec.py` stays focused on I/O orchestration; the
helpers stay easy to unit-test in isolation:

```
netcanon/migration/codecs/<vendor>/
├── codec.py            # orchestration — class, probe, delegation
├── parse.py            # (fortigate_cli) block tokeniser + per-stanza
│                       # dispatchers; thin codec.parse() delegates here
├── render.py           # (fortigate_cli) canonical tree → vendor text;
│                       # thin codec.render() delegates here
├── port_names.py       # pure classify_port_name + format_port_identity
│                       # (+ the model naming rule, physical_port_name,
│                       # where a device-model family names its ports)
│                       # (ALL four CLI codecs have this — mandatory
│                       # when the codec participates in the Tier-3
│                       # rename orchestrator; see cross-vendor mesh
│                       # in netcanon/migration/canonical/port_names.py)
├── deployment_detect.py  # (aruba_aoss) reads the lines of a config that
│                       # state its own hardware; see
│                       # netcanon/migration/deployment_detect.py
├── vlan_heuristics.py  # (fortigate_cli) shared parse/render helpers
│                       # for VLAN iface-name detection
├── routed_ports.py     # (cisco_iosxe_cli) which ports of an output are
│                       # written as routed ones: a platform that is on
│                       # switches and on routers, told apart by the
│                       # declared device (the tree's _ports_of_target)
├── dhcp_pools.py       # (cisco_iosxe_cli) one surface's reader AND its
│                       # writer side by side, from one reading of the
│                       # vendor's semantics (what a pool hands out), so
│                       # parse and render cannot each assume their own;
│                       # (fortigate_cli) the same: the reader takes
│                       # every range less its excluded ranges, what
│                       # dns-service names, and a row for what the tree
│                       # cannot hold; the writer gives a pool with no
│                       # range its network's hosts, and returns its
│                       # review lines as the job's warnings too;
│                       # (mikrotik_routeros, opnsense) a writer only,
│                       # the same way -- on RouterOS of the three
│                       # sections a pool is (the /ip pool, the
│                       # /ip dhcp-server on its interface with its
│                       # lease, the network with its options), a
│                       # review line for each it cannot write;
│                       # (arista_eos) reader and writer of EOS's
│                       # `dhcp server [vrf]` / `subnet` grammar and
│                       # an interface's `dhcp server ipv4`, which
│                       # says where a subnet is served;
│                       # (aruba_aoss) the writer of the switch's own
│                       # `dhcp-server pool` stanzas, `dhcp-server` in
│                       # the VLAN that serves a pool and `dhcp-server
│                       # enable`, a review line for each it cannot
│                       # write;
│                       # (juniper_junos) the writer of an address-
│                       # assignment pool and its dhcp-local-server
│                       # group, a whole range for a pool that states
│                       # one end, a review line for one with no
│                       # address to write; and the runs the parser
│                       # reads a pool of several ranges as (the
│                       # largest its range, the rest beside it),
│                       # less what the pool excludes; every writer
│                       # reads what a pool hands out from
│                       # codecs/_dhcp_pools.py
├── vlan_interfaces.py  # (aruba_aoss) what an interface that stands
│                       # for a VLAN is written as: a routed sub-
│                       # interface as the VLAN of its 802.1Q tag,
│                       # tagged on its port, a VLAN interface as the
│                       # VLAN its record names, by id and never by
│                       # name; a review line for each it cannot write
├── later_lines.py      # (mikrotik_routeros) what the lines after an
│                       # `add` leave of the record: applied in order,
│                       # by name or by a search for equal values; a
│                       # line that cannot be tied to a record is given
│                       # back, for the caller to close what it may
│                       # have limited
├── later_ports.py      # (mikrotik_routeros) which interfaces such lines
│                       # shut: only the state is taken, by a name the
│                       # port has or has had, and a line that does not
│                       # say which port it shuts is counted for a row
├── server_groups.py    # (juniper_junos) which interface each DHCP pool
│                       # serves, by the network of its address
├── pools_in_groups.py  # (juniper_junos) which DHCP pools the lines of
│                       # an output's groups give, so that each is
│                       # written once
├── management_instance.py  # (juniper_junos) the routing instance the
│                       # management port is in by one statement of the
│                       # system, with no line that names the port
├── systems.py          # (juniper_junos) the logical systems and the
│                       # tenants of a config, which are routers of
│                       # their own and are not read: which interfaces
│                       # the config gives one, what those route left
│                       # out of the tree, and the rows that say so
└── _svi_absorption.py  # (aruba_aoss) documents the 3-codepath rule
                        # that absorbs SVI L3 into VLAN stanzas
```

**`parse.py` / `render.py` split** is an optional codec-level
refactor applied when `codec.py` grows past the ~800-1000 LOC band
and the god-file effect starts hurting contributor clarity.
Pattern: `codec.py` keeps the codec class (metadata + probe +
capability matrix + port-name delegates); `codec.parse()` is a
one-line `return parse_intent(raw)` delegator to a module-level
function in `parse.py`, and `codec.render()` is the mirror
delegator to `render.py`.  Shared utilities (IP-mask helpers,
vendor-specific mode tables) live in `parse.py` and get re-imported
into `render.py` — one directional edge, no circular risk.

Codecs with the split applied: **fortigate_cli** (first; Phase 1
god-file cleanup), **opnsense** (XML wire-format reference),
**aruba_aoss** (banner + positional port-list reference),
**arista_eos** (Cisco-dialect parallel reference),
**mikrotik_routeros** (slash-prefixed CLI reference),
**cisco_iosxe_cli** (largest render path; ``_walk_canonical`` is
re-exported at module level in ``codec.py`` for back-compat, though the
walker's real home is ``canonical/xpath_walker.py`` and codecs now inherit
``iter_xpaths`` from ``CodecBase``), and
**juniper_junos** (two-pass groups-then-top-level dispatch +
block-form-to-set-form conversion both kept cohesive in
``parse.py``).  All shipped CLI/XML codecs now follow the split
EXCEPT `cisco_iosxe` (NETCONF), whose `codec.py` keeps the parse +
render paths inline because its XML-tree traversal differs enough
from the CLI-text codecs that the split offered no clarity win;
the pattern generalises cleanly to future CLI/XML codecs.  Tests that pin internal symbols
(``_parse_blocks``, ``_prefix_to_mask``, ``_trim_xml_envelope``,
``_format_port_list``, ``_parse_port_list``) should import via
re-export in `codec.py` so the split doesn't break them — see
fortigate_cli/codec.py's, opnsense/codec.py's, and
aruba_aoss/codec.py's `__all__` for the shape.

**`port_names.py` is mandatory** for any codec that participates in
the rename-modal flow.  The cross-vendor orchestrator at
`netcanon/migration/canonical/port_names.py` imports each codec's
pair of pure functions directly — a codec that inlines them inside
`codec.py` blocks on circular imports.  Every codec that joins the
rename-mode mesh ships this split; copy the closest one.

**What the pair is not asked.**  The orchestrator puts a name to
`classify_port_name` and `format_port_identity` only across vendors.
In a job from a codec to itself a name nobody mapped stands as
written, so the pair need not give a codec's own names back (several
do not: `format(classify(name))` loses a Junos management prefix, a
FortiOS role name, an OS10 breakout lane; the test named below
keeps the list of the codecs it is true of).  And an interface named
`<port>.<unit>` goes where its port goes, with its unit, whatever
the classifier makes of the dotted name: a `PortIdentity` has no
place for a unit, so a classifier that reads one can only read it as
the port (Junos, VyOS) — which, left to itself, put two interfaces on
one name.  What a classifier still decides is a dotted name that is
no interface of the tree, such as a Junos reference to unit 0
(`ge-0/0/1.0`): read it as the port.  It also still decides a unit
of a management port, of a loopback and of a port it does not
know, and an interface numbered 0: none of those is sent after its
port across vendors.  Nor is a name that ends in more than ten
digits: a renderer that makes a number of the unit in a name
(FortiOS, VyOS) is not handed one longer than that from another
vendor's config by the orchestrator.  A codec whose vendor states the
highest number a sub-interface takes says so in its class body
(`largest_unit`; Junos, 16,384; AOS-CX and NX-OS, 4,094; IOS-XE,
4,294,967,293): across vendors a unit numbered above
it goes after its port named by its 802.1Q tag, and one with no tag
is not sent after its port.  A codec that leaves it `None` is handed
every number (`tests/unit/migration/test_a_unit_the_target_cannot_number.py`
holds the codecs that state one to a table typed by hand).  A parser that knows a port's
role from
context sets `CanonicalInterface.kind` (the IOS-XE `Mgmt-vrf` port
is `mgmt`), and the orchestrator reads that ahead of the name.  A
parser that reads no 802.1Q tag for a sub-interface (none now: OS10
and AOS-CX each read `encapsulation dot1q` where a text states it)
leaves each such unit to be written without one on every target.
The orchestrator reports that across vendors, and the job is
`partial` for it with or without devices declared
(`PortRenameResult.untagged`); in a job from such a
codec to itself the tag is lost the same way and nothing reports
it.  A VLAN interface a platform
NAMES after its parent (`ether1.55` on RouterOS) is classified
`svi`, and keeps its own form on every target.  See
`translate_port_names` and
`tests/unit/migration/test_units_follow_their_port.py`, which runs
every public codec's captures, and a sub-interface from each grammar
that names one onto every codec.

**Where a name depends on the other names, the target places them
together.**  `format_port_identity` is given one name at a time, and
a target whose name for a loopback depends on the config's other
loopbacks cannot be right that way: Junos has one loopback
interface, `lo0`, whose unit 0 is the global table's loopback and of
which each routing instance takes a unit of its own.  Such a codec
overrides `CodecBase.place_loopbacks`, which the orchestrator calls
once, across vendors, with every loopback no entry decides (its
name, its number and its routing instance) and the names the entries
give; it answers the name of each it places and, for each that has
no place, the reason, which the job reports as it drops the name.
Every other codec keeps the default (`None`: each loopback is
formatted alone).  See `tests/unit/migration/test_a_loopback_is_a_unit_of_lo0.py`.

**A `virtual` identity is its own vendor's.**  The kind is for an
interface only one vendor has (an IOS-XE `VirtualPortGroup`, a
RouterOS bridge), and the classifier marks whose it is in `meta`
(`cisco_virtual_port_group`, `mikrotik_bridge`).  A formatter writes
a name for one only where it reads its own mark, and otherwise
returns `None`: no "closest analogue".  A RouterOS bridge written
as a loopback carried the LAN's gateway onto an interface with no
port.  See
`tests/unit/migration/test_a_virtual_interface_is_its_vendors_own.py`.

**Two codecs may SHARE one bridge when they are the same platform in
different wire formats.**  `cisco_iosxe` (NETCONF / OpenConfig)
delegates both methods to `cisco_iosxe_cli.port_names` rather than
carrying its own copy: an OpenConfig `<name>GigabitEthernet0/0/0</name>`
and a CLI `interface GigabitEthernet0/0/0` name the same port under the
same grammar, so duplicating it would only create a way for the two to
disagree.  Delegate (don't subclass) — parse and render stay
independent.

⚠️ **Omitting the bridge is not a soft degradation.**  The `CodecBase`
defaults are `classify_port_name` → `kind="unknown"` and
`format_port_identity` → `None`, and `strip_unmappable` defaults to
True — so "no native representation" DELETES the name and the interface
with it, rather than leaving it verbatim as the base docstring claims.
`cisco_iosxe` shipped without a bridge and lost 96% of interfaces as a
target before #482. A codec that cannot translate port names should not
be offered as a target.

**`_svi_absorption.py`-style doc modules** are encouraged when a
codec has a cross-cutting invariant spanning 3+ code paths.  The
Aruba example documents why three different methods need to agree
on a constant — a future contributor changing one without the
others would silently break round-trip.  See
`netcanon/migration/codecs/aruba_aoss/_svi_absorption.py` for the
shape.

---

## Minimum contract

```python
from typing import Any, ClassVar, Iterable

from ....models.migration import CapabilityMatrix, DeviceClass
from ...canonical.intent import CanonicalIntent
from ..base import CodecBase, ParseError, RenderError
from ..registry import register


@register
class MyVendorCodec(CodecBase):
    name: ClassVar[str] = "myvendor_cli"
    version_hint: ClassVar[str | None] = "1.0+"
    input_format: ClassVar[str] = "cli-myvendor"     # see base.INPUT_FORMATS
    direction: ClassVar[str] = "bidirectional"       # or "parse_only" / "render_only"
    certainty: ClassVar[str] = "experimental"        # see below
    canonical_model: ClassVar[str] = "openconfig-lite"

    # UI metadata
    description: ClassVar[str] = "MyVendor XYZ123 CLI config parser."
    sample_input: ClassVar[str] = "hostname myvendor-01\n...\n"
    output_extension: ClassVar[str] = "cfg"

    # Per-pane round-trip gaps.  List any category the Tier-3 rename
    # modal exposes that this codec's parse+render doesn't yet wire
    # (ports / vlans / local_users / snmp / snmpv3 / ntp / dns /
    # syslog / radius / snmp_trap_hosts).  The
    # UI shows an amber compatibility banner on the affected pane so
    # operators see up-front that overrides won't reach rendered
    # output.  Remove entries as the codec gains each category's
    # round-trip coverage.  "ntp", "dns", "syslog" and "radius" are held to what the
    # renderer writes, both ways, by
    # tests/unit/migration/test_server_rename.py, and "snmp_trap_hosts"
    # by tests/unit/migration/test_trap_host_rename.py.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset()

    # Can a name that differs from an interface's only in letter case
    # be ANOTHER interface on this platform?  True where an operator
    # chooses interface names as free text and case keeps them apart
    # (FortiOS, RouterOS).  False where the device reads two spellings
    # as one (IOS, EOS, AOS-S) -- and also where every interface name
    # is the system's and is lower-case (Junos, VyOS, OPNsense), since
    # another case is then a misspelling of the same port.
    # Model-to-model port mapping compares final names by this rule.
    # The port translator reads it on every translation as well.  The
    # SOURCE's: to count source names when it reports two of them on
    # one target, and to let a rename-map key in another letter case
    # reach its port.  The TARGET's: to decide whether two final names
    # are one place.
    # There is no safe default: False where case tells two interfaces
    # apart merges an operator's interface into a port in a job that
    # reports success; True where it does not lets a misspelling pass
    # beside the port.  State it in every codec's class body --
    # `test_the_codecs_say_which_they_are` fails for a public codec
    # that inherits it.
    port_names_case_sensitive: ClassVar[bool] = False

    # Does the platform find a port by a factory name kept beside the
    # name an operator gave it (RouterOS `set [ find
    # default-name=ether1 ] name=WAN`)?  Leave it out unless your
    # parser fills `CanonicalInterface.default_name`: then set it to
    # True, and model-to-model port mapping will set that field to
    # the port of the declared target each placed port is on -- and
    # then parse your renderer's OUTPUT again to see that each port
    # has a line of its own that looks it up, so your parser must
    # read that lookup back from your own output.
    # `test_the_flag_is_what_the_captures_show`
    # (tests/unit/migration/test_port_name_universe.py) reads the
    # flag off your committed captures.
    # ports_keep_a_factory_name: ClassVar[bool] = True

    _CAPS: ClassVar[CapabilityMatrix] = CapabilityMatrix(
        vendor_id="myvendor",
        device_classes=[DeviceClass.switch, DeviceClass.router],
        supported=[
            "/system/hostname",
            "/interfaces/interface/name",
            # ... one xpath per CanonicalIntent field your codec wires.
            # Use the exact strings the shared `_walk_canonical` emits —
            # `classify` is exact-string match, so a path the walker never
            # yields is a dead declaration (the registry honesty test
            # `test_declared_supported_is_walkable` fails on it).
        ],
        # Plus lossy / unsupported as needed.  A record's path covers
        # none of its leaves: declare each leaf the walker yields under
        # a surface your render drops, or each one classifies
        # `supported`.  Keep them in two tables of `codec.py`, by the
        # reason: `_NOT_RENDERED` (unsupported) and `_DROPPED` (lossy,
        # severity warn), spread into `unsupported` / `lossy` (see the
        # NX-OS or IOS XR codec).
    )

    @property
    def capabilities(self) -> CapabilityMatrix:
        return self._CAPS

    def parse(self, raw: str) -> CanonicalIntent:
        # Raise ParseError on malformed input.
        # Return a CanonicalIntent; empty fields OK.
        ...

    def render(self, tree: Any) -> str:
        # Raise RenderError if tree shape is wrong for this vendor.
        # Return a config string the vendor can ingest.
        ...

    # iter_xpaths is INHERITED from CodecBase: it walks a CanonicalIntent
    # via the shared `canonical/xpath_walker.py` walker (and handles the flat
    # mock dict).  A canonical-bridged codec needs NO override.  Override only
    # if your tree has a genuinely different shape (e.g. the NETCONF
    # cisco_iosxe codec's nested XML dict).

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        # Auto-detection.  Return (confidence_0_to_100, reason_str)
        # when raw_prefix looks like this vendor; return None otherwise.
        # See cisco_iosxe_cli.probe() for a reference implementation.
        ...
```

`@register` auto-enrols the class in the global codec registry; as long
as the module is importable under `netcanon/migration/codecs/`, the
pkgutil-based auto-discovery in `netcanon/migration/__init__.py` picks
it up at import time — **no manual registration step**.

---

## Certainty levels

Declared via the `certainty` ClassVar.  The UI shows each codec's
certainty as a chip; migration output to a non-`certified` target
surfaces a warning banner.

| Level | Meaning | Graduation path |
|---|---|---|
| `experimental` | Tested only against synthetic hand-crafted fixtures | → `best_effort` after real-capture fixtures pass |
| `best_effort` | Round-trip tested against ≥1 real fixture, but <3 captures OR <2 OS versions | → `certified` after ≥3 real captures from ≥2 OS versions round-trip clean |
| `certified` | Round-trip stable across ≥3 real captures from ≥2 OS versions; deploy-ready | — |

Promotion is a human call — update the ClassVar in a commit that also
updates the corresponding assertion in
`tests/unit/migration/test_<vendor>.py` (see the MikroTik commit `4dc7a8e`
for the reference pattern).

---

## Adding a codec — checklist

1. **Copy the closest reference codec** from the table above into a
   new `netcanon/migration/codecs/<vendor>/` directory.
2. **Write `parse()`** against synthetic fixtures in `tests/unit/migration/test_<vendor>.py`.
   Start from the canonical fields your vendor actually has; don't try
   to model everything.  **If the platform has trunks, a parser that
   makes one states its allowed list.**  The canonical tree has no
   value for "not stated": on a trunk `trunk_allowed_vlans == []` is NO
   VLAN.  Find what the platform's trunk carries when its config has
   no allowed list, in the vendor's own documentation; add the codec's
   row to `TRUNK_THAT_STATES_NO_LIST` (`_helpers.py`, below) and the
   vendor's sentence to the table in
   `docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md`;
   and hand what each interface states to a `TrunksByName("<codec>")`
   (below), which gives every record its list when the config has
   been read.  Do not resolve "no allowed line" a stanza: a stanza
   can be met twice, and the list is the interface's.  And tell it
   only what the config STATES — `says_trunk` for a port that says it
   is a trunk, never for a port with a trunk line and no mode line,
   which the switch keeps without acting on: the parser makes no
   trunk of it, and the platform's default is not given to a guess.
   Read the platform's own words for all and none as what they say
   (`all` is `vlan_id_run(1, 4094)`, counted first: step 4).
   **And say where the platform's text states a trunk's untagged
   VLAN.**  In the tree a trunk's list is what it carries, its native
   VLAN among them.  If the platform writes the native VLAN on a line
   of its own and its allowed line may name it or leave it out, the
   row in `NATIVE_VLAN_AND_THE_LIST` (`_helpers.py`, below) is
   `LIST_DECIDES` and the parser puts the list as the text has it.
   If it states the untagged VLAN BESIDE a list of tagged VLANs, the
   row is `BESIDE_THE_LIST` and the parser adds it
   (`trunk_list_read`).  Add the vendor's sentence for what a
   native VLAN outside the list does -- or "not established" -- to
   the second table of that vendor-reference page.
   **And say what a trunk has for a native VLAN when it states
   none.**  An unset `trunk_native_vlan` means no untagged VLAN, so
   a platform's default is the parser's to put, like the list.  Add
   the codec's row to `TRUNK_THAT_STATES_NO_NATIVE` (`_helpers.py`,
   below) -- the id, or that there is none, or that the text does
   not give it -- with the vendor's sentence in the table "And when
   the config states no untagged VLAN at all" of the same page; tell
   `TrunksByName` each native line an interface states
   (`native_line`; a parser that keeps one record a name has the
   native VLAN on the record and need not), when a port SAYS it is
   a trunk (`says_trunk` / `mode_line`), and the platform's words
   for a native VLAN that is sent tagged (`native_is_tagged`, with
   `tagged=False` for a port's own word that it is not): `settle()`
   then gives a trunk that says it is one and states no native VLAN
   the default, where its list holds it, and gives a trunk whose
   native VLAN is sent tagged none at all.  The default is a trunk's: a
   port with trunk lines and no mode line that says trunk gets
   none.  A test fails for a codec that is in one of the three
   tables and not in all of them.
   **And say what the platform's interface `mtu` counts.**  The
   tree's MTU is the payload, the largest IP packet; a platform whose
   number counts a header, a tag or a whole frame converts it at its
   edge.  Add the codec's row to `MTU_BEYOND_THE_PAYLOAD`
   (`_helpers.py`, below), with the vendor's sentence in
   `docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md`,
   read a stated `mtu` through `mtu_read` and write one through
   `mtu_written` for the interfaces whose number is an Ethernet one
   -- the codec's own classifier says which.  A platform with no
   interface MTU is named, with its reason, in `NO_INTERFACE_MTU` in
   `tests/unit/migration/test_an_mtu_counts_the_payload.py`, which
   fails for a public codec that is in neither.  And say what it
   does with an IP MTU of its own (`ip_mtu`): read and write its
   statement, write it as the one `mtu` (`one_mtu_written`), or
   name the codec in `_SAID_LOST` in
   `tests/unit/migration/test_an_ip_mtu_of_its_own.py`, with the
   matrix saying so; that test fails for a public codec that is
   in none of them.  The same for an IPv6 MTU of its own
   (`ipv6_mtu`): read and write its statement, or write it as the
   one `mtu`, and put the codec in that set of
   `tests/unit/migration/test_an_ipv6_mtu_of_its_own.py`, which
   compares the sets for equality with what the matrices call
   supported.
   **And say what a VRRP group runs when its config states no
   version.**  Add the codec's row to `VRRP_VERSION_NOT_STATED`
   (`_helpers.py`): the version a vendor page that could be read
   states, with its sentence in the comment above the table, or
   `None` -- never another platform's default -- and have the
   parser put it for a group whose text states none.  A codec whose
   parser makes no VRRP group is named, with its reason, in
   `NOT_IN_THE_TABLE` in
   `tests/unit/migration/test_vrrp_version_not_stated.py`, which
   fails for a public codec that is in neither.
3. **Write `render()`** against the same synthetic fixtures, driving
   toward round-trip stability (`parse(render(parse(raw))) == parse(raw)`
   at the canonical level).  **A trunk's list is one of three
   statements, and each gets the target's own form:** no VLAN (an
   empty list), every VLAN (every id, 1-4094: `trunk_list_says` /
   `is_every_vlan`), or the list.  Write no allowed line for the list
   that is the platform's own default for a trunk — that is what the
   device prints, and what makes a default trunk come back as it went
   — and never the platform's word for "everything" for any other
   list.  Where the platform has no form for one of the three, write
   a `! review:` line in the stanza that says so; do not pick the
   nearest thing in silence.  A `BESIDE_THE_LIST` renderer writes its
   allowed line WITHOUT the native VLAN (`trunk_list_written`), and writes
   the untagged VLAN only where the list holds it
   (`trunk_untagged_vlan`): a native VLAN outside the list is, in
   the tree, stated and not carried.  A renderer whose platform has
   a default native VLAN writes its form for a trunk that carries
   none where the tree gives a trunk no native VLAN and its list
   holds the default (`wants_no_untagged_vlan`): written no native
   line, it would carry the default untagged.  Where the form is a
   line for the whole switch, decide it over every port
   (`every_native_vlan_tagged`), and say what is not written in a
   `! review:` line.  Where the default has no id the list can be
   asked about, ask of every trunk with no native VLAN: OS10 writes
   each one `no switchport access vlan` under a review line, unless
   another record of the interface states its untagged VLAN (a native
   VLAN, or an access VLAN), which the line would take back.  AOS-S,
   told VLAN by VLAN, asks of the output's member lists: a name tagged
   somewhere, untagged nowhere and on no line of VLAN 1 is taken out
   of VLAN 1 with `no untagged`.
   `tests/unit/migration/test_a_trunk_says_none_nothing_or_all.py`
   fails for a public codec that is neither in the table nor named,
   with its reason, in that module's `NO_ALLOWED_LIST`; and a codec
   that starts to write a trunk's VLANs fails
   `test_a_vlan_left_out_stays_out.py` until it is listed there, and
   then the first module until it has a reader for the new target's
   text.  `test_the_list_holds_the_native_vlan.py` fails for a codec
   that is in one of the two trunk tables and not the other, and
   wants a reader of its own for the new grammar and a row in its
   hand-written table.
   **And write no VTEP source that no record states.**  The tree
   holds none when the source config states none, when the
   operator's map dropped it, and when the overlay is L3 VNIs only.
   Where the target's VTEP stanza has a source line, write
   `no_vtep_source` (`_helpers.py`) in its place, never a default
   loopback; `tests/unit/migration/test_a_vtep_source_is_not_invented.py`
   reads every public codec's output for a source line nothing
   states, and holds each renderer that writes the review line to
   it, typed by hand.
4. **Write `probe()`** using 2-3 discriminating structural markers
   unique to your vendor's wire format.  A probe — and everything
   `parse` does — reads whatever was pasted, so its cost has to fit the
   text's length.  Five shapes have each shipped and been mended (the
   page of that Hard Rule of `AGENTS.md`,
   [`docs/hard-rules/untrusted-text-cost.md`](../../../docs/hard-rules/untrusted-text-cost.md),
   has them): under `re.MULTILINE` write
   `^[^\S\n]+keyword`, never `^\s+keyword` (`\s` crosses newlines); a
   value before trailing white space is `(\S(?:.*\S)?)\s*$`, never a
   lazy `(\S.*?)\s*$`; a trailing number is `(?<!\d)(\d+)$`; lines
   gathered into one are joined once, not added to a string line by
   line; and a handler that needs a record an earlier line made finds
   it by key (`GrowingIndex`, below), never by reading the list —
   `next(...)`, `any(...)`, `name in a_list` — once per line.
   `tests/unit/migration/test_a_pattern_reads_one_line.py` fails for
   a pattern applied to a whole text under `re.MULTILINE` whose white
   space is `\s` -- it is `[^\S\n]`, white space on the line -- and
   `tests/unit/test_untrusted_text_cost.py` builds texts from
   every pattern of the codec and times its `probe` and `parse`, and
   needs a small capture under `tests/fixtures/` that detection gives
   to the new codec.  Then run `python tools/stanza_cost_search.py
   --codec <name>`: it writes every line and block of the codec's
   captures many times over, which no test does.

   And what a text EXPANDS to is counted, which is the codec's to do in
   two places (`netcanon/migration/limits.py`; the Hard Rule in
   `AGENTS.md` has the reasons).  **An expander charges before it
   makes**: where a token becomes many entries — a range of VLAN ids
   or of ports, a keyword for "every", a list copied onto every member,
   a list of gateways that is a route each — count what is about to be
   made on the line before it is, with what the config wrote, which a
   refusal quotes: `charge("vlan_ids", high - low + 1, token)`,
   `charge("routes", len(gateways), destination)`.  **A loop over lines
   looks at the deadline**: `for line in ticked(raw.splitlines()):`,
   and `tick()` as the first statement of a `while` that walks by
   index.  Nothing else is the codec's: the meter is opened round its
   `parse` and `render` by `CodecBase`, an interface is counted by the
   model, and the finished tree and the output are counted at the
   boundary (a renderer that writes XML also counts while it builds:
   `_xml_text.py`, below).  The tests that fail if either is forgotten, all in
   `tests/unit/migration/test_limits.py`:
   `test_every_loop_over_lines_is_ticked`
   (reads the source of every module here);
   `test_a_parse_past_its_deadline_is_stopped` (runs over
   every public codec, and needs the synthetic capture under
   `tests/fixtures/synthetic/<codec>/`);
   `test_every_run_of_entries_has_its_answer`
   (a new `range(...)`, slice of `VLAN_IDS` or `vlan_id_run(...)` goes
   in its table, as `charged` or with what bounds it); and, for a
   reader of VLAN id lists, add its stanza to `WIDE` there — a parser
   whose expander does not count is refused only when its tree is
   finished, and that test tells the difference.  A broad `except` in a
   parser names `LimitExceeded` before it
   (`test_no_broad_handler_swallows_a_refusal`).
5. **Fill in `capabilities._CAPS`** listing every canonical xpath your
   parse/render actually handles (not aspirational — just what works).
   `classify` is an exact-string match and a path no list names is
   `supported`, so what the render does NOT write has to be declared,
   leaf by leaf: a path it has no form for, and every field of a
   record it declares unsupported, in `_NOT_RENDERED`; a path it
   writes only in some cases, or a record it writes without the
   field, in `_DROPPED`.
   `tests/unit/migration/test_a_supported_path_is_written.py` renders
   the smallest tree for each walkable path onto every public codec,
   reads it back with the codec's own parser, and fails for a path the
   matrix calls `supported` that does not come back; a line the parser
   does not read back but may be right is pinned in its `KNOWN_OPEN`.
   It cannot tell whether the DEVICE takes a line its parser reads back
   from where it was written: check the vendor's documentation for each
   form you write (FortiOS IPv6 VRRP and Junos IPv6 VRRP were each
   written in a place the device does not take it, and read back from
   the same place).
6. **Add real fixtures** under `tests/fixtures/real/<vendor>/` with
   provenance in `tests/fixtures/real/NOTICE.md`.  The harness at
   `tests/unit/migration/test_real_captures.py` picks them up automatically.
7. **Fix what the harness surfaces** — real captures reliably expose
   grammar you didn't anticipate.  See the "Bugs surfaced" column in
   `tests/fixtures/real/RESULTS.md` for historical examples (every
   codec surfaced 0-2 bugs on first real-capture contact).
8. **Cross-codec smoke test** — add your codec to the parametrised
   matrix in `tests/unit/migration/test_cross_codec_matrix.py`.  This
   catches canonical-representation drift between codecs.

---

## Canonical fields — adding new ones

Each field on `CanonicalIntent` / `CanonicalInterface` /
`CanonicalVlan` etc. needs per-codec parse + render wire-through.  See
`docs/adding-a-canonical-field.md` at the repo root for the MTU
wire-through as a worked example.

Rule of thumb: one feature, one commit touching every bidirectional
codec (12 currently shipped — see `RESULTS.md` for the live roster).
The Tier 2 wire-throughs (SNMP
v1/v2c + v3 USM, LAGs, local_users, DHCP, RADIUS, MTU) each landed as
a single commit per feature with regression tests in a dedicated
`test_<feature>_wire_through.py` file.

---

## Cross-codec shared utilities

Codecs are NOT siloed.  Some concerns are vendor-agnostic and live
in shared sibling modules at the migration-package root.  When
authoring a new codec, import from these instead of re-implementing
the policy locally:

* **`netcanon/migration/_user_secrets.py`** — cross-vendor
  hash-portability policy.  Public API: `classify_hash(hashed)`,
  `is_migratable(hashed, target_vendor)`, `format_review_comment(
  user_name, algorithm, comment_syntax, target_label)`,
  `holds_no_secret(hashed)`, `format_empty_hash_comment(user_name,
  comment_syntax, target_label)`, and `weak_hash_warnings(users,
  rendered, target_label)`, which the pipeline calls after the render
  (no codec does): a warning for each account the rendered output
  carries an MD5 crypt for.  Each target codec asks
  `holds_no_secret()` first and writes `format_empty_hash_comment(...)`
  in place of an account that has no password; then calls
  `is_migratable()` before emitting a password line, and on a miss
  emits a `format_review_comment(...)` line in the appropriate
  per-codec syntax (`hash` / `semicolon` / `slash` / `xml` /
  `exclamation`) in place of the account.  NEVER fall back to
  plaintext (would leak the hash literal as the password).  A codec
  that renders users states `local_user_target_label` in its class
  body; the base class's `render_warnings` then warns of each account
  with no password, and of each whose password the codec's
  `takes_password` refuses -- the question its renderer asks, which
  is `is_migratable()` unless the renderer asks otherwise and says so
  there (Junos) (`test_no_target_writes_an_account_with_no_password`
  in `tests/unit/migration/test_an_account_with_no_password.py` fails
  for a codec in `_USER_RENDERING_TARGETS` with no warning or no
  review line).
  Per-target accepted-algorithm sets live in
  `_TARGET_ACCEPTS[<vendor>]`, and a typed password (`plaintext`) is
  in a target's set only where the target has a line that takes one:
  a new user-rendering codec goes in `_TYPED_FORM` in
  `tests/unit/migration/test_a_typed_password_is_not_a_hash.py`.

* **`netcanon/migration/_roles.py`** — a local user's role crosses
  only between two codecs of one platform.  Public API:
  `same_platform(source_vendor, target_codec)`, `own_role(user,
  source_vendor, target_codec)` (the source's role where it may be
  written, else `""`), `below_admin(user, source_vendor,
  target_codec)`, `format_below_admin_comment(user, target_codec,
  comment_syntax)`, `below_admin_warnings(users, source_vendor,
  target_codec, target_label)`, `BELOW_ADMIN_WHY`.  A codec that
  renders users writes `own_role(...)` where it is not empty and
  otherwise chooses one of its built-in roles from
  `privilege_level`; a target with no built-in role below an
  administrator goes in `BELOW_ADMIN_WHY` and writes the review line
  and the warning in place of such an account.  A parser records
  the role its config names, or none -- never one made up from the
  privilege level.  The roles of a new platform that hold every right
  go in `FULL_RIGHTS_ROLES` (none is a row too): an account at
  privilege 15 in any other role is level 1 on another platform.  And a
  parser reads what else its config says to limit an account, or leaves
  the account out with a row: each such form is an entry of `LIMITS` in
  `tests/unit/migration/test_an_administrator_has_every_right.py`,
  which writes it for every target.  A new user-rendering codec goes in `BUILT_IN`
  (and, if it keeps its own platform's role, `KEEPS_ITS_OWN`) in
  `tests/unit/migration/test_a_role_is_the_platforms_own.py`, which
  reads every target's output as text and fails for a foreign role
  or an account below an administrator written as one.

* **`netcanon/migration/_comments.py`** — a value written into a
  comment stays in it.  Public API: `comment(text, syntax)` (the
  comment with its delimiters) and `comment_text(text, syntax)` (the
  text alone, e.g. for an `ET.Comment`).  A comment that ends at a
  terminator (`slash` `/* */`, `xml` `<!-- -->`) is ended by a value
  that holds it, and what follows is configuration; the helper breaks
  the terminator where it stands.  Build every comment that carries a
  value of the tree through it (both `format_review_comment` helpers
  do); a new codec goes in `SYNTAX_OF` there, which says how a comment
  is written that no renderer has a place for (an interface the port
  translator left out), and in `_COMMENT_FORMS` in
  `tests/unit/migration/test_a_value_stays_in_its_comment.py`, which
  also reads the source for a block comment built anywhere else.

* **`netcanon/migration/_radius_secrets.py`** — cross-vendor RADIUS
  shared-secret portability.  Public API:
  `classify_radius_secret(value, source_vendor)`,
  `radius_secret_is_migratable(value, source_vendor, target_vendor)`,
  `unwrap_native_secret(value)`, `format_review_comment(host, ...)`.
  Every codec rendering `CanonicalRADIUSServer.key` MUST call the
  gate: only a plaintext secret crosses a vendor boundary, and a
  FortiGate `ENC` blob is encrypted under its own device's key.
  On a refusal, still emit the server record and add a review
  comment — the operator needs to see the half-configured server.
  A new rendering codec goes in `_TARGET_ACCEPTS` here AND in
  `_RENDERING_TARGETS` in
  `tests/unit/migration/test_radius_secret_portability.py`, and sets
  `writes_radius_servers = True`, so that the base class's
  `render_warnings` warns of each secret `refuses_radius_secret`
  refuses (`refused_secret_warning(...)`).

* **`netcanon/migration/_usm_keys.py`** — SNMPv3 USM key
  portability.  Public API: `classify_usm_key(value, source_vendor,
  kind)`, `usm_is_migratable(...)`, `user_usm_is_migratable(user,
  source_vendor, target_vendor)`, `user_usm_kind(user,
  source_vendor)`, `usm_warning(user, source_vendor, target_label)`.
  A localised key belongs to the device that made it; across vendors
  only a passphrase crosses.  A codec that renders SNMPv3 users asks
  a module function `refuses_snmpv3_user(user, source_vendor)` of
  each user, writes a review line in place of one it refuses, and
  returns the same function from the codec's `refuses_snmpv3_user`,
  so that the base class's `render_warnings` warns of the same users
  (`test_a_credential_review_line_has_its_warning` in
  `tests/unit/migration/test_a_render_warning_holds_the_job.py`
  fails for a target whose review lines and warnings disagree).
  `protocols_lacked(user, auth, priv)` names each protocol of a user
  that the target's own two tables (canonical protocol → the word the
  target writes) do not hold; a renderer writes such a user as a
  review line, never with another hash or cipher in its place.

* **`netcanon/migration/_vrrp_keys.py`** — which key of a VRRP or an
  HSRP group another platform can be given.  Public API:
  `typed_key(authentication)` (the scheme and the key of one held as it
  is typed, or `None`), `stored_by_junos(authentication)`,
  `key_of_junos(kind, value)`, `why_not_written(authentication,
  target_label)`.  A codec that writes `CanonicalVRRPGroup.authentication`
  writes what `typed_key` gives, in its vendor's own statement, and a
  `review(...)` comment for anything else, never with the value; a
  parser that meets a key in a form its device encodes leaves it out in
  a row.  A new codec goes in `_WRITTEN`, `_NO_STATEMENT` or `_NO_GROUP`
  in `tests/unit/migration/test_a_vrrp_key_is_carried_as_typed.py`,
  which fails for one in none of them.

* **`netcanon/migration/_one_value.py`** — a credential or an
  account's name is written as ONE value of the place it goes, or not
  at all.  Public API: `splits(value)` (not one word of a
  word-at-a-time CLI: white space or a `"`), `breaks_its_quotes(value)`
  (cannot stand between quotes on a grammar with no escape, AOS-S),
  `left_out(what, target_label)` (the review line's text; `what` must
  not hold a secret).  A renderer writing a password, community,
  SNMPv3 user or FHRP key asks before it writes, and leaves the record
  out (never alters it) where the value would not be one value; where
  its target quotes, it escapes as the platform documents.  A new
  line-grammar codec is judged by
  `tests/unit/migration/test_a_secret_is_one_value.py` with no entry
  of its own (it walks `list_public_codecs()`); a target that quotes
  goes in that module's `_QUOTES` with the escape it documents.
  For what is not a secret: `one_value_tree(tree, target_label, names=,
  addresses=, unread_text=, no_escape=, test=)`, called once at the top
  of `render_intent`, before the first line, with the fields the
  renderer writes as one word; it returns the tree to write and the
  review lines, which the renderer puts at the top of its output in
  its own comment form.  `one_word(name)` is the one word a name is
  written as.  A new line-grammar codec is judged by
  `tests/unit/migration/test_a_name_is_one_word.py` with no entry of its
  own; a place of its grammar that reads to the end of the line goes in
  that module's `_REST_OF_LINE`, from a vendor page or a committed
  capture that prints such a line, and a target that
  quotes in some places only, in `_QUOTED_PLACES`.
  Every review line `left_out` and `one_value_tree` make for a value
  left out or written otherwise is also a warning of the job that is
  rendering (`said_while_rendering` in `_said.py`, which `run_plan`
  opens around `render`), and holds it `partial`: write each line they return, and
  make none you do not write.  The line that writes a text as it
  stands and asks for a check on the device is not a warning.
  Guarded by `tests/unit/migration/test_a_value_said_holds_the_job.py`,
  which walks `list_public_codecs()`.

* **`netcanon/migration/_said.py`** — a `review:` line a renderer
  writes for a loss is a warning of the job.  Public API:
  `review(why, where="")` returns the words to write after the
  renderer's own `review:` marker and adds `Review: <where> -- <why>.`
  to the job that is rendering; `review_line(place, why)` is
  `<place> -- review: <why>`, said the same way;
  `said_while_rendering()` is what the pipeline opens around `render`.
  A renderer that leaves a record out, or writes it otherwise, for a
  reason of its own makes the line's words through `review` and keeps
  its comment marker, so that the output is the same text; a doubt
  that writes what the source holds (a check to make on the device, a
  note for an edit there), and a line its `render_warnings` already
  says, do not.  A new codec is judged by
  `tests/unit/migration/test_a_review_line_holds_the_job.py` with no
  entry of its own (it walks `list_public_codecs()` and reads every
  call of `review` from the source): a new call needs an input that
  reaches it -- a committed capture, or a tree in that module -- and a
  new doubt, or a line said another way, its words typed there.

* **`netcanon/migration/codecs/_snmp_reach.py`** — what is left out
  where a source limits the whole of SNMP in a form the tree does not
  hold.  A parser reads its platform's statement and calls
  `users_left_out` (the users, and every trap host sent as one),
  `agent_in_another_vrf` or `agent_off`, each of which changes the
  `CanonicalSNMP` in place and gives the row; its communities go
  through `Communities.set_aside` with one of the reasons here.  Read
  the statement after the last line, once the trap hosts are in the
  tree.  A platform whose printout leaves out a default states "off" by
  saying nothing (FortiOS, RouterOS).  A new form goes in `LIMITED` in
  `tests/unit/migration/test_a_limit_on_snmp_is_not_lost.py`, beside
  the same text without it.

* **`netcanon/migration/_filters_in_use.py`** — the rows that say which
  packet filter a source has in use, and where
  (`filters_in_use_cli`, `filters_in_use_junos`, `vyos_filter_in_use`,
  `VyosBaseChains`), and `rules_in_force`, the row of a table of rules
  that applies without being put anywhere.  The detectors below call it
  and mark each row through `filter_rows`: a filter in force that is in
  no output holds the job.  A new codec whose platform binds a filter to
  a port, a line or the control plane gives its statement there; one
  whose rules stand in a table counts those in force in its parser.
  Either way a config with its rows goes in
  `tests/unit/migration/test_a_filter_in_use_is_named.py`, and the form
  in `test_a_filter_in_force_holds_the_job.py`, which holds
  `docs/CAPABILITIES.md` to the forms that are read.

* **`netcanon/migration/_tier3_detection.py`** — Tier-3 stanza-header
  detection.  One `detect_tier3_sections_<vendor>(raw)` per source codec
  (`iosxe_cli`, `iosxe_xml` [no-op], `fortios`, `junos`, `routeros`,
  `opnsense`, `nxos`, `iosxr`, `aoscx`, `vyos`) — see the module for the
  authoritative set.  Each codec's
  `parse()` calls the matching detector and stamps the result onto
  `CanonicalIntent.dropped_tier3_sections` so the migrate page can
  surface the silent-drop in a "Detected in source but not translated"
  banner.  (Junos: the detector is given the set-form the parser
  read, not the text as it came; and `left_out_rows` makes the rows
  for statements the parser read and left out, which
  `is_left_out_row` tells from a section.  The IOS-XE CLI, IOS XR and
  OPNsense parsers add rows of their own: a left-out row for an IOS
  XR `interface preconfigure` stanza, which the router holds and
  does not run, and a section row for an `interface range` header
  and for a `<dhcpd>` zone that has no device, whose pool is left
  out.  The OS10, Arista EOS, Cisco NX-OS, Aruba AOS-CX, Cisco
  IOS XR, Aruba AOS-S and Cisco IOS-XE CLI parsers add a row for
  each kind of line in column 0 that no reader of them takes, and
  one, made by `no_command_row`, that counts the lines that begin
  with no command they know; `is_no_command_row` tells that one
  apart, as any text that is not a config gives it.  All are made by
  `unread_top_level_rows`, given the parser's own readers, its
  command words and the words whose second word names a command
  (`command_label`): a parser of another IOS-like grammar that
  wants the same asks it the same way.  The RouterOS parser, whose
  lines are in menus rather than stanzas, adds a row for each menu
  that has lines and that no handler of it reads, and the same
  counting row for the lines in no menu, by `unread_menu_rows`.  The
  FortiOS parser adds a row for each `config` block at the top that
  no reader of it takes, a row made by `no_block_row` that counts
  the statements in no block, and one made by `closes_nothing_row`
  that counts the `next` and `end` lines that close nothing open, by
  `unread_block_rows`; `is_no_command_row` knows those two too.  The
  VyOS parser adds a row
  for each node in the top two levels that no reader of it takes, and
  a row made by `no_node_row` that counts the lines in no node, by
  `unread_node_rows`; it puts the detector's rows in itself, from the
  curly-brace text, so that a `set` form's lines are counted as they
  were written.  The Junos parser adds a row for each statement, at
  the top or in a group that is applied there, that no reader of it
  takes -- `set` and the path down to the first word no reader takes
  -- and a row made by `no_level_row` that counts the lines in no
  hierarchy level, by `unread_level_rows`; it classifies a statement
  when it reads it, against its tables `_TOP_LEVELS` and `_READ`, so
  a new handler of a path goes in `_READ` in the same change, and what
  a reader takes of a statement under such a path goes in `_BELOW` in
  `unread_below.py`, with an example in the tests' own table that
  moves the tree.  A
  hierarchical text's lines are numbered as it was given.  The
  OPNsense parser adds a row for each element at the top of the
  document, under `<system>` and under `<OPNsense>`, that no reader of
  it takes -- its path, `<tag/>` for the last tag where nothing of the
  path holds anything -- by `unread_element_rows`, against its tables
  `_READ`, `_READ_ANYWHERE` and `_READ_UNDER`, so a new reader of an
  element goes there in the same change; it puts the detector's rows
  in itself, keeping one only for a tag its walk did not meet.  Each
  of its readers also names the children it takes (a `_*_TAKES`
  table) and registers each element it reads, and every other child
  of such an element is a row by its path (`_what_readers_skip`),
  bounded with the rows above: a reader that starts to take a child
  adds it to its table in the same change.  The IOS-XE NETCONF parser
  makes such rows too, by `unread_element_rows`: each element above
  the interfaces and the native SNMP it reads, and each child below an
  interface that no reader takes, against the table `_TAKES` in
  `cisco_iosxe/not_read.py`, which says of each kind of element which
  children its reader takes (all, the first or the last of a name); a
  reader that starts to take an element adds it there in the same
  change.  A place that states a static route has a row of its own that
  holds the job, by `cisco_iosxe/static_routes.py`, which a reader of
  static routes would replace.)  A
  row shows a path
  and never a value: a detector's
  whole-line label is cut after a word that names a secret
  (`_shown_label`), so a new pattern that takes a whole line needs no
  cut of its own, and a row a parser makes itself must not copy a
  line's value -- `tests/unit/migration/test_a_row_holds_no_secret.py`
  plants a secret in each grammar's lines and looks in every row.
  Output is NOTIFICATION-ONLY — never read by render or any
  transform.  Patterns target stanzas the canonical schema doesn't
  model (firewall, NAT, QoS, route-maps, crypto/IPsec, OPNsense filter
  / NAT / VPN XML); supported stanzas are deliberately excluded so the
  banner doesn't lie about what was dropped.

* **`netcanon/migration/_naming.py`** — naming-value sanitisation.
  Public API: `sanitise_hostname(name, separator="_")`.  Some target
  CLI parsers (Arista EOS, Cisco IOS-XE) reject whitespace in
  hostname / domain / VRF-name tokens; the renderer collapses
  whitespace runs to `_` so the wire form round-trips.  Source state
  is preserved on the canonical model — sanitisation happens only at
  the wire boundary.

* **`netcanon/migration/_one_line.py`** — a value is written on one
  line.  Public API: `one_line_each(tree)` (the pipeline's, after the
  transforms: each run of line breaks as one space, in place, and the
  places it did so, for the job's warnings), `first_line_break(tree)`
  (the check `CodecBase.render` makes: a tree that still holds a break
  is a `RenderError`), `LINE_BREAKS`.  A renderer needs to do nothing:
  it is never handed a value of more than one line, whatever the field,
  so it may put any value into its line as it stands.  A parser that
  reads a value of several lines (FortiOS between its quotes, the XML
  parsers) keeps it as it is; the layout is lost on the way out, and
  the job says where.  The same module keeps every control character
  out (`CONTROL_CHARACTERS`: Unicode's `Cc` but a tab and the
  breaks; and `BIDI_CONTROLS`, Unicode's `Bidi_Control`): `text_only_each(tree)` and `first_control_character(tree)`
  are the same two halves, and a parser that decodes an escape
  (RouterOS `\1B`) reads it as the character and leaves the rest to
  the pipeline.  A secret (`SECRETS`) that holds a break or a control
  character is left out before either mend (`secrets_left_out`): a
  renderer is never handed one with a space in its place.

* **`netcanon/migration/_snmp_clients.py`** — an SNMP community only
  the hosts of a list may query (a FortiOS record's hosts, a RouterOS
  community's `addresses`, a VyOS community's `network` and `client`,
  a Junos community's closed `clients` list,
  `CanonicalSNMPCommunity.clients`).  Public
  API: `without_restricted_communities(tree, writes)` (what
  `CodecBase.render` hands a target: the tree without each community
  whose list the codec's `writes_snmp_clients_of` does not write),
  `restricted_communities_said(tree, writes)` (the pipeline's warnings,
  one a community, by number), `paths_of(clients)` (what the walk
  names: `PATH` for a list, with `SEVERAL` for more than one network,
  `NONE` for an empty one and `IPV6` for one that holds an IPv6
  network), `is_network(text, version)` (what a codec asks of each
  entry before it says it writes a list), and `CLIENTS_NOT_WRITTEN`
  (the four `UnsupportedPath` a codec that writes no list declares,
  spread with `*`).  A renderer that writes a list overrides
  `writes_snmp_clients_of` to say which lists it writes, writes every
  network of each, its parser reads them back in the same change, and
  its matrix declares unsupported only the shapes it does not write
  (RouterOS: `SEVERAL`, `NONE` and `IPV6`; FortiOS: `IPV6`; VyOS:
  `NONE`); a renderer that writes none need do nothing, since it is
  never handed such a community.

* **`netcanon/migration/_logins.py`** — an account whose login a
  remote server checks (a FortiOS admin with `set remote-auth enable`,
  `CanonicalLocalUser.remote_login`).  Public API:
  `format_remote_login_comment(user, comment_syntax, target_label)`
  (the review line in the account's place), `why_not_local(user)` (its
  reason, for a renderer with a comment of its own: AOS-S),
  `remote_login_warnings(users, target_label)` (the job's warnings;
  the default `CodecBase.render_warnings` calls it) and
  `REMOTE_LOGIN_NOT_WRITTEN` (the `UnsupportedPath` every codec
  declares, spread with `*`).  A codec that does not write from where an
  account may log in (`CanonicalLocalUser.allowed_from`) declares
  `ALLOWED_FROM_NOT_WRITTEN` too, and the default
  `CodecBase.render_warnings` says each such account
  (`login_hosts_warnings`); one that writes it sets
  `login_hosts_held` to how many networks one account has room for
  (`None` for any number: FortiOS; 1: RouterOS), leaves an account of
  more out (`format_login_hosts_comment`), and the default then
  says each account whose limit is not in the output all the same
  (`CodecBase.keeps_login_hosts`).  A renderer of local users asks
  `user.remote_login is not None` BEFORE it asks for the password,
  which is a backup, and writes the line and no account.

* **`netcanon/migration/_disabled_accounts.py`** — an account the
  source holds disabled (`CanonicalLocalUser.disabled`: RouterOS
  `disabled=yes`, VyOS `disable`, OPNsense `<disabled>`).  Public API:
  `without_disabled_accounts(tree, writes)` (the tree a target is given,
  without each such account it does not write as disabled, and with the
  row that counts them; the pipeline, the sanitiser and the boundary of
  every `render` call it) and `its_own_disabled_account(user,
  source_vendor, codec)` (an account of the codec's own platform whose
  password it writes).  A renderer that writes the flag overrides
  `writes_disabled_user(user, source_vendor)`, writes the account
  disabled for every account it says yes to, and its parser reads the
  flag back in the same change; a renderer that writes none need do
  nothing, since it is never handed such an account.  A parser puts a
  locked account into the tree with the flag set, never as a row and
  never without it.

* **`netcanon/migration/_time_zones.py`** — a time zone by its name in
  the tz database.  Public API: `zone_name(written)` (the tree's name,
  or `None` for a value of another shape), `junos_zone(written)` and
  `junos_written(name)` (Junos's `GMT±N` as the database's
  `Etc/GMT±N`, and back), `opnsense_written(name)` (UTC as `Etc/UTC`),
  `unread_zone_row(path, why)` (the row for a zone a config states in
  a form that is not read; it names the path, never the value), `UTC`.
  A parser reads its platform's statement through `zone_name` (or a
  wrapper of it) and appends the row where it returns `None`; a
  renderer writes the name in its own grammar.  A codec that does both
  declares `/system/timezone` supported, and joins `WIRED` in
  `tests/unit/migration/test_time_zones.py` with a reader of its
  grammar there.

* **`netcanon/migration/_long_numbers.py`** — a number is read only
  where Python reads one.  Public API: `first_long_run_line(text)`
  (the check `CodecBase.parse` makes: a text that holds a run of more
  digits than `sys.get_int_max_str_digits()` is a `ParseError` naming
  the line) and `first_long_run(tree)` (the check `CodecBase.render`
  makes, naming the field).  A codec needs to do nothing: a parser may
  convert any run of digits its patterns take, and a renderer any run
  in a name it is handed.

* **`netcanon/migration/_vlan_parents.py`** — a VLAN interface whose
  parent the target has no form for.  Public API:
  `vlan_parents_lost(tree, target)`, which `run_plan` calls.  A codec
  whose renderer writes a VLAN interface on the interface it rides on
  sets `writes_vlan_parent = True` in its class body (RouterOS,
  FortiOS, OPNsense) and calls nothing; on every other target, each
  parent of a VLAN interface whose VLAN no port of the tree carries is
  said in a warning.  `test_a_vlan_parent_lost_is_said.py` holds the
  flag to what the renderer's output gives back to its own parser.

* **`netcanon/migration/_vlan_labels.py`** — a VLAN's label as its
  name.  Public API: `vlan_labels_as_names(tree, interface_names=None)`,
  `label_is_its_name(vlan, interface_names)`, `vlan_labels(tree)`,
  `NAMES_A_VLAN_AFTER_ITS_INTERFACE`.  A renderer whose VLAN is an
  interface (RouterOS, FortiOS) asks `vlan_labels` for each VLAN's
  label and writes it as the interface's where the interface states
  no description; a parser that names every VLAN after its interface
  is in the set, which a test holds equal to the parsers that do so
  on the committed captures.  A codec whose VLAN has
  only a name sets `vlans_have_only_a_name = True` in its class body
  and calls nothing: `run_plan` and `CodecBase.render` apply the rule
  (a VLAN named after an interface of the config, or not named, is
  written with its description as its name).  A public codec that
  leaves the flag `False` is named, with its reason, in
  `NOT_NAME_ONLY` in
  `tests/unit/migration/test_a_vlan_label_is_its_name.py`, which fails
  for one that is in neither.

* **`netcanon/migration/_bonds.py`** — what a LAG's mode asks of its
  peer.  Public API: `ACTIVE_BACKUP`, `active_backup_review(lag_name)`
  (the text of the review line, without the comment marker),
  `active_backup_warnings(lags)`.  A parser reads its platform's bond
  or aggregate mode into `active` / `passive` (LACP), `static` (the
  peer groups its ports too) or `active-backup` (the peer needs no
  aggregate), from the vendor's own page.  A renderer that has a bond
  needing nothing of its peer writes it and states
  `active_backup_written_as = "itself"` in its class body; a target
  with none writes a static aggregate with `active_backup_review(...)`
  beside it in its comment syntax and leaves the attribute at its
  default `"static"`, so that the base class's `render_warnings` warns
  of each such LAG whose members it writes into the aggregate
  (`aggregate_written_for`, True unless the codec says otherwise:
  EOS and OS10 write a member's `channel-group` only for a LAG name
  they read, and answer from the function their renderer writes by).
  A codec that overrides `render_warnings` without calling the base
  calls `active_backup_warnings` itself, over the LAGs
  `aggregate_written_for` passes, as AOS-S does.
  `tests/unit/migration/test_a_bond_needs_of_its_peer.py`
  holds the attribute to the output, and a new public codec needs a
  reader of its grammar there.

* **`netcanon/migration/codecs/_helpers.py::VRRP_VERSION_NOT_STATED`**
  — the VRRP version a group runs where its config states none, by
  codec: 2 on `cisco_iosxe_cli` (a group of the classic form, in a
  config with no `fhrp version vrrp v3`), on `cisco_nxos` (a
  group of `feature vrrp`) and on `arista_eos` (a group with an IPv4
  address; the parser gives a group of IPv6 addresses alone 3,
  whatever it states, since EOS's IPv6 runs version 3 alone), 3 on
  `mikrotik_routeros` (a group of an export of RouterOS 7), `None` --
  not established -- on every other codec.  `cisco_iosxe` (NETCONF) fills 3 for every group of a
  document that holds a group of IPv6 and says it is IOS-XE's,
  whatever its row says: IOS-XE runs one version for the device, and
  only version 3 has IPv6.  The vendors' sentences are in the
  comment above it.  A renderer leaves a
  version out only where its own parser reads the same value back
  (RouterOS 7 to RouterOS 7, version 3), or where its target has no
  statement for it: Junos writes `protocols vrrp version-3` for every
  group where as many state 3 as state 2, or more, and nothing for
  version 2, its
  path declared `lossy`; EOS writes `vrrp <id> ipv4 version 3` for a
  group of version 3 that has an IPv4 address, and nothing for
  version 2, its path declared `lossy` for a group of both families,
  whose IPv6 addresses EOS runs in version 3.  Held by
  `tests/unit/migration/test_vrrp_version_not_stated.py`.

* **`netcanon/migration/_route_distances.py`** — what a static route
  that states no distance has for one.  Public API:
  `ROUTE_THAT_STATES_NO_DISTANCE`, `NOT_ESTABLISHED`,
  `fill_unstated_distances(tree, codec_name)`.  A parser calls
  nothing: `CodecBase.parse` gives a next hop that states no distance,
  beside one of its destination that states one, the source
  platform's default from the table.  A new codec that reads static
  routes adds its row, with the vendor's sentence beside it, or
  `NOT_ESTABLISHED` where no vendor page states the default; one that
  reads no distance is named, with its reason, in `NO_DISTANCE` in
  `tests/unit/migration/test_a_route_keeps_its_distance.py`, which
  fails for a public codec that is in neither, and needs a text of
  its grammar in that module's `SOURCES`.

* **`netcanon/migration/_global_table.py`** — the VRF name by which a
  platform calls its global table.  Public API: `GLOBAL_TABLE`,
  `without_the_name_of_the_global_table(tree, codec_name)`.  A parser
  gives a port or a route the VRF its line names and calls nothing:
  `CodecBase.parse` takes the name of the global table off.  A new codec
  whose platform has such a name adds its row, with the vendor's
  sentence beside it, and a config with and without the name to `SAME`
  in `tests/unit/migration/test_the_vrf_default_is_the_global_table.py`;
  any other is named, with its reason, in `NO_NAME_FOR_IT` there, which
  fails for a public codec that is in neither.  A reader of servers,
  which the tree holds no VRF for, decides at its own line.

* **`netcanon/migration/_primary_address.py`** — which IPv4 address of
  an interface, or of a VLAN, is its primary one.  Public API:
  `SAYS_SECONDARY`, `LOWEST_IS_PRIMARY`, `lowest(addresses)`,
  `primary_address_first(tree, codec_name)`.  A parser marks
  `is_secondary` where its platform says so and calls nothing:
  `CodecBase.parse` puts the primary address first and, for a codec
  that is not in `SAYS_SECONDARY`, marks the others.  A renderer
  writes its platform's word from the mark, or by position.  A new
  codec whose platform has a word for an address that is not the
  primary one goes in `SAYS_SECONDARY`, and every new codec gets a
  text of its grammar in `SOURCES` and a reader in `READERS` in
  `tests/unit/migration/test_one_primary_address.py`, which fails for
  a public codec that has no reader.

* **`netcanon/migration/_routing_instances.py`** — one record for
  each name of a routing instance.  Public API:
  `one_record_per_name(instances)`, `with_one_record_per_name(tree)`.
  A parser and a renderer call nothing: `CodecBase.parse` makes the
  records of a name one before it returns the tree, and
  `CodecBase.render` before the codec's own render.  A new codec
  that reads VRFs adds a text of its grammar -- the VRF in two
  stanzas and in one, and what the device holds -- to `SOURCES` in
  `tests/unit/migration/test_a_vrf_stated_twice.py`.  One that reads a
  VLAN's EVPN instance keeps it by the VLAN's id and calls
  `name_vlan_instances(tree, {vlan id: record})` when the config has
  been read; one that writes it asks `vlan_of_an_instance(name,
  {VLAN name: id})` for the VLAN.
* **`netcanon/migration/_stated_twice.py`** — each entry of a list
  once.  Public API: `each_entry_once(record)`, and
  `each_entry_once_said(tree)`, which also adds the `stated twice:`
  row (`stated_twice_row`) to `dropped_tier3_sections`.  A parser
  calls nothing: `CodecBase.parse` applies the second to the tree
  before it returns it.  A new codec adds a text of its grammar with its statements
  written twice and once to `SOURCES` in
  `tests/unit/migration/test_an_entry_stated_twice.py`.

* **`netcanon/migration/canonical/transforms.py::project_switchport_to_vlan`**
  — projects per-iface switchport state (`switchport_mode`,
  `access_vlan`, `trunk_allowed_vlans`) back into VLAN-centric
  `vlan.tagged_ports` / `vlan.untagged_ports` lists.  Codecs whose
  parse loop populates per-iface VLAN membership but not the
  symmetric per-VLAN port lists call this as a parse post-pass for
  round-trip stability.  Currently called by `arista_eos`,
  `aruba_aoscx`, `aruba_aoss`, `cisco_iosxe_cli`, `cisco_nxos`,
  `dell_os10`, `juniper_junos`.  Helper
  internally guards the list of every id (`range(1,4095)`: Junos
  `vlan members all`, AOS-CX `vlan trunk allowed all`, a Cisco or
  Arista trunk that states no list) to avoid synthesising 4094 phantom
  CanonicalVlans: such a trunk goes onto the VLANs already declared.
  Left to itself it synthesises a VLAN for every VID a switchport
  mentions, so every caller that prunes hands it the set it keeps:
  `project_switchport_to_vlan(intent, keep=<the set below>)`.  With
  `keep`, no record is made and no port stamped for a trunk-allowed id
  outside the set — a trunk that states `1-4093` used to be 4,093
  records and stamps for the handful that were kept — and an id that is
  not a VLAN id is still handed to the record, so the parse still
  refuses it.  The six codecs that prune pass `keep=`
  (`grep -rn "keep=legitimate_vlan_ids" netcanon/migration/codecs`);
  `aruba_aoss`, which prunes nothing, passes none.

* **`netcanon/migration/canonical/transforms.py::switchport_declared_vlan_ids`**
  — the "legitimate VID" set the phantom-VLAN prune keeps: declared
  `vlan <N>` stanzas, every `access_vlan` / `trunk_native_vlan` (via the
  narrower `access_and_native_vlan_ids`, which is the primitive, not the
  thing to call), and the members of any `trunk_allowed_vlans` list no
  wider than `TRUNK_ALLOWED_SPECIFICITY_BOUND`.  Currently called by
  `arista_eos`, `aruba_aoscx`, `cisco_iosxe_cli`, `cisco_nxos`,
  `dell_os10`, `juniper_junos` — the six port-centric codecs.  The call
  pattern is fixed: snapshot the set BEFORE the projection, hand it
  over (`project_switchport_to_vlan(intent, keep=legitimate_vlan_ids)`),
  and prune `intent.vlans` to it AFTER.
  A narrow trunk list is a specific operator declaration and its
  VLANs are real; only a WIDE one ("allow everything") synthesises
  nothing.  Excluding trunk members outright — the behaviour before
  2026-09 — silently dropped VLANs at parse time, which no render check
  and no cross-mesh cell could detect.  A new port-centric codec MUST
  adopt this; re-deriving a local keep-set is how the rule drifts.

* **`netcanon/migration/canonical/transforms.py::project_vlan_to_switchport`**
  — the symmetric direction.  Fills port-centric switchport state
  from VLAN-centric membership lists.  The AOS-S parser calls it at
  the end of `parse()`, once every port its lists name has a record
  (`synthesise_missing=False`).  The Arista EOS, Cisco IOS-XE CLI and
  Junos render paths call it too, with the default: for a tree that
  holds a port in a VLAN's list and has no record for it, it makes
  one.  **Do not rely on that from a parser.**  Every other render
  path writes a port — its VLANs and its LAG — from the port's own
  record alone, and the record the projection makes has no interface
  type.  **A parser gives a record to every
  port one of its lists names** (a VLAN's `tagged_ports` /
  `untagged_ports`, a LAG's `members`), and it is the record its own
  empty stanza makes, so that a config and its own rendering parse
  alike.  AOS-S is the worked example
  (`aruba_aoss/parse.py::_a_record_for_every_port_named`): its device
  prints an `interface` stanza only for a port with a setting of its
  own, so most ports of a real capture are named by the lists alone.
  `tests/unit/migration/test_vlan_members_reach_the_output.py` holds
  every public parser to it on the committed captures, and looks for
  each port's VLANs in the output of every target.

* **`netcanon/migration/canonical/transforms.py::project_svi_to_vlan`**
  — synthesises `CanonicalVlan` records from L3 SVI interfaces
  (`Vlan100`, `irb.100`, etc.) when the source-side parser
  populates the iface but not the corresponding VLAN.  Added in
  Wave 7c (commit `ce9725d`) as a shared helper after the same
  pattern emerged independently in multiple CLI codecs; currently
  called by `arista_eos` (and propagation to other CLI codecs is
  ongoing).  The `cisco_iosxe` NETCONF codec retains its own
  private SVI-absorption helper because its XML-shaped traversal
  doesn't match the shared CLI-oriented signature; aligning the
  two is a separate follow-up.

* **`netcanon/migration/canonical/transforms.py::synthesize_svis_from_vlan_l3`**
  — the other direction: an interface for each VLAN that holds an
  address on its record and has no interface of its own in the tree
  (the Junos parser folds an `irb` unit's address onto the VLAN it
  binds, and keeps no interface for the unit).  Called by the
  renderers that state a VLAN's address only on a VLAN interface
  (`arista_eos`, `cisco_iosxe_cli`, `cisco_nxos` and `aruba_aoscx`,
  each naming the interface its own way), and by `cisco_iosxr`, which
  has no VLAN interface and writes a `! review:` line for each.  An
  interface of the VLAN is recognised in any spelling (`Vlan10`,
  `vlan10`, `vlan 10`), and one typed `ianaift:l3ipvlan` under a name
  that says no VLAN by an address of the VLAN it holds, so a
  tree another codec parsed gets no second one, and the addresses
  after the first are marked `is_secondary`.
  `tests/unit/migration/test_a_vlan_records_address_is_written.py`
  reads the first four outputs as text and with their parsers.
* **`netcanon/migration/canonical/transforms.py::with_vlan_interfaces`**
  — the same interfaces, in a tree: for a renderer that writes a VLAN
  interface from its record in more than one place
  (`mikrotik_routeros`: `/interface vlan`, then `/ip address`;
  `opnsense`: the zone, then the device; `cisco_iosxe`).  The tree it
  is given is not changed, and is returned as it is where no VLAN
  needs one.
  `tests/unit/migration/test_a_vlans_address_is_on_its_interface.py`
  reads the three outputs, and names the targets that write such an
  address nowhere.

* **`netcanon/migration/canonical/transforms.py::ports_with_sub_interfaces`**
  — the interfaces another is a sub-interface of by its name
  (`Ethernet1` beside `Ethernet1.10`, `lag 1` beside `lag 1.201`).
  One rule for the walker, which yields
  `/interfaces/interface/address-beside-sub-interfaces` for such an
  interface that has an address of its own, and for the `aruba_aoscx`
  renderer, which writes no such address (HPE takes none there) and
  gives it in a `! review:` line: read off the names alone, so that
  the job and the output agree on any vendor's names.
  `tests/unit/migration/test_an_aoscx_sub_interface_states_its_tag.py`
  holds the two together, and makes the walker miss the path to see
  the job check fail.

* **`netcanon/migration/canonical/transforms.py::_natural_port_sort_key`**
  — natural-sort key for port-name strings (`1/1, 1/2, 1/10` rather
  than lex `1/1, 1/10, 1/2`).  Used by `project_switchport_to_vlan`
  and the Junos parser's port-list materialisation to guarantee
  cross-vendor list-order parity in `vlan.tagged_ports` /
  `vlan.untagged_ports`; by the AOS-S renderer for the names of its
  VLAN 1 lines (`_out_of_vlan_1`, `_tagged_in_vlan_1`); by the AOS-S
  parser for the order of the interface records it makes from the
  VLAN lists; and by the IOS-XE CLI renderer for the order of its
  interface stanzas.  Wave 7c (commit `87b2248`) added this as
  the systemic fix for cross-vendor lexical-order drift.

* **`netcanon/migration/canonical/port_names.py::rewrite_port_names`**
  — the port-name sweep: every place a canonical tree keeps a port
  name, written through a resolver.  The translator uses it, and so
  does a parser that finds one port under two names (AOS-S, whose
  device writes a LAG `trk1` and `Trk1`): a codec that has to rename
  a port everywhere calls this rather than walking the tree itself,
  so that it cannot be a field short of the translator.  Beside it,
  `key_by_the_configs_spelling` is the one rule for a rename-map key
  in another letter case; the translator and `run_plan_with_models`
  both apply it.

* **`netcanon/migration/codecs/_helpers.py::GrowingIndex`** — find a
  record, by key, in a list that grows while a config is parsed.  A
  handler runs once per line; one that reads through what the earlier
  lines made (`next(r for r in intent.routing_instances if r.name ==
  name)`) costs the square of the lines.  `GrowingIndex(lambda:
  intent.routing_instances, lambda ri: ri.name).get(name)` reads each
  record once, whoever appended it, and answers with the first of a key
  (or the last, `last=True`).  Used by the Arista, AOS-S and Junos
  parsers; make one per parse and hand it to the handlers that need it.

* **`netcanon/migration/codecs/_helpers.py::Uniques`** — append a value
  to a list unless the list has it, without reading the list.  For a
  list of ONE record that a line adds to — the addresses of one
  interface, the members of one LAG, the route targets of one VRF —
  where `if x not in lst: lst.append(x)` costs the square of the lines
  the record is given and `GrowingIndex` has nothing to index.
  `once.add(lst, x)` keeps first-seen order and drops a repeat, as the
  scan did; one `Uniques()` per parse serves any number of lists.  For
  values that cannot be hashed give a key: `once.add(vlan.ipv4_addresses,
  addr, address_key)` (`address_key` is beside it, for IPv4 address
  records).  Do NOT use it on a list that is reassigned or has entries
  taken out between two calls (an AOS-S VLAN's port lists, the lists
  the switchport projection stamps): keep a set or an insertion-ordered
  dict beside such a list instead.  Callers:
  `grep -rn "Uniques()" netcanon/migration/codecs`.  A new
  look-then-append fails
  `TestNoListIsLookedThroughThenAddedTo` in
  `tests/unit/test_untrusted_text_cost.py` until it is mended or listed
  there with the bound that makes it harmless.

* **`netcanon/migration/codecs/_helpers.py::VLAN_IDS`** and
  **`vlan_id_run(low, high)`** — every VLAN id as one shared tuple of
  ints, and a range of them as a list.  A parser that expands
  `2-4000` builds the list from these (`vlan_id_run(2, 4000)`, or
  `out.extend(VLAN_IDS[low:high + 1])`) and not from `range()`: the
  list is equal either way, and holds a pointer an id where it held a
  new int an id as well — a config can state a wide range on every
  port it has.  Used by `_parse_vlan_list` and `merge_trunk_allowed`
  here and by the Arista and Junos parsers' own expanders.
  **`sole_vlan_id(text)`** answers "does this list name exactly one id,
  and which" without making the list: a second pass over a line that
  another pass expands asks this, because a line expanded twice is
  counted twice (NX-OS did, for `vlan <range>`).

* **`netcanon/migration/limits.py`** — what one request may make, and
  for how long.  `charge(kind, n, where)` before an expander makes its
  entries; `distinct(kind, names, where)` where the same names made
  again are not more of the kind (the ports `1-48` tagged in 400 VLANs
  are 48 ports); `ticked(iterable)` / `tick()` in a loop over lines.
  `_helpers.charge_id_lines(...)` is for a renderer that writes every
  id of a port's allowed list (IOS-XE, EOS): it adds up the lines as
  the renderer will write them — nothing for a trunk of every VLAN,
  which is no line; the word for a trunk of none; else the ids, and
  `joined_ids_length` says how long a list is written out, without
  writing it; and the list a port that is not a trunk keeps, where
  the renderer says it writes one (`kept`) — and charges before the
  first character.  `text_ahead(n)` says that `n` more characters of
  output are coming, for a renderer that builds its output before it
  writes a line of it, and `written_so_far(length)` how long the
  output is while it is written: both hold it to the limit on the
  output's length and look at the deadline.
  Callers: `grep -rn "limits import" netcanon/migration`.  See
  `ARCHITECTURE.md` "Config limits".

* **`netcanon/migration/codecs/_helpers.py::TRUNK_THAT_STATES_NO_LIST`**
  — what a trunk carries when its config states NO allowed list, by
  codec: every VLAN on `arista_eos`, `aruba_aoscx`, `cisco_iosxe_cli`
  and `cisco_nxos`; none on `dell_os10` and `juniper_junos`.  The ONE
  place a platform's default is written; the vendors' sentences
  behind each row are in
  `docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md`.
  On a trunk a list means what it says — `[]` is no VLAN, every id is
  every VLAN — so "not stated" is resolved where the platform is
  known, by the parser, and nowhere else.  Its readers, all in
  `_helpers.py`:
  * **`TrunksByName(codec)`** — what the interfaces of one config
    state about their trunks, kept by the interface's NAME as the
    config writes it: each allowed line (`allowed_line`, or
    `allowed_is` where a line states the list outright), and that the
    port says it is a trunk (`mode_line` / `says_trunk`).  The parser
    hands it every record it makes (`made`) and calls `settle()` when
    the config has been read; each record then has its interface's
    list.  The key a stanza parser gives is `TrunksByName.key(<header
    line>)`, NOT the name it gives the record: the NX-OS parser reads
    `interface port-channel 1` and `interface port-channel 2` as the
    one name `port-channel` (the IOS-XE parser did, until it read a
    type and its number written apart as one name), and those are two
    interfaces.  A stanza met
    twice is one interface; a trunk that states no list has the
    platform's only where the interface says it is a trunk, and a
    stanza of trunk lines and no mode is a record of that trunk where
    the mode the interface states last is trunk (`settle()`).
    Callers: `grep -rn "TrunksByName(" netcanon/migration/codecs`
    (the five parsers of the table with the `switchport` or `vlan
    trunk` grammar; `juniper_junos` keeps its members by name itself).
  * **`unstated_trunk_list(codec, where)`** — the list of a trunk with
    no allowed line: every id or none, a new list each call.  Asked by
    `TrunksByName` and by the Junos parser.  Every id is 4,094
    entries from a stanza of two lines, so it is charged as `all` is,
    before the list is made (`limits.charge`, below); *where* is the
    interface, for a refusal to name.
  * **`merge_trunk_allowed(existing, remainder, unstated=...)`** — one
    `switchport trunk allowed vlan` line applied to the interface's
    list.  `existing=None` while the interface has stated no line,
    and the platform's list as `unstated`: `add` and `remove` then
    start from it, as they do on the device (the copy is charged).
    `TrunksByName` calls it; a parser does not need to.
  * **`trunk_list_says(allowed)`** — `TRUNK_NONE`, `TRUNK_ALL` or
    `TRUNK_SOME`; it asks
    **`canonical/transforms.py::is_every_vlan(allowed)`**, the one
    reading of "every VLAN" that a renderer or a pass asks: the VLAN
    rename pass, the Junos renderer, and the renderers that choose
    one parent for a VLAN (`opnsense`, `mikrotik_routeros`,
    `fortigate_cli`) use it as well.  (One reader beside it is not
    the same question: `_every_id` in the same module, for
    `project_switchport_to_vlan`, tells TWO lists apart that are not
    expanded into a VLAN record an id — every id, and every id but 1
    — and takes neither for a list that also holds a number that is
    no VLAN id, so that the parse still refuses it.)
  * **`switchport_trunk_allowed_value(codec, allowed, coalesce=...)`**
    — what follows `switchport trunk allowed vlan` on a trunk, or
    `None` for no line.  Used by the renderers of `arista_eos`,
    `cisco_iosxe_cli`, `cisco_nxos` and `dell_os10`, which ask the
    table what "no line" means on their platform.  (`aruba_aoscx` and
    `juniper_junos` have grammars of their own and call
    `trunk_list_says` / `is_every_vlan`.)

* **`netcanon/migration/codecs/_helpers.py::vlan_carriers(intent)`**
  — for each VLAN of a tree that something carries, the LAG or the
  port that carries it: a LAG one of whose ports names it, then a
  port that names it, then a trunk of every VLAN.  The parent of a
  VLAN's device on a target that hangs each VLAN on one port
  (`opnsense`, `fortigate_cli`).  Ask it once a render: a walk of the
  ports for each VLAN grows with their product.  `trunks_in_order`
  beside it is the walk itself, each trunk once with its LAG's name.

* **`netcanon/migration/codecs/_chosen_parents.py`** -- the port such a
  renderer took for a VLAN whose parent the source does not state.
  `ChosenParents(intent)` once a render, `put(vid, parent)` for each
  such VLAN where it is written (never for a parent the source states,
  or one the interface's own name gives), `settle()` when all are
  written.  The job gets one row for the VLANs the source does not tag
  on that port, which holds it `partial`, and one for those that other
  ports carry as well.  `settle` returns the words of the first, for a
  comment where the format is known to take one.  The rows reach the
  job through `say_in_a_row` (`netcanon/migration/_said.py`), which
  `run_plan` collects.

* **`netcanon/migration/codecs/_helpers.py::anycast_said(addresses, where)`**
  — the comment text for each address that is its own anycast
  gateway (`virtual_gateway_address == ip`), each said as a warning of
  the job.  Called beside the address lines by every renderer that
  writes no anycast form and writes the address as the interface's
  own (`aruba_aoss`, `cisco_iosxr`, `dell_os10`, `fortigate_cli`,
  `mikrotik_routeros`, `opnsense`, `vyos`; `cisco_iosxe` asks
  `anycast_written_as_its_own` for one address at a time), each in
  its own comment form.

* **`netcanon/migration/codecs/_helpers.py::written_as_another_protocol(group, protocol, where)`**
  — the comment text for a first-hop redundancy group of another
  protocol than the one a renderer writes every group as, naming the
  group's own protocol, said as a warning of the job; `""` for a
  group of that protocol.  Called inside each group by the renderers
  that write every group under one protocol (`cisco_nxos` as HSRP,
  `dell_os10` as VRRP).  A renderer that leaves a group of a protocol
  it has no form for out says so in words of its own.

* **`netcanon/migration/codecs/_helpers.py::written_as_a_vrf_said(ri, where, *, with_targets)`**
  — the comment text, said as a warning of the job, for a routing
  instance that is not a routing table of its own
  (`L3_INSTANCE_TYPES`: a VRF or a virtual router) and that a renderer
  writes as a VRF.  Called before the VRF stanza by every renderer
  that writes one for an EVPN MAC-VRF or a virtual switch
  (`arista_eos`, `aruba_aoscx`, `cisco_iosxe_cli`, `cisco_iosxr`,
  `cisco_nxos`, `dell_os10`, `vyos`); `with_targets` says whether the
  renderer gives that VRF the instance's RD and route-targets.

* **`netcanon/migration/codecs/_helpers.py::vlan_ids_by_name(vlans)`**
  — each VLAN's id by its name, the first record of a name winning,
  as a walk of the list finds it.  What a renderer asks for the tag
  of each VLAN interface it writes (`fortigate_cli`,
  `mikrotik_routeros`).  Make it once a render and ask by key: a walk
  of the VLAN list for each VLAN interface grows with their product.

* **`netcanon/migration/codecs/_helpers.py::NATIVE_VLAN_AND_THE_LIST`**
  — where a platform's text states the VLAN a trunk carries
  untagged, by codec: `LIST_DECIDES` on `arista_eos`, `aruba_aoscx`,
  `cisco_iosxe_cli`, `cisco_nxos` and `juniper_junos` (a native line
  of its own; the allowed line may name the VLAN or leave it out),
  `BESIDE_THE_LIST` on `dell_os10` (the trunk's access VLAN, beside
  an allowed line of tagged VLANs).  The ONE place it is written,
  with the same codecs as the table above and no other; the vendors'
  sentences are in the same vendor-reference page.  In the tree a
  trunk's list is what the trunk carries, its native VLAN among them,
  and a native VLAN the list does not hold is stated and not carried.
  Its readers:
  * **`canonical/transforms.py::trunk_untagged_vlan(allowed,
    native)`** (also importable from `_helpers`) — the VLAN a trunk
    carries untagged, or `None`.  Every reader of a trunk's untagged
    VLAN asks it: `project_switchport_to_vlan`; the OS10 renderer;
    the AOS-S renderer, for the `; review:` line it writes where a
    trunk's native VLAN is outside its list and no `untagged` line
    is written; and the VLAN rename pass (`canonical/vlan_names.py`),
    which asks it before and after a map: a native VLAN the map
    would bring into its port's list is cleared where the map merged
    it with a VLAN of the config that the list names, and the new id
    is taken out of the list where the list only covered that number
    with a range.  Never read `trunk_native_vlan` alone.
  * **`trunk_list_read(codec, stated, untagged)`** — the list a
    parser puts: for a `BESIDE_THE_LIST` codec the tagged VLANs its
    text lists with the untagged one added, in its place among
    them; for a `LIST_DECIDES` codec the list as stated.
  * **`trunk_list_written(codec, allowed, native)`** — what a
    renderer names on its allowed line: for a `BESIDE_THE_LIST`
    codec the list without the native VLAN; for a `LIST_DECIDES`
    codec the list as it stands.
  Both ask the table by the codec's name, as
  `switchport_trunk_allowed_value` asks its own; a codec that is not
  in it is a `KeyError`.  The `LIST_DECIDES` codecs have nothing to
  convert and do not call them.
  Callers: `grep -rn "trunk_list_read\|trunk_list_written\|trunk_untagged_vlan" netcanon/migration`.
  AOS-S is in neither table: it is told VLAN by VLAN, and its port
  records are made by `project_vlan_to_switchport`, which puts the
  VLAN a port is untagged in into the port's list.

* **`netcanon/migration/codecs/_helpers.py::TRUNK_THAT_STATES_NO_NATIVE`**
  — what a trunk has for a native VLAN when its config states NONE,
  by codec: VLAN 1 on `arista_eos`, `aruba_aoscx`, `cisco_iosxe_cli`
  and `cisco_nxos`; `NATIVE_NONE` on `juniper_junos`;
  `NATIVE_OF_THE_SWITCH` on `dell_os10`, the default VLAN of the
  switch, which is a setting no trunk states and is not filled in
  (as a target, an OS10 trunk with no native VLAN is written `no
  switchport access vlan`, under a review line, unless another
  record of the interface states its untagged VLAN -- a native VLAN,
  or an access VLAN).
  The ONE place it is written, with the same codecs as the two tables
  above and no other; the vendors' sentences are in the same
  vendor-reference page, and so is what is not established.  In a
  tree a parser made, an
  unset `trunk_native_vlan` says the port carries no VLAN untagged,
  as far as the platform's text AND its default go.  Its readers,
  all in `_helpers.py`:
  * **`unstated_native_vlan(codec, allowed)`** — the native VLAN a
    parser puts for a trunk that states none: the platform's
    default where it is an id and the trunk's list holds it, `None`
    otherwise.  `TrunksByName.settle()` asks it for a record that
    is a trunk, of an interface that SAYS it is one (`switchport
    mode trunk`; on AOS-CX a `vlan trunk` line), after the record
    has its list -- a trunk with no allowed line holds the default
    by the platform's list.  A port in another mode, or in no mode,
    that keeps trunk lines is given none: the same test `settle()`
    makes before it gives the platform's LIST.  It does not ask
    for an interface that states a native VLAN in any of its
    stanzas (`native_line`), nor for one whose text says the
    native VLAN is sent tagged (`native_is_tagged`;
    `tags_every_native_vlan(raw)`, `tags_its_native_vlan(line)` and
    `untags_its_native_vlan(line)` find the words of the
    `switchport` grammar); a trunk of that interface is given no
    native VLAN at all, a stated one included.  The parser then
    mirrors ports onto the VLANs' member lists as before, so the
    default VLAN has a record and the trunk is its untagged member
    -- and a renderer that writes a `vlan` line for every VLAN of
    the tree writes one for it.
  * **`switchport_trunk_native_value(codec, allowed, native)`** —
    what follows `switchport trunk native vlan`, or `None` for no
    line.  Used by the renderers of `arista_eos`, `cisco_iosxe_cli`
    and `cisco_nxos` for a port they write as a TRUNK: no line for
    the platform's default where the trunk's list holds it (no real
    capture of the three prints one), the line for any other
    native VLAN and for the default itself where the list leaves it
    out.  The IOS-XE, NX-OS and EOS renderers also write the trunk
    lines of a port in another mode, or in none (`kept_trunk_lines`),
    and write the native line of such a port as it stands: the parser
    puts no default back for it.  The list of a port that negotiates
    a trunk (`its_list_is_a_trunks`) is written as a trunk's is: no
    line for every VLAN, `none` for no VLAN.  The other way round, the access
    line a trunk keeps is written under it (`kept_access_line`, for
    NX-OS and EOS; the IOS-XE renderer writes an access VLAN in any
    mode).
    (`aruba_aoscx` writes `vlan trunk native 1`, as its captures
    do; `juniper_junos`, `dell_os10` and `aruba_aoss` write the
    untagged VLAN they are given.)
  * **`wants_no_untagged_vlan(codec, allowed, native)`** -- whether a
    trunk is to be written its target's form for "no VLAN
    untagged": no native VLAN in the tree, and the platform's
    default id on its list.  `aruba_aoscx` writes `vlan trunk native
    1 tag`, `arista_eos` `switchport trunk native vlan tag`.  Asked
    only for a record of an interface no record of which has a
    native VLAN (`native_vlan_stated(interfaces)`).  Not asked by
    `dell_os10`, whose default is no id: it writes `no switchport
    access vlan` for every such trunk, under a review line, and asks
    `native_vlan_stated` the same way -- and of an access record of
    the same name with an access VLAN, which states the trunk's
    untagged VLAN on OS10 as well.  `aruba_aoss` is in no table
    and asks VLAN by VLAN (`_out_of_vlan_1` in its renderer).
  * **`every_native_vlan_tagged(codec, interfaces)`** -- whether an
    IOS-XE or NX-OS output says `vlan dot1q tag native`, a line for
    every trunk: where a trunk wants the form, no trunk carries a
    VLAN untagged, and no port is in a mode no line is written for
    or holds trunk lines in no mode (a port with no mode and no
    trunk line is not counted).  Otherwise each such trunk has a
    `! review:` line.
  Callers: `grep -rn "unstated_native_vlan\|switchport_trunk_native_value\|wants_no_untagged_vlan" netcanon/migration`.

* **`netcanon/migration/codecs/_helpers.py::MTU_BEYOND_THE_PAYLOAD`**
  — what a platform's interface `mtu` counts beyond the payload, by
  codec (`MtuCounts(header, per_tag)`): 14 and 4 a tag on
  `juniper_junos` (the media MTU) and `cisco_iosxr`, 22 on
  `dell_os10` (a frame), nothing on the others.  The ONE place it is
  written; `CanonicalInterface.mtu` is the payload.  Its readers are
  **`mtu_read(codec, stated, tags=)`**, for a parser, and
  **`mtu_written(codec, payload, tags=)`**, for a renderer; which
  interfaces they apply to is the codec's own to say (`irb` and a
  port on Junos, not a loopback).  The vendors' sentences are in
  `docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md`.
  Callers: `grep -rn "mtu_read\|mtu_written" netcanon/migration`.

* **`netcanon/migration/codecs/_helpers.py::IP_MTU_THAT_IS_NOT_STATED`**
  — the IP MTU of an interface whose config states none, on a
  platform where it is a setting with a default of its own that a
  raised `mtu` does not raise (`aruba_aoscx`: 1500).  Its readers
  are **`ip_mtu_read(codec, stated, payload, ipv4=)`**, for a
  parser (`None` where the stated IP MTU is the payload, the
  default where none is stated under a larger payload), and
  **`ip_mtu_written(codec, iface)`**, for a renderer (with
  `stands_for_the_payload=True` for an interface on which the IP MTU
  is the one MTU the target takes).  A platform
  with one MTU writes **`one_mtu_written(iface)`**: the IP MTU
  where the tree states no payload, and the IPv6 MTU where it
  states neither.  A parser reads an IPv6 MTU of its own through
  **`ipv6_mtu_read(stated, payload)`** (`None` where it is the
  payload).
  Callers: `grep -rn "ip_mtu_read\|ip_mtu_written\|one_mtu_written\|ipv6_mtu_read" netcanon/migration`.

* **`netcanon/migration/codecs/_helpers.py::spaced_port_name`** and
  **`without_keyword_or_range_stanzas`** — two readings of a header
  line that the IOS-XE CLI and IOS XR parsers share (AOS-CX has the
  second).
  `spaced_port_name(first, second)` is the interface name two words
  spell: IOS reads `interface ethernet 1/11` and `ip route 0.0.0.0
  0.0.0.0 loopback 66` as one name, so a type on its own followed
  by a number is joined to it, in the letters the config has.  A
  parser that takes the first word for the name makes an interface
  called `ethernet`.  `without_keyword_or_range_stanzas(raw)` takes out
  every stanza whose header begins with a word that is no type
  (`NOT_AN_INTERFACE_TYPE`: `preconfigure`, `range`, `breakout`) or has
  a range or a list for a name, and returns their header lines, each
  with the number of lines under it that state something (none blank,
  no comment, no `exit`); the parser runs it before any reader,
  so that nothing in such a stanza binds anything.
  `keyword_stanza_rows(headers)` makes the rows of
  `dropped_tier3_sections` from them, and the keywords are two
  kinds of row: a `preconfigure` stanza is a statement the device
  holds and does not run (a left-out row, as for a Junos `inactive:`
  statement), a range or a `breakout` line is in force and
  not translated (its header, a section).  A header of several
  interfaces with lines under it holds the job: those lines are of
  ports the output may have, and it has them without the lines.  Any
  other row holds no job, but for one on a filter in force and one a
  parser makes with
  **`row_that_holds_the_job(row)`** (`netcanon/migration/
  _tier3_detection.py`): use it where the output does not hold an
  interface's addresses as the source has them -- they were left out,
  or are written in the global table of an interface the source keeps
  in a VRF --, or does not hold ports the source configures without
  saying which they are (a Junos `interface-range` of `ge-0/0/*`), since neither the tree nor the validation report can
  say so.  In a route, a word after
  a type is joined to it only where it can be the type's number: an
  address there is the gateway.  The NX-OS and EOS parsers take the
  same two readings from **`one_interface_named(header)`** and
  **`without_stanzas_of_no_one_interface(raw)`**: on those platforms
  a range or a list goes where a name does (`interface Ethernet1/1-4`,
  `interface ethernet 1 - 4`, `interface Ethernet1,3`), so a header
  names one interface -- one word, or a type and its number -- or
  none, and a stanza whose header names none is taken out and is a
  section row through `keyword_stanza_rows`.  Both take out the
  null interface's stanza as well (**`names_the_null_interface`**:
  `interface Null0`, OS10 `interface null 0`), which is where a
  route that discards goes and no port; its header is a section row
  only where its body sets something.  (`dell_os10` writes a range of
  Ethernet ports out port by port, and passes what is left to
  `keyword_stanza_rows` itself.)

* **`netcanon/migration/codecs/_helpers.py::with_profiles_written_out`**
  -- a profile an interface takes by one line of its own (NX-OS
  `inherit port-profile`, IOS-XE `source template`) written out into
  the interface's stanza, ahead of the interface's own lines, which
  hold.  The parser says how its platform opens a profile, how an
  interface takes one, whether a profile must be in force (NX-OS
  `state enabled`) and how deep a chain of profiles may go; what is
  not written out (a profile the text does not define, one not in
  force, one past the chain's depth or round a loop) is a row, and the
  lines are counted (`copies`) before they are made.  A platform
  whose interfaces take lines from a named stanza goes through it
  rather than a reader of its own.

* **`netcanon/migration/codecs/_helpers.py::next_hop_elsewhere_rows`**
  -- the one row a parser adds for the static routes it leaves out
  because their next hop is in another VRF (IOS XR `<prefix> vrf
  <name>`, IOS-XE `global` and `nexthop-vrf`, NX-OS `vrf <name>` after
  the next hop, EOS `egress-vrf`).  A canonical route has one VRF, so
  such a route is one the tree has no form for.
  `next_hop_elsewhere_rows(head, count, form)` is a section row (the
  route is in force on the source) naming how many and the form, or
  none for a count of 0.  A next hop's VRF that is the route's own is
  read past, and the route read without it.

* **`netcanon/migration/codecs/_helpers.py::server_elsewhere_rows`**
  and **`vrf_named`** -- the one row a kind a parser adds for the
  DNS, NTP and syslog servers it leaves out because the line reaches
  them in a VRF other than the global table (IOS-XE `vrf <name>`,
  NX-OS `use-vrf <name>`, EOS and IOS XR `vrf <name>` other than
  `default`, Junos `routing-instance <name>`, RouterOS
  `<address>@<vrf>` other than `@main` and an NTP client's `vrf=`
  other than `main`, VyOS `vrf <name>` of the NTP service).  A
  canonical server
  is an address, written in the target's global table, so such a
  server is one the tree has no form for.
  `server_elsewhere_rows(head, count, form)` is a section row (the
  server is in force on the source) naming how many and the form,
  or none for a count of 0; `vrf_named(words, keywords)` is the word
  after the first of a line's VRF keywords, `""` where the keyword
  ends the line, or `None` where the line has none.

* **`netcanon/migration/codecs/_helpers.py::without_unread_tags`**,
  **`second_dot1q_tags`** and **`a_tag`** -- a sub-interface's tag
  statement, read whole or not at all (IOS-XE CLI, IOS XR and EOS;
  Junos reads a unit's statements itself and makes the same row with
  `unread_tags_row`).  `a_tag(word)` is one 802.1Q id (1 to 4094, in
  ASCII digits), never the id a range, a list or a keyword begins
  with; `second_dot1q_tags(statement)` is the `(outer, inner)` of a
  Cisco `encapsulation dot1q N [second-dot1q M]`, or `None`.
  `without_unread_tags(raw, is_tag_statement, tags_of)` takes out
  each `interface` stanza whose own tag statement (at the stanza's
  own depth: a submode's is not the stanza's) the parser's `tags_of`
  cannot read, and returns a row for each; the parser runs it before
  any reader, so that a sub-interface is never written with fewer
  tags than it matches.  It asks by the interface's name, over all the
  stanzas that open it.

* **`netcanon/migration/codecs/_scanner.py::without_text_bodies`** --
  `without_text_bodies(raw, opens, unended, *, codec, command=...)`:
  the text with every line of each body of text in it (a banner, a
  macro, a scheduler job) made empty, each keeping its number, so that
  no reader of the parse takes a banner's words for configuration (a
  banner line `username <name> privilege 15 ...` was an account on the
  target).  The loop is shared: it walks the text a line at a time,
  cut where `str.splitlines` cuts it (so a line's number is the
  parser's), and copies it only when a line is emptied.  Where a body
  opens and ends is the parser's own, from its vendor, handed in as
  `opens(text, number)`, which returns a `Body(ends, ended)` or
  `None`; `ends_anywhere(delimiter)` is the rule "at the next
  occurrence of the delimiter, anywhere in a line".  Refused, each in
  a sentence that names the line and quotes nothing: a body still open
  at the end of the text (the parser's `unended`), a line that opens,
  is in or ends a body and ends in another character than a line feed
  (`LINE_END_MESSAGE`, with `codec` and `command` filled in: a device
  ends a line at a line feed, Python at a form feed too), and whatever
  the parser's callables refuse.  The IOS-XE CLI, NX-OS, AOS-CX, OS10,
  AOS-S and IOS XR parsers each wrap it as `without_banner_bodies(raw)`
  and call it first in `parse_intent` (before the JSON/XML check) and
  again where `codec.parse` reads the Tier-3 rows; the AOS-S
  deployment detector calls it too.  IOS XR also runs it once more, on
  a text that held a banner, to count each banner's lines for its
  Tier-3 row (`banner_rows`).  A new parser of a platform with
  banners does the same, from its vendor's rule.  The EOS parser keeps
  its own loop (`without_bodies`), which refuses the same line ends: a
  certificate there opens its body on a later line than the one that
  names it.

* **`netcanon/migration/codecs/_scanner.py::first_flat_stanza`** --
  `first_flat_stanza(raw, headers, *, any_white_space=False)`: the
  line of the first stanza whose body stands at the left margin of a
  text with no indentation, or `None`.  A parser that reads its
  stanzas by their indentation cannot read such a text, and refuses it
  in words before any reader runs (after `without_banner_bodies`, so
  that a banner's lines are no indentation): IOS XR, EOS, AOS-CX,
  IOS-XE CLI, NX-OS and OS10, each with its own `_STANZA_HEADERS` and
  `FLAT_TEXT_MESSAGE`.  Indentation is what the parser's readers take
  for it: a space or a tab by default, any white space with
  `any_white_space` (the readers of the last four ask `str.isspace`).
  A comment and a bare `!` are passed over at any depth: a submode's
  `!`, printed indented, says nothing of where the bodies' lines stand.

* **`netcanon/migration/codecs/_xml_text.py`** -- the text of an
  output that is XML, for a renderer that builds `xml.etree` elements
  (`cisco_iosxe`, `opnsense`).  `xml_text(root, prefixes)` writes it
  from the elements, indented by two spaces a level, and holds it to
  the limit on the output's length and to the deadline as it goes.
  `count_ahead(element, depth, prefixes)` counts a record when its
  elements are made, and `counted(records, parent, depth)` does so
  for a loop that writes a record a turn: a list of the tree that is
  written a record an entry goes through one of the two.  A record
  that nothing looks at again is kept as its text from then on:
  `counted` does it, `count_ahead` with `last=True`, and
  `settle(element, depth, prefixes)` for one whose parts were counted
  as they were made.  So what a later entry says of an earlier one is
  known before the earlier one is made, or that one is settled last.
  Add a new list to `LISTS` in `tests/unit/migration/codecs/test_xml_text.py`,
  which stops each at a small limit and at a passed deadline, and
  holds it to one element a record.

* **`netcanon/migration/codecs/_xml_read.py`** -- `read_xml(text)`, how
  a codec whose input is XML reads it (`cisco_iosxe`, `opnsense`):
  with `defusedxml`, which refuses an entity.  White space between two
  tags, which is no value, is one space in what it builds; a value
  that is white space stays as it is.

* **`netcanon/migration/codecs/_routed_ports.py`** -- the ports that
  sub-interfaces stand on, for a target whose ports are switched until
  the config says otherwise (EOS, NX-OS).  `ports_of_units(interfaces,
  is_a_port)` gives the interfaces to write, with a record for a port
  that only its sub-interfaces name; the ports to write as routed; and
  the ports that keep a switchport mode, for whose sub-interfaces
  `on_a_switched_port` gives the `review:` line.  `said_routed` gives
  the ports the source says are routed (`no switchport`), which four
  parsers note through `TrunksByName.layer_line`, never on a member of
  a LAG; and `with_members` the members of a routed port channel, for
  NX-OS.

* **`netcanon/migration/codecs/_address_lines.py`** -- what the
  interfaces of a config state of their addresses beside the ones the
  tree holds, for the seven parsers whose platform has `ip address` and
  `ipv6 address` lines (IOS-XE CLI, EOS, NX-OS, OS10, AOS-S, AOS-CX, IOS
  XR).  It puts the next four modules together, so that a parser of such
  a platform calls this one and none of them: `AddressLines(numbered,
  alone)`, with the platform's known words; `line(port, line)` for each
  line of an interface, ahead of the parser's own patterns; `read(port,
  address, tail)` for the rest of an address line; and, when the whole
  config is read, `finish(interfaces)`, which puts the clients on the
  records, keeps the ports routed, and gives every row.  A port with
  `ipv6 enable` and neither an IPv6 address nor a client has a row that
  holds the job `partial`.  AOS-CX's DHCPv6 client is a line of its own
  (`ipv6 dhcp`): its parser reads it and calls `dhcpv6_client(port)`.

* **`netcanon/migration/codecs/_unnumbered.py`** -- a port that takes
  its address from another interface (`ip unnumbered Loopback0`), for
  the module above.  `Unnumbered().line(port, line)` reads the line, and
  `rows()` gives one row of `dropped_tier3_sections` a port, which
  names the interface it borrows from and holds the job `partial`.

* **`netcanon/migration/codecs/_made_addresses.py`** -- an IPv6 address
  the device makes itself (`ipv6 address 2001:db8::/64 eui-64`), for
  every parser whose platform has the statement: it is kept out of the
  tree, and a row names the interface and the prefix and holds the job
  `partial`.  A parser hands each line of an interface to
  `MadeAddresses().line(port, line)`, or what it has read already to
  `made(port, prefix, word)`, and an address whose prefix comes from a
  pool to `pooled(port, address)`; one with a prefix the config gives by
  its name is read by `line`; `stay_routed(interfaces, ports)` keeps
  a port routed whose only address was left out.

* **`netcanon/migration/codecs/_ipv6_clients.py`** -- an IPv6 address
  an interface takes from the network (`ipv6 address dhcp`, `ipv6
  address autoconfig`), for `_address_lines.py`.
  `Ipv6Clients().line(port, line)` reads the line, and `into(interfaces)` puts what it
  read on the records; `rows()` names each interface that states both,
  of which the tree holds one.

* **`netcanon/migration/codecs/_lost_statements.py`** -- what a source
  states and the tree does not hold, where a target may still write it:
  Junos to Junos, an applied configuration group is written back with
  its lines.  A parser gives `note_losses(intent, losses)` a `Loss` for
  each, with the statements that say it where groups state them all; the
  rows for the others come back at once.  The pipeline makes the rest
  into rows for the lines the target did not write
  (`CodecBase.statements_of_the_groups`).

* **`netcanon/migration/codecs/_lost_clients.py`** -- an interface that
  takes its address from the network (`dhcp_client`, `dhcp_client_v6`)
  on a target that does not write that.  A codec says which of the two
  families its render neither writes nor says itself
  (`CodecBase.clients_left_out`), and the pipeline makes one row an
  interface, which holds the job, after every map.

* **`netcanon/migration/codecs/_lost_addresses.py`** -- an interface
  that gets its address in a way the tree has no form for (PPPoE, a
  tunnel client's server, a mobile network, the prefix another interface
  is given).  The parser gives `LostAddresses.add(place, stated, on=)`
  each, in words of its own and never the config's, and puts `.rows()`
  with the others: one row an interface, which holds the job unless the
  interface is off in the source.  The OPNsense, FortiOS, VyOS and
  RouterOS parsers use it.

* **`netcanon/migration/codecs/_both_layers.py`** -- a port that states
  a switchport mode or a VLAN, and an address or a VRF as well.  The
  pipeline makes one row a port, which holds the job, after every map.
  A new codec goes in `STATED_BY_THE_PORT` where its parser puts a mode
  or a VLAN on a port only because the port's own lines say so, and in
  `LEFT_OUT` with the reason where it does not; a test fails until it is
  in one of the two.

* **`netcanon/migration/codecs/_address_words.py`** -- the words after
  an interface's address (`ipv6 address 2001:db8::1/64 tag 10`), for
  `_address_lines.py`.  `AddressWords(numbered, alone).read(port,
  address, tail)` reads the rest of the line: a
  known word leaves the address as it is and is named in a row; with
  one that is not known an IPv6 address is left out, and its row holds
  the job `partial`.  `rows()` gives them.

* **`netcanon/migration/codecs/_bridges.py`** -- the ports a bridge
  connects, for the parsers of the platforms that have bridges and read
  no membership (RouterOS, VyOS, Junos bridge domains, OPNsense, the
  FortiOS switches).  A parser notes each
  `port(bridge, name)`, each `address(bridge, interface)` it does not
  put into the tree, each bridge whose own interface it does read
  (`apart`), and each bridge or VLAN interface that is `off`; `rows()` gives one row of `dropped_tier3_sections` a bridge, which
  names its ports and holds the job `partial`.

* **`netcanon/migration/codecs/_hsrp.py`** -- what an HSRP group
  states, read the same way from the IOS-XE CLI grammar (`standby
  [<group>] <statement>`, one line each) and the NX-OS grammar (an
  `hsrp <group>` block whose lines are the statements alone).  A
  parser keeps a `Groups()` per interface, hands it each statement
  (`group_statement`, `interface_statement`), and takes the groups
  with `built()` when the interface ends; what was not read of them is
  handed to an `Unread(keyword)` (`add(interface, groups)`), whose
  `rows()` give one row of
  `dropped_tier3_sections` a kind of statement, naming a few of the
  places and never a value.  Cisco's defaults for what a group does
  not state (group 0, priority 100, no preemption) are the module's,
  and so are the two policies a renderer has to agree with: a key the
  device printed encrypted (`key-string 7`) is not read, and the
  version is the interface's, held on each of its groups
  (`hsrp_version`; a renderer writes version 2 where a group holds it,
  or where a group above `V1_GROUP_MAX` or an IPv6 address needs it).

* **`netcanon/migration/codecs/_vtep.py`** -- how the VNIs of a VTEP
  replicate broadcast, for the two Cisco grammars that say it under
  `interface nve1`.  A parser enters each `member vni` line in a
  `Vtep()` (`member(low, high)`; the words after the numbers are the
  parser's to read), and asks `replication(vnis)` about the VNIs its
  VLANs have: a VNI's own line, then the last run of VNIs that has it
  and says how, then what is stated for every member.  A run is never
  made into a VNI each.  An answer whose `unknown` is `not stated` or
  `not read` goes on the record (`_replication_unknown`), and `rows()`
  is the Tier-3 row for the lines with no reading.

* **`netcanon/migration/codecs/_one_interface.py`** -- one interface,
  however many stanzas a config opens it in.  Give `scan_stanzas`
  `one_of=lambda m: one_interface(<the name the header gives>)`, and a
  header met again goes on with the record of the first.  Name in
  `place` every key of your scratch that says where in a stanza the
  reader is (an open VRRP block, an indent): a stanza that ends inside
  a block must not leave it open for the next one, and
  `tests/unit/migration/test_a_stanza_met_again_goes_on.py` asks each
  parser for that.  `rows_of_headers` makes the rows that hold the job
  for what the headers say and no record holds: an interface a later
  `no interface` or `default interface` takes back, and one that is
  also written by a short form of its name.  A reader that walks the
  headers itself does not go through `scan_stanzas`: keep what it reads
  by `one_interface(<name>)` as well (the AOS-CX VTEP), and pass the
  LAGs through `members_as_recorded`, so that a member has the name of
  its record.  Used by IOS-XE CLI, NX-OS,
  OS10, AOS-CX and IOS XR; the EOS parser finds its record by name.
* **`netcanon/migration/codecs/_route_words.py`** -- a static route
  line, a word at a time (NX-OS, EOS, IOS XR).  Each platform has a table in
  its own `static_routes.py`: the words that may stand after the next
  hop, how many values each takes, and what is lost with each one the
  tree cannot carry.  `StaticRoutes(...).add(words, version, vrf)` reads
  a line and `.rows()` says what is not in the output; the rows for a
  route that is missing, or that lost what a word asks for, hold the
  job.  Two rules: a word that is not in the table ends the reading,
  and no number after it is taken for the distance; and an interface's
  name needs a digit, so that no keyword becomes one.  A parser that
  reads a route line by a pattern (IOS-XE CLI, OS10) asks
  `vrf_of_a_route(line)` of the lines no pattern takes, and says those in
  `unread_routes_row`: a line that states a route and is not read is a
  route in force that is not in the output.  **Every row for a static
  route in force that a parser leaves out, or for one of its next hops,
  goes through `row_that_holds_the_job`**; only a route the source has
  disabled, or does not install, is said without it.
* **`netcanon/migration/codecs/_vlan_stanzas.py`** -- the `vlan`
  stanzas of a config where one header may open several (`vlan
  20-22,30`: EOS, IOS-XE CLI, NX-OS, AOS-CX).  `VLAN_LIST_RE` is such a
  header; it goes in the parser's `_STANZA_HEADERS` and among its
  top-level readers.  A parser keeps a `VlanStanzas()`: it asks
  `opens_several(line)` first, `open(vid)` for its own header of one,
  `says(field, value)` for a line below, `close()` where the stanza ends,
  and adds `rows()` to the Tier-3 rows.  Each VLAN is one record.
* **`netcanon/migration/codecs/_vlan_service.py`** -- a VLAN the source
  has out of service (`state suspend`, `shutdown`).  A parser hands each
  line below a `vlan` header it has no other reader for to
  `VlanStanzas.service_line`.  A renderer that has a form keeps a
  `ServiceForms` with the ids the platform takes each word for, writes
  `left_in(...)` as comment lines ahead of the VLANs and `lines(vlan, ...)`
  below each header, and its codec sets `writes_vlans_out_of_service`.
  For every other target the pipeline adds a row for each such VLAN, and
  the job is `partial`.

* **`netcanon/migration/_login_servers.py`** and
  **`netcanon/migration/codecs/_server_groups.py`** -- the RADIUS, TACACS+
  and LDAP servers no output has.  A parser gives a server it does not
  read a row, as for any section; the row goes in `LOGIN_SERVER_ROWS` (or
  how it begins in `LOGIN_ROW_HEADS`) with a typed config in
  `tests/unit/migration/test_a_login_server_not_in_the_output.py`, and the
  pipeline holds the job for it.  Leave out of the table a row that can
  stand for no server.  A codec whose platform has `aaa group server`
  stanzas adds `rows_of_server_groups(raw)`, given the text with its
  banners emptied.

* **`with_each_vrf_declared(tree, by_itself, two_tags=...)`**
  (`netcanon/migration/_routing_instances.py`) -- a record for each VRF
  that a port, a static route or a type-5 route names and no record
  declares, so that the renderer writes its stanza as it writes any
  other.  Call it after `ports_in_no_vrf` and after `ManagementVrfs.moved`,
  and only where the source is another platform.  `by_itself` names the
  VRFs the target has without a line; `two_tags=False` is for a target
  that leaves a sub-interface of two 802.1Q tags out.  VyOS asks
  `vrfs_with_no_record` instead, since it numbers the declared VRFs first.

* **`netcanon/migration/codecs/_layer_two_ports.py`** -- the ports of a
  routing instance that is no VRF (a Junos `mac-vrf`, a virtual switch),
  for a target that states a port's VRF on the port.
  `ports_in_no_vrf(tree, said)` gives the tree to render, each such port
  in no VRF, and one `review:` line more for each instance.  A port with
  an address keeps the instance.  Call it where the renderer starts, so
  that every reader of `iface.vrf` after it sees the same.

* **`netcanon/migration/codecs/_layer_two_services.py`** -- a port in a
  layer 2 service the tree has no place for.  A parser states its
  platform's words in a `LayerTwoWords` (on a line of the port's own body,
  or behind its name on the header) and what the output has instead, and
  puts the rows of `layer_two_rows(raw, header, name, table)` into
  `dropped_tier3_sections`: one row for a word, however many ports have
  it, which holds the job.  The port's record is left as it is.

* **`netcanon/migration/codecs/_management_vrf.py`** -- an interface
  that is not the management port, in the VRF a platform has for that
  port (NX-OS and OS10 `management`, AOS-CX `mgmt`, IOS-XE `Mgmt-vrf` and
  `Mgmt-intf`, Junos `mgmt_junos`).  A renderer keeps one
  `ManagementVrfs`: `closed` holds each VRF that a page of the vendor
  says takes no other interface, with whose word that is, and `open`
  each of which no page says.  `says(iface, routes)` is the text of the
  review line, which goes ahead of the VRF's own and not where the source
  is the same platform.  `routes_by_interface` finds the static routes
  each interface carries, for a target that writes that VRF's routes in
  a form of their own (OS10).  `moved(tree)`, for a platform with `moves`
  set (NX-OS), gives the tree with the management port and the static
  routes of its VRF in the platform's own VRF, and the VRF they were in;
  nothing moves where that VRF holds anything else or the source has one
  of the platform's name beside it.  Set `moves` only where a page or a
  config shows how the platform writes the port in that VRF, and its
  routes.  A port with no address, in a VRF with no route, moves with
  nothing said.  Where the port is in the platform's own VRF with no line
  that says so, the parser puts it there (`give_the_port_its_vrf`; AOS-CX,
  NX-OS, and Junos where the config has the statement that does it),
  notes that no line says it (`_vrf_unstated`), so that a move is not told,
  and the renderer leaves the lines out again.  A parser marks a port as the management
  port (`kind="mgmt"`) for its VRF only where the port's own name does not say
  it: a Catalyst's `GigabitEthernet0/0`, and no other.

* **`netcanon/migration/codecs/_dhcp_pools.py`** -- what a DHCP pool
  of the tree hands out, for a target whose pool has to state its
  range.  A pool that states no range hands out every host of its
  network (Junos and Cisco IOS say so; a /31 or /32 is all of it), and
  one that states one end hands out from that end to the network's
  edge; a target that takes no pool without a range (FortiOS, RouterOS,
  OPNsense, EOS, AOS-S) is written that span, less the addresses the output gives
  its own interfaces (`OwnAddresses`), and so is a Junos pool that states
  one end of its range.  `what_it_hands_out(pool, own)`
  returns `None` for a pool that states its whole range, a `Handed`
  (the span, the runs left free, `largest()`) for one the writer has to
  give a range, and a reason in words for one it cannot (no network,
  an end outside it, nothing left), which the writer puts in a review
  line and a warning of the job, read from the same function as the
  output (`render_warnings`).  The gateway is not taken out: the
  tree does not say it is the output's own.  It also names the path a
  pool of several runs is walked as (`MORE_RANGES`,
  `CanonicalDHCPPool.more_ranges`) and the reason a renderer that
  writes one run gives for declaring it unsupported
  (`MORE_RANGES_NOT_WRITTEN`), so that the seven codecs that write a
  pool say the same thing until each writes every run.

* **LAG-name helpers (location note)** — two LAG-name helpers exist
  but are NOT shared cross-codec utilities and do NOT live in
  `netcanon/migration/canonical/transforms.py`: `_canonical_lag_name`
  (`tools/run_phase4_reconciliation.py`) collapses LAG aliases
  (`Port-Channel1`, `Bundle-Ether10`, `ae0`, `lag1`, `Trk1`) for the
  offline cross-mesh reconciliation only, and
  `_normalise_lag_name_to_arista` (`arista_eos/render.py`) is internal
  to the Arista renderer.  Per-codec LAG naming is handled in each
  codec's own `port_names.py` / render path — don't import these two
  as if they were canonical transforms.

When you find yourself wanting per-codec versions of "is this hash
re-emittable?", "is this name CLI-safe?", or "what does VLAN N's
tagged-port set look like?", add to one of the helpers above
instead of duplicating logic in your codec.

---

## Gotchas

### `parse()` must not lose information on round-trip

A `parse → render → parse` cycle should produce canonically-equal
trees.  If it doesn't, one of these is wrong:

* Your `parse()` is dropping data silently.
* Your `render()` is synthesizing names/defaults the parser can't
  reconstruct.  Example: MikroTik's VLAN render used to emit
  `name=vlan<N>` instead of preserving the original iface name
  (`gn-mgmt`), so the second parse couldn't match.
* A parent-codec invariant moved (e.g. `CanonicalVlan.name` semantics
  changed).  Check `tests/fixtures/real/RESULTS.md` for historical
  bugs of this shape.

Real-capture tests check this via
`test_real_capture_round_trips_stable`.  If your codec needs a
round-trip carve-out for a known gap, use
`_KNOWN_ROUNDTRIP_GAPS` in `tests/unit/migration/test_real_captures.py`
with an explanatory string pointing at the Fidelity Polish roadmap entry.
An entry sets the fixture aside only while its round trip still
fails: once it round-trips the test fails and names the entry, so the
change that closes the gap takes it out.  The table names committed
fixtures only (`test_every_set_aside_fixture_is_committed`).

### Hash and credential handling

Codecs must carry **hashed** passwords verbatim, never plaintext.  When
parsing, preserve vendor-specific algorithm tags (`sha1:`, `bcrypt:`,
`fortios:ENC`, Cisco type-digit prefixes like `5 `, `7 `, `9 `) so
renderers can route correctly.  See `test_local_users_wire_through.py`
for the reference pattern.  **Never commit real credential hashes to
test fixtures** (AGENTS.md hard rule).

### Test fixtures, not real credentials

Synthetic hashes in test input should LOOK like real hashes but be
obviously fake (e.g. `$9$fake$hash`, `ENC fakeEncodedHash==`).  Real
captures from upstream-published repos are OK since they're already
public.

### `iter_xpaths` must match `capabilities.supported`

The cross-codec matrix validates that every xpath a codec yields via
`iter_xpaths(tree)` is declared in its `capabilities`.  A mismatch is
a test failure.  `CodecBase.iter_xpaths` already walks a `CanonicalIntent`
via the shared walker in `canonical/xpath_walker.py`, so a canonical-bridged
codec inherits the right behaviour and should NOT override it (nor import
`_walk_canonical` through `cisco_iosxe_cli`).  Override only for a genuinely
different tree shape (e.g. the NETCONF codec's nested XML dict).

---

## See also

- [`../canonical/README.md`](../canonical/README.md) — canonical intent model (Layer 3 sibling — every codec parses INTO and renders FROM these types)
- [`../../../ARCHITECTURE.md`](../../../ARCHITECTURE.md) — four-layer design and where codecs sit in the migration pipeline
- [`../../../tests/fixtures/real/RESULTS.md`](../../../tests/fixtures/real/RESULTS.md) — per-codec certification state and real-capture coverage matrix
- [`../../../docs/adding-a-canonical-field.md`](../../../docs/adding-a-canonical-field.md) — worked example of wiring a new field through every codec
- [`../../../docs/glossary.md`](../../../docs/glossary.md) — project-jargon reference
