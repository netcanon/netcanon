"""``run_plan_with_models`` — a translation with both device models declared.

The headline case is the one the feature was built for: a real
standalone Aruba 2930F-48G config moved onto a 2930M-48G with an SFP+
module, deployed as a one-member stack.  The name-shape translator
cannot do it — on a same-vendor pair it is the identity, and it could
never know that port ``49`` of one switch is ``1/A1`` of the other.

Everything here runs the committed real captures through the real
codecs and the real pipeline; nothing is mocked.  The pairing policy
itself is pinned on synthetic inventories in ``test_port_mapping.py``.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration._filters_in_use import filters_lost
from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalInterface
from netcanon.migration.canonical.port_names import (
    HARDWARE_PORT_KINDS,
    NON_HARDWARE_INTERFACE_TYPES,
    NON_HARDWARE_PORT_KINDS,
    PortIdentity,
    collect_hardware_port_names,
    collect_port_names,
    route_port_reference,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.device_models import (
    Deployment,
    Inventory,
    MemberSpec,
    compile_deployment,
    inventory_from_profile,
    load_model_families_dir,
)
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.migration.port_mapping import plan_port_mapping
from netcanon.migration.target_profiles import TargetProfile, load_profiles_dir
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services import migration_pipeline
from netcanon.services.migration_pipeline import run_plan_with_overrides

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
REGISTRY = load_model_families_dir(LIBRARY_DIR / "model_families")
PROFILES = load_profiles_dir(LIBRARY_DIR / "target_profiles")
AOSS = get_codec("aruba_aoss")

#: A real standalone 2930F-48G-4SFP (JL260A).  Its VLAN membership lines
#: name every port from 1 to 52; it has one ``interface`` stanza.
CAPTURE_2930F = (
    REPO_ROOT / "tests/fixtures/real/aruba_aoss/hpe_community_2930f_wc1607_intervlan.cfg"
).read_text(encoding="utf-8")

#: What AOS-S leaves out of :data:`CAPTURE_2930F`, onto itself, for a
#: reason of its own: the manager account, which holds no password in
#: a printout made without credentials.  A job of it is ``partial``
#: for that alone, in these words, where nothing else holds it.
_LEFT_OUT_ONE = (
    "The target left out 1 record(s), or wrote them otherwise than the "
    "source states them, for a reason of its own; the job's warnings "
    "name each."
)


def _held_for_the_account_alone(job: MigrationJob) -> bool:
    """Whether *job*, of :data:`CAPTURE_2930F` onto AOS-S, is held
    for the manager account AOS-S leaves out and for nothing else."""
    said = [w for w in job.warnings if w.startswith("Local user ") and "(manager) is not written" in w]
    return job.status == MigrationJobStatus.partial and len(said) == 1 and job.error == _LEFT_OUT_ONE


#: A real one-member 2930M stack: JL323A with a JL083A.
CAPTURE_2930M = (
    REPO_ROOT / "tests/fixtures/real/aruba_aoss/user_contrib_2930m_wc1611.cfg"
).read_text(encoding="utf-8")


#: A minimal AOS-S config with a LAG, named ``trk1`` where it is defined
#: and ``Trk1`` where a VLAN lists it.
_CONFIG_WITH_A_TRUNK = """
; JL260A Configuration Editor; Created on release #WC.16.07.0002
hostname "sw"
trunk 51-52 trk1 lacp
vlan 1
   name "DEFAULT_VLAN"
   untagged 1-50
   tagged Trk1
   exit
""".lstrip()


def _device(mode: str | None, *members: dict) -> Inventory:
    return compile_deployment(
        Deployment(
            vendor="aruba_aoss", mode=mode,
            members=[MemberSpec(**m) for m in members],
        ),
        REGISTRY,
    )


def _bare(start: int, count: int) -> list[str]:
    return [str(n) for n in range(start, start + count)]


def _hardware_names(rendered: str) -> set[str]:
    """Hardware ports in a rendered AOS-S config, read back by the parser."""
    return set(collect_hardware_port_names(AOSS.parse(rendered)))


def _same(codec, name: str) -> str:
    """*name* as *codec*'s platform compares names: with its case
    where the platform has case-sensitive names."""
    text = name.strip()
    return text if getattr(codec, "port_names_case_sensitive", False) else text.casefold()


def _shared_final_names(source, target, raw_text: str, job: MigrationJob) -> dict[str, list[str]]:
    """Final names that more than one source name ended on, where one
    of those names is a hardware port.

    The grouping is written out here rather than imported from the
    engine: the engine's own check once looked only at the names its
    plan was made for, and a test that called the same function over
    the same list had the same blind spot.

    Two logical names on one name (two VLAN interfaces, on a target
    with one form for both) are :func:`_logical_names_shared`'s: the
    plan does not decide them, and the job lists them apart.

    The LIST OF NAMES is still the engine's (``collect_port_names``).
    What does not depend on that list is the pair of checks below,
    which read the rendered output.
    """
    hardware = {_same(source, name) for name in job.source_ports}
    return {
        final: sorted(names) for final, names in _ended(source, target, raw_text, job).items()
        if len(names) > 1 and hardware.intersection(names)
    }


#: The types of a VLAN's own interface, which rides on no port.
_VLAN_INTERFACE_TYPES = ("ianaift:l3ipvlan", "ianaift:l2vlan")


def _rides_on(iface) -> str:
    """The port *iface* rides on, read here by hand: a VLAN's own
    interface rides on none and is its own; a sub-interface whose
    config states its port rides on that port; one named
    ``<port>.<digits>`` on the port; anything else is a port of its
    own."""
    if iface.interface_type in _VLAN_INTERFACE_TYPES:
        return iface.name
    if iface.dot1q_vlan is not None and iface.vlan_parent and iface.vlan_parent != iface.name:
        return iface.vlan_parent
    port, dot, unit = iface.name.rpartition(".")
    return port if dot and port and unit.isdigit() else iface.name


def _ended(source, target, raw_text: str, job: MigrationJob) -> dict[str, set[str]]:
    """Each name of the output, as the target compares names, with
    the source names that ended on it, as the source compares them.

    A unit is on its port whether or not the config has a line for
    the port: a port with no name of its own here ends on the port
    of its unit's new name (``TenGigE0/0/0/1.100`` written as
    ``Ethernet2.100`` puts ``TenGigE0/0/0/1`` on ``Ethernet2``)."""
    tree = source.parse(raw_text)
    names = collect_port_names(tree)
    dropped = set(job.port_drops)
    ended: dict[str, set[str]] = {}
    for name in names:
        if name in dropped:
            continue
        final = job.port_renames.get(name, name)
        ended.setdefault(_same(target, final), set()).add(_same(source, name))
    have = {_same(source, name) for name in names}
    for iface in tree.interfaces:
        port = _rides_on(iface)
        if iface.name in dropped or port == iface.name or _same(source, port) in have:
            continue
        on, dot, unit = job.port_renames.get(iface.name, iface.name).rpartition(".")
        if dot and on and unit.isdigit():
            ended.setdefault(_same(target, on), set()).add(_same(source, port))
    return ended


def _dropped_by_the_job(source, raw_text: str, job: MigrationJob, port: str) -> bool:
    """Whether the job dropped *port*: by its name, or -- where the
    config has no line for the port -- by dropping every unit on it."""
    tree = source.parse(raw_text)
    if port in job.port_drops:
        return True
    if _same(source, port) in {_same(source, name) for name in collect_port_names(tree)}:
        return False
    units = [
        iface.name for iface in tree.interfaces
        if iface.name != port and _same(source, _rides_on(iface)) == _same(source, port)
    ]
    return bool(units) and all(name in job.port_drops for name in units)


def _logical_names_shared(source, target, raw_text: str, job: MigrationJob) -> dict[str, list[str]]:
    """Names of the output that more than one source name ended on
    where none of those names is a hardware port: two loopbacks on
    one loopback, two VLAN interfaces on one.

    Junos refers to an interface with its unit, so ``lo0.0`` and
    ``lo0`` end on one name as ONE interface.  Written here, not
    taken from the engine: a unit 0 beside its own interface is set
    aside only while the group has more names than the output, read
    back with the target's parser, has interfaces under the name.
    """
    hardware = {_same(source, name) for name in job.source_ports}
    try:
        parsed = target.parse(job.rendered)
        under: dict[str, int] = {}
        for iface in parsed.interfaces:
            under[_same(target, iface.name)] = under.get(_same(target, iface.name), 0) + 1
    except Exception:
        under = {}
    shared: dict[str, list[str]] = {}
    for final, names in _ended(source, target, raw_text, job).items():
        if len(names) < 2 or hardware.intersection(names):
            continue
        counted = sorted(names)
        for name in sorted(names):
            port, dot, unit = name.rpartition(".")
            if (
                len(counted) > max(under.get(final, 0), 1)
                and dot and unit and not unit.strip("0") and port in names
            ):
                counted.remove(name)
        if len(counted) > 1:
            shared[final] = counted
    return shared


def _drops_nobody_decided(source, raw_text: str, job: MigrationJob, entries) -> list[str]:
    """Names the job dropped that neither the pairing, nor a clash,
    nor an entry of the operator's decided -- read from the plan's
    own fields and the entries the test posted, not from the
    engine's account of the names it holds the job for.  An entry
    keyed by a name the config does not use may be keyed by the
    factory name of a port the config calls something else
    (``labelled_ports``), and a unit goes with its port: dropped by a
    decision, it is decided too."""
    plan = job.port_mapping_plan
    uses = {_same(source, name) for name in collect_port_names(source.parse(raw_text))}
    by_factory = {
        _same(source, factory): name for name, factory in plan.labelled_ports.items()
        if _same(source, factory) not in uses
    }
    decided = {
        _same(source, name) for name, where in plan.rename_map.items() if where is None
    } | {_same(source, name) for name in plan.displaced} | {
        _same(source, name) for name, where in plan.sub_interfaces.items() if where is None
    } | {
        by_factory.get(_same(source, key), _same(source, key))
        for key, where in (entries or {}).items() if where is None
    }

    def went_by_a_decision(name: str) -> bool:
        port, dot, unit = _same(source, name).rpartition(".")
        return _same(source, name) in decided or bool(
            dot and unit.isdigit() and port in decided
        )

    return [name for name in job.port_drops if not went_by_a_decision(name)]


def _text_values(node) -> Iterator[str]:
    """Every text value anywhere in a dumped tree."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _text_values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _text_values(value)


def _names_left_behind(source, target, raw_text: str, job: MigrationJob) -> list[str]:
    """Source names that were renamed away or dropped and are STILL in
    the output.

    The output is parsed again with the target codec and every text
    value in it is looked at -- no list of fields, the engine's or
    this file's.  A field the rename pass does not reach, read by a
    renderer, shows up here whatever it is called: RouterOS's factory
    port name did, which the engine's own check could not see because
    its list of places did not have it.

    A moved name may legitimately appear when it is also where some
    surviving name ENDED (``49`` moves to ``25`` while ``25`` is
    dropped) -- or where a port's hardware ended, on a platform that
    keeps that apart from the port's name -- so those are not counted.
    That excuse is also this check's limit: where the moved names are
    a permutation of one another every one of them is a place
    something ended, and it sees nothing.
    :func:`_not_where_the_job_says` is what covers that.
    """
    before = set(_text_values(source.parse(raw_text).model_dump()))
    dropped = set(job.port_drops)
    moved = {
        _same(target, name) for name in dropped | {
            name for name, final in job.port_renames.items() if final != name
        }
    }
    # Compared as the target platform compares names: AOS-S writes a
    # LAG ``trk1`` where it is defined and ``Trk1`` where a VLAN
    # lists it, and that is one name.
    finals = {
        _same(target, job.port_renames.get(text, text))
        for text in before if text not in dropped
    }
    finals.update(
        _same(target, where) for where in job.port_mapping_plan.target_hardware.values()
    )
    finals.update(
        _same(target, where) for where in job.port_mapping_plan.source_hardware.values()
    )
    after = set(_text_values(target.parse(job.rendered).model_dump()))
    return sorted(
        text for text in after
        if _same(target, text) in moved and _same(target, text) not in finals
    )


def _merged_addresses(source, target, raw_text: str, job: MigrationJob) -> dict[str, list[str]]:
    """Output interfaces that carry the addresses of MORE THAN ONE
    source interface -- two interfaces made one, read from the
    rendered output and not from the job's lists."""
    owner: dict[tuple, str] = {}
    for iface in source.parse(raw_text).interfaces:
        for address in (*iface.ipv4_addresses, *iface.ipv6_addresses):
            owner.setdefault((address.ip, address.prefix_length), iface.name)
    merged: dict[str, list[str]] = {}
    for iface in target.parse(job.rendered).interfaces:
        sources = sorted({
            owner[key] for address in (*iface.ipv4_addresses, *iface.ipv6_addresses)
            if (key := (address.ip, address.prefix_length)) in owner
        })
        if len(sources) > 1:
            merged[iface.name] = sources
    return merged


def _shared_hardware(target, job: MigrationJob) -> dict[str, list[str]]:
    """Factory names that more than one interface of the rendered
    output is looked up by: two ports on one piece of hardware under
    two names.  Only a platform that keeps a factory name beside a
    port's own has any (RouterOS)."""
    found: dict[str, set[str]] = {}
    for iface in target.parse(job.rendered).interfaces:
        if iface.default_name:
            found.setdefault(_same(target, iface.default_name), set()).add(iface.name)
    return {where: sorted(names) for where, names in found.items() if len(names) > 1}


def _said(job: MigrationJob, name: str) -> str:
    """Where the job says the port the source config calls *name* is
    on the target: its hardware where the plan records that apart from
    its name, else the name it was given."""
    plan = job.port_mapping_plan
    return plan.target_hardware.get(
        name, plan.source_hardware.get(name, job.port_renames.get(name, name)),
    )


def _not_where_the_job_says(
    source, target, raw_text: str, job: MigrationJob, target_ports: set[str] | None = None,
) -> list[str]:
    """Source interfaces whose config is NOT on the port the job
    says it is on.

    Read from the rendered output.  An interface that carries an
    address no other interface of the source carries is found in the
    output by that address, and the port it is on there -- its factory
    name where the platform keeps one, else its name -- is compared
    with what the job and the plan report.

    This is the check that ties the report to the output.  The two
    below it ask whether an old name is gone; neither asks whether the
    config is where the plan says.  A pairing that was reported and
    never reached the rendered config, or reached it on the wrong
    hardware, fails here whatever names happen to be in the text --
    including when the moved names are a permutation of one another,
    which the old-name check cannot see.

    On a target that finds a port by a factory name, a PAIRED port
    whose output interface has none, under a name that is no port of
    the declared device, is on no hardware at all -- whatever the job
    says of it.  (Given *target_ports*, the declared target's ports;
    without it that case is not judged.)  The engine once rendered
    such a port as "find the port called <the operator's name>" and
    reported exactly that, so comparing report with output agreed.
    The one thing a job may say of such a port is that no line finds
    it by its hardware (``unbound_ports``) -- and then none may.
    """
    unbound = job.port_mapping_plan.unbound_ports
    dropped = set(job.port_drops)
    paired = {pairing.source for pairing in job.port_mapping_plan.used_pairings}
    by_factory = getattr(target, "ports_keep_a_factory_name", False) and target_ports is not None
    owners: dict[tuple, set[str]] = {}
    for iface in source.parse(raw_text).interfaces:
        for address in (*iface.ipv4_addresses, *iface.ipv6_addresses):
            owners.setdefault((address.ip, address.prefix_length), set()).add(iface.name)
    wrong: set[str] = set()
    for iface in target.parse(job.rendered).interfaces:
        on = iface.default_name or iface.name
        for address in (*iface.ipv4_addresses, *iface.ipv6_addresses):
            names = owners.get((address.ip, address.prefix_length), set())
            if len(names) != 1 or names & dropped:
                continue
            (name,) = names
            said = _said(job, name)
            if name in unbound:
                if iface.default_name:
                    wrong.add(
                        f"{name}: the job says no line finds it by its hardware, "
                        f"the output has it on {on}"
                    )
            elif (
                by_factory and name in paired and not iface.default_name
                and _same(target, iface.name) not in target_ports
            ):
                wrong.add(
                    f"{name}: the job says {said}, the output looks it up by "
                    f"the name {iface.name}, which no port of the target has"
                )
            elif _same(target, on) != _same(target, said):
                wrong.add(f"{name}: the job says {said}, the output has it on {on}")
    return sorted(wrong)


def _ports_nobody_reported(source, target, raw_text: str, job: MigrationJob) -> list[str]:
    """Hardware ports in the rendered output that are not where the
    job says ANY source name went.

    The other half of the same tie, for a port that carries no
    address (on AOS-S none does): every port the output names must be
    one the job reports a source name on.  A port left under its
    source name while the job reports it moved is here.  An interface
    the output reads back as a sub-interface of a port it names (a
    RouterOS VLAN interface on a port) stands for that port, not for
    a port of its own.
    """
    dropped = set(job.port_drops)
    said = {
        _same(target, job.port_renames.get(name, name))
        for name in collect_port_names(source.parse(raw_text)) if name not in dropped
    }
    said.update(
        _same(target, where) for where in job.port_mapping_plan.target_hardware.values()
    )
    said.update(
        _same(target, where) for where in job.port_mapping_plan.source_hardware.values()
    )
    # A unit the job reports (``ge-0/0/7.54``) brings its port with it.
    said.update(
        name.rpartition(".")[0] for name in list(said)
        if name.rpartition(".")[2].isdigit() and name.rpartition(".")[0]
    )
    tree = target.parse(job.rendered)
    on_a_port = {
        iface.name: iface.vlan_parent for iface in tree.interfaces
        if iface.dot1q_vlan is not None and iface.vlan_parent
        and iface.interface_type not in ("ianaift:l3ipvlan", "ianaift:l2vlan")
    }
    found = {
        on_a_port.get(name, name)
        for name in collect_hardware_port_names(tree, classify=target.classify_port_name)
    }
    found.update(iface.default_name for iface in tree.interfaces if iface.default_name)
    return sorted(name for name in found if _same(target, name) not in said)


def _is_an_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _refers_to(rendered: str, used: set[str], name: str) -> bool:
    """Whether the output refers to *name* in a LAG's member list or
    as a next hop.

    A parser does not give every name back whole out of a list: the
    RouterOS one cuts a member list at a comma and a next hop at a
    comma, ``@`` and ``%``.  A name of other than plain token
    characters is looked for in the TEXT of the lines that hold a
    list, as it stands and as a RouterOS string holds it (a backslash,
    a quote and a ``$`` escaped) -- not by the engine's own rule for
    what a parser reads, which a guard that shared it could not see
    past.
    """
    if name in used:
        return True
    # A name of plain token characters is read back whole.  Any other
    # is looked for in the text -- whatever it is that is odd about it.
    if re.fullmatch(r"[\w./:+-]+", name):
        return False
    in_a_string = name.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")
    return any(
        name in line or in_a_string in line for line in rendered.splitlines()
        if "slaves=" in line or "gateway=" in line
    )


def _names_nothing_defines(target, job: MigrationJob, target_ports: set[str]) -> list[str]:
    """Paired ports whose name the rendered output USES -- as a LAG
    member or as a next hop -- and nothing in it defines.

    For a target that finds a port by a factory name.  A port that
    carries no address is invisible to
    :func:`_not_where_the_job_says`, and a LAG member or a route's
    interface need have no interface in the config at all.  Such a
    port's name in the output has to be a port of the declared
    target, or an interface the output looks up by a factory name --
    unless the job says the port is looked up by nothing
    (``unbound_ports``).
    """
    if not getattr(target, "ports_keep_a_factory_name", False):
        return []
    plan = job.port_mapping_plan
    tree = target.parse(job.rendered)
    defined = set(target_ports)
    defined.update(_same(target, iface.name) for iface in tree.interfaces if iface.default_name)
    used = {member for lag in tree.lags for member in lag.members}
    for route in tree.static_routes:
        if route.interface:
            used.add(route.interface)
        for hop in (route.gateway or "").split(","):
            hop = hop.partition("@")[0].strip().rpartition("%")[2]
            if hop and not _is_an_address(hop):
                used.add(hop)
    dropped = set(job.port_drops)
    loose = []
    for pairing in plan.used_pairings:
        name = job.port_renames.get(pairing.source, pairing.source)
        if (
            pairing.source not in dropped and pairing.source not in plan.unbound_ports
            and _refers_to(job.rendered or "", used, name)
            and _same(target, name) not in defined
        ):
            loose.append(f"{pairing.source} as {name}")
    return loose


def run_plan_with_models(
    *args, expect_fused: bool = False, free_text: tuple[str, ...] = (), **kwargs,
) -> MigrationJob:
    """The real function, with what must hold of EVERY job checked.

    Every test in this module calls the pipeline through here -- but
    for the few that say why they cannot -- so the
    central promise is checked on each run rather than in one test:

    * no hardware port shares a target name with another name the
      config references -- the grouping recomputed here
      (:func:`_shared_final_names`) -- unless the test says the
      operator asked for it;
    * when the operator did, the plan's record names the same targets;
    * a job with a fused target, or with a port nobody decided, is
      not ``completed``;
    * what the plan says happened to an unplaced port is what the
      job's drop list says happened to it, or to every unit on it
      where the config has no line for the port;
    * read from the RENDERED OUTPUT, parsed again: every interface
      that can be recognised by its address is on the port the job
      says, and on a port at all (:func:`_not_where_the_job_says`);
      the output names no port
      the job does not report (:func:`_ports_nobody_reported`); no
      name that moved or was dropped is still in it
      (:func:`_names_left_behind`); no interface carries the addresses
      of two source interfaces (:func:`_merged_addresses`); no two
      interfaces are looked up by one factory name
      (:func:`_shared_hardware`); no paired port goes by a name
      the output uses and nothing defines
      (:func:`_names_nothing_defines`); and, between two AOS-S
      configs, every VLAN list and LAG member list is the source's
      with each name moved as the job says
      (:func:`_lists_not_where_the_job_says`) -- an AOS-S port
      carries no address, so nothing above can tell one stack
      member's config from another's.

    The two checks that read a port's place off its address, and
    the comparison of lists, are not run on a job a test expects to
    be fused: a parser gives back one interface per name, so where
    two ports share a name the output cannot be read port by port.

    What these can and cannot see is pinned below, in
    ``TestTheChecksOnEveryJobCanFail``: each is handed a job with the
    defect it is for and has to fail.

    *free_text* names a moved name that the output legitimately still
    holds as free text and not as a port: the FortiGate parser names a
    VLAN after its interface, so ``vlan 20 / name DMZ`` survives the
    interface ``DMZ`` being renamed, and should.
    """
    job = migration_pipeline.run_plan_with_models(*args, **kwargs)
    plan = job.port_mapping_plan
    if plan is None or not plan.applied or job.rendered is None:
        return job
    source, target, raw_text = args[0], args[1], args[2]
    declared_target = args[4] if len(args) > 4 else kwargs["target_inventory"]
    target_ports = {_same(target, name) for name in declared_target.names()}
    shared = {
        **_shared_final_names(source, target, raw_text, job),
        **_shared_hardware(target, job),
    }
    logical = _logical_names_shared(source, target, raw_text, job)
    if expect_fused:
        assert shared or logical, "expected two names on one target; the output has none"
        # Each account holds what the output shows of its own names:
        # the plan, the hardware ports; the job, the rest.
        assert {_same(target, t) for t in plan.fused} == set(shared), (
            f"the plan's fused targets are not the output's: {plan.fused} / {shared}"
        )
        assert {_same(target, t) for t in job.fused_ports} == set(logical), (
            f"the job's fused names are not the output's: {job.fused_ports} / {logical}"
        )
    else:
        assert shared == {}, f"two names on one target name: {shared}"
        assert plan.fused == {}, (
            f"the plan reports a fusion the output does not have: {plan.fused}"
        )
        assert logical == {}, f"two logical names on one target name: {logical}"
        assert job.fused_ports == {}, (
            f"the job reports a fusion the output does not have: {job.fused_ports}"
        )
        merged = _merged_addresses(source, target, raw_text, job)
        assert merged == {}, f"two source interfaces in one output interface: {merged}"
        elsewhere = _not_where_the_job_says(source, target, raw_text, job, target_ports)
        assert elsewhere == [], f"config is not on the port the job reports: {elsewhere}"
    unreported = _ports_nobody_reported(source, target, raw_text, job)
    assert unreported == [], f"ports in the output that the job does not report: {unreported}"
    left = [
        name for name in _names_left_behind(source, target, raw_text, job)
        if name not in free_text
    ]
    assert left == [], f"names that moved are still in the output: {left}"
    loose = _names_nothing_defines(target, job, target_ports)
    assert loose == [], f"the output uses a name for a paired port that nothing defines: {loose}"
    if source.name == target.name == "aruba_aoss" and not expect_fused:
        lists = _lists_not_where_the_job_says(raw_text, job)
        assert lists == [], f"VLAN and LAG lists are not the source's, moved as the job says: {lists}"
    if plan.fused or plan.unresolved_ports or plan.unbound_ports:
        assert job.status != MigrationJobStatus.completed, (
            "the plan leaves something open and the job is completed"
        )
    if job.fused_ports or job.unresolved_ports or job.untranslated_ports:
        assert job.status != MigrationJobStatus.completed, (
            "the job leaves names open and is completed"
        )
    # The job lists what the plan does not decide; a name is in one
    # account or the other, never both.
    the_plans = (
        {p.source for p in plan.pairings} | {p.source for p in plan.unplaced}
        | set(plan.unresolved_ports)
    )
    both = sorted(
        the_plans.intersection([*job.unresolved_ports, *job.untranslated_ports])
        | the_plans.intersection(n for names in job.fused_ports.values() for n in names)
    )
    assert both == [], f"names in both accounts, the plan's and the job's: {both}"
    if job.status == MigrationJobStatus.completed:
        undecided = _drops_nobody_decided(
            source, raw_text, job, kwargs.get("port_rename_map"),
        )
        assert undecided == [], f"dropped and nobody decided, in a completed job: {undecided}"
    for port in plan.used_unplaced:
        assert port.dropped == _dropped_by_the_job(source, raw_text, job, port.source), (
            f"{port.source}: dropped is not what the job did"
        )
        assert bool(port.landed) == (not port.dropped), (
            f"{port.source}: landed does not agree with dropped"
        )
    return job


SOURCE_2930F_48G = _device("standalone", {"model": "JL260A"})
TARGET_2930M_48G = _device("stacked", {"model": "JL322A", "modules": {"A": "JL083A"}})
TARGET_2930M_24G = _device("stacked", {"model": "JL320A", "modules": {"A": "JL083A"}})


# ---------------------------------------------------------------------------
# The corridor the feature was built for
# ---------------------------------------------------------------------------


class TestStandalone2930FOntoStacked2930M:
    """2930F-48G (standalone) -> 2930M-48G-PoE+ with a JL083A, stacking
    enabled, one unit.  Every one of the 52 ports has a place."""

    @pytest.fixture(scope="class")
    @classmethod
    def job(cls):
        return run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
        )

    def test_all_fifty_two_ports_land(self, job) -> None:
        plan = job.port_mapping_plan
        assert plan is not None and plan.applied and plan.is_clean
        assert len(plan.used_pairings) == 52
        assert plan.unplaced == [] and plan.off_inventory == []
        assert _held_for_the_account_alone(job)
        assert job.port_drops == []

    def test_access_ports_take_the_member_number(self, job) -> None:
        assert job.port_renames["1"] == "1/1"
        assert job.port_renames["48"] == "1/48"

    def test_built_in_uplinks_become_the_modules_ports(self, job) -> None:
        """``49``-``52`` are the 2930F's built-in SFP cages.  The 2930M
        has no port 49: its uplinks are the module's, ``1/A1``-``1/A4``."""
        assert [job.port_renames[n] for n in ("49", "50", "51", "52")] == [
            "1/A1", "1/A2", "1/A3", "1/A4",
        ]

    def test_the_rendered_config_names_exactly_the_targets_ports(self, job) -> None:
        """Read the output back: its hardware ports are the target
        inventory's, all of them, and nothing is left under a bare
        number."""
        assert _hardware_names(job.rendered) == set(TARGET_2930M_48G.names())

    def test_every_reference_moved(self, job) -> None:
        assert "interface 1/1" in job.rendered
        assert "untagged 1/48,1/A1-1/A4" in job.rendered
        lines = [ln.strip() for ln in job.rendered.splitlines()]
        assert "interface 1" not in lines
        assert not [ln for ln in lines if ln.startswith(("untagged 48", "tagged 35"))]

    def test_the_plan_says_what_each_side_resolved_to(self, job) -> None:
        plan = job.port_mapping_plan
        assert plan.source.members[0].model == "2930F-48G-4SFP"
        assert plan.source.mode == "standalone"
        assert plan.target.members[0].model == "2930M-48G-PoEP"
        assert plan.target.members[0].modules == {"A": "JL083A"}
        assert (plan.target.mode, plan.target.members[0].member_id) == ("stacked", 1)
        assert (plan.source.port_count, plan.target.port_count) == (52, 52)

    def test_the_plan_is_as_well_established_as_its_weaker_side(self, job) -> None:
        """The source is a committed capture; the target rests on HPE's
        documents.  Each pairing carries the weaker of its two ports."""
        plan = job.port_mapping_plan
        assert SOURCE_2930F_48G.evidence == "capture"
        assert plan.evidence == "vendor-doc"
        assert {p.evidence for p in plan.pairings} == {"vendor-doc"}

    def test_no_port_gains_a_slower_or_unpowered_target(self, job) -> None:
        plan = job.port_mapping_plan
        assert not [p for p in plan.pairings if p.slower or p.poe_lost]
        assert not [w for w in job.warnings if w.startswith("port mapping:")]


class TestOntoASmallerSwitch:
    """The same 48-port config onto a 24-port 2930M.  Ports 25-48 have
    nowhere to go; the plan says exactly which, and they are not
    rendered under any name."""

    @pytest.fixture(scope="class")
    @classmethod
    def job(cls):
        return run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_24G,
        )

    def test_the_plan_names_exactly_the_ports_that_do_not_fit(self, job) -> None:
        plan = job.port_mapping_plan
        assert [p.source for p in plan.unplaced] == _bare(25, 24)
        assert {(p.role, p.reason, p.dropped) for p in plan.unplaced} == {
            ("access", "no-position", True),
        }
        assert len(plan.used_pairings) == 28

    def test_they_are_dropped_not_left_under_their_old_names(self, job) -> None:
        """A port left out of the map would keep the name ``25`` — a
        bare number inside a config whose every other port is ``1/N``,
        and a name a stacked switch does not have."""
        assert job.port_drops == _bare(25, 24)
        assert _hardware_names(job.rendered) == set(TARGET_2930M_24G.names())

    def test_the_uplinks_still_land(self, job) -> None:
        assert [job.port_renames[n] for n in ("49", "50", "51", "52")] == [
            "1/A1", "1/A2", "1/A3", "1/A4",
        ]

    def test_it_is_not_reported_as_a_clean_success(self, job) -> None:
        assert job.status == MigrationJobStatus.partial
        assert "Port mapping is incomplete: 24 name(s) in the source config need a decision" in job.error
        (warning,) = [w for w in job.warnings if w.startswith("port mapping:")]
        assert "24 source access port(s)" in warning and "DROPPED" in warning

    def test_deciding_every_unplaced_port_makes_it_clean_again(self) -> None:
        """An operator override for a port — here an explicit drop — is
        the operator having looked at it."""
        decided = dict.fromkeys(_bare(25, 24))
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_24G,
            port_rename_map=decided,
        )
        assert _held_for_the_account_alone(job)
        assert job.port_mapping_plan.overridden == sorted(decided)
        assert job.port_drops == _bare(25, 24)

    def test_deciding_only_some_leaves_it_partial(self) -> None:
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_24G,
            port_rename_map={"25": None},
        )
        assert job.status == MigrationJobStatus.partial
        assert "23 name(s)" in job.error


class TestNoUplinksOnTheTarget:
    def test_uplinks_are_not_spilled_onto_access_ports(self) -> None:
        """A 2930M with an EMPTY bay has no uplink port.  The 2930F's
        four uplinks are reported and dropped — not put on 1/45-1/48
        or anywhere else by guesswork."""
        target = _device("stacked", {"model": "JL322A", "modules": {"A": None}})
        job = run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, target)
        plan = job.port_mapping_plan
        assert [p.source for p in plan.unplaced] == ["49", "50", "51", "52"]
        assert {p.role for p in plan.unplaced} == {"uplink"}
        assert job.port_drops == ["49", "50", "51", "52"]
        assert _hardware_names(job.rendered) == set(target.names())
        assert job.status == MigrationJobStatus.partial


# ---------------------------------------------------------------------------
# Operator overrides
# ---------------------------------------------------------------------------


class TestOperatorOverridesWin:
    def test_an_override_replaces_the_plans_entry(self) -> None:
        """Positional pairing is a pre-fill.  The operator moves the
        last uplink to a different target port; that is what renders."""
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G,
            _device("stacked", {"model": "JL322A", "modules": {"A": "JL083A"}}, {"model": "JL319A"}),
            port_rename_map={"52": "2/1"},
        )
        assert job.port_renames["52"] == "2/1"
        assert job.port_renames["51"] == "1/A3"
        assert job.port_mapping_plan.overridden == ["52"]
        # The plan still records what it would have done.
        assert job.port_mapping_plan.rename_map["52"] == "1/A4"

    def test_an_override_for_a_port_outside_the_plan_is_not_counted(self) -> None:
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
            port_rename_map={"Trk9": "Trk1"},
        )
        assert job.port_mapping_plan.overridden == []

    def test_a_dropped_ports_place_is_free(self) -> None:
        """Same model on both sides: every port is paired with its
        namesake and none is spare.  Drop port 5 and its place on
        the target is free -- a dropped port holds nothing."""
        same = _device("standalone", {"model": "JL260A"})
        kept = run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, same, same)
        assert kept.port_mapping_plan.unused_target == []
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, same, same, port_rename_map={"5": None},
        )
        assert job.port_drops == ["5"]
        assert job.port_mapping_plan.unused_target == ["5"]


# ---------------------------------------------------------------------------
# The tripwire for a wrongly declared source
# ---------------------------------------------------------------------------


class TestWrongSourceModel:
    """The config is from a 48-port switch; the operator declares the
    24-port model.  Twenty-four names in the config are not ports of
    that model."""

    @pytest.fixture(scope="class")
    @classmethod
    def job(cls):
        return run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F,
            _device("standalone", {"model": "JL253A"}), TARGET_2930M_48G,
        )

    def test_the_names_the_model_lacks_are_reported(self, job) -> None:
        assert job.port_mapping_plan.off_inventory == sorted(_bare(29, 24))

    def test_it_is_not_a_clean_success(self, job) -> None:
        assert job.status == MigrationJobStatus.partial
        assert not job.port_mapping_plan.is_clean
        (warning,) = [
            w for w in job.warnings if "not ports of the declared source device" in w
        ]
        assert "24 port name(s)" in warning and "check the source model" in warning

    def test_they_are_not_dropped(self, job) -> None:
        """Off-inventory names are left to the name-shape translator:
        the declaration is what is in doubt, not the config.  Here
        none of them lands on a port the pairing assigned (the
        target's names all carry a member number), so none is lost."""
        assert job.port_drops == []
        assert job.port_mapping_plan.displaced == []
        assert job.port_mapping_plan.unresolved_ports == sorted(_bare(29, 24))

    def test_unless_one_would_land_on_a_port_the_pairing_assigned(self) -> None:
        """The same wrong declaration onto a STANDALONE 48-port 2930F.
        The declared uplinks ``25``-``28`` pair onto ``49``-``52``; the
        real ``49``-``52`` are off-inventory and, left to the
        name-shape translator, would keep those very names.  They
        are dropped instead -- displaced -- so no target port holds
        two source ports."""
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F,
            _device("standalone", {"model": "JL253A"}),
            _device("standalone", {"model": "JL254A"}),
        )
        plan = job.port_mapping_plan
        assert [job.port_renames[n] for n in ("25", "26", "27", "28")] == [
            "49", "50", "51", "52",
        ]
        assert plan.displaced == ["49", "50", "51", "52"]
        assert job.port_drops == ["49", "50", "51", "52"]
        assert job.status == MigrationJobStatus.partial
        (line,) = [w for w in job.warnings if "nobody decided" in w]
        assert "49, 50, 51, 52" in line and "DROPPED" in line


# ---------------------------------------------------------------------------
# Other deployments
# ---------------------------------------------------------------------------


class TestOtherShapes:
    def test_the_same_model_on_both_sides_changes_nothing(self) -> None:
        """Identity pairing.  ``port_renames`` records only names that
        changed, so it is empty — the plan and ``source_ports`` are how
        a client sees the 52 ports."""
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, SOURCE_2930F_48G,
        )
        assert _held_for_the_account_alone(job)
        assert job.port_renames == {}
        assert len(job.port_mapping_plan.pairings) == 52
        assert sorted(job.source_ports, key=int) == _bare(1, 52)
        assert job.port_mapping_plan.evidence == "capture"

    def test_onto_a_vsf_member_that_is_not_member_one(self) -> None:
        target = _device("vsf", {"model": "JL260A", "id": 3})
        job = run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, target)
        assert job.port_renames["1"] == "3/1"
        assert job.port_renames["52"] == "3/52"
        assert job.port_mapping_plan.is_clean

    def test_the_reverse_corridor(self) -> None:
        """A stacked 2930M back onto a standalone 2930F-48G-4SFP+: the
        member number goes, and the module's ports become 49-52."""
        source = _device(
            "stacked", {"model": "JL323A", "id": 1, "modules": {"A": "JL083A"}},
        )
        target = _device("standalone", {"model": "JL254A"})
        job = run_plan_with_models(AOSS, AOSS, CAPTURE_2930M, source, target)
        plan = job.port_mapping_plan
        assert plan.is_clean and len(plan.used_pairings) == 52
        assert job.port_renames["1/1"] == "1"
        assert [job.port_renames[f"1/A{n}"] for n in (1, 2, 3, 4)] == [
            "49", "50", "51", "52",
        ]
        assert _hardware_names(job.rendered) == set(target.names())
        assert source.evidence == "capture"

    def test_a_faster_port_landing_on_a_slower_one_is_flagged(self) -> None:
        """The JL323A's first eight ports are 10G Smart Rate; a
        2930F-48G's first eight are gigabit."""
        source = _device(
            "stacked", {"model": "JL323A", "id": 1, "modules": {"A": "JL083A"}},
        )
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930M, source, _device("standalone", {"model": "JL254A"}),
        )
        slower = [p.source for p in job.port_mapping_plan.pairings if p.slower]
        assert slower == [f"1/{n}" for n in range(1, 9)]
        assert any("land on a slower target port" in w for w in job.warnings)


# ---------------------------------------------------------------------------
# A stack on both sides
# ---------------------------------------------------------------------------

#: Two 2930F-48G-4SFP as one VSF fabric; ``{m}`` is the number of the
#: second member.  NOT a capture: no committed capture names a port of
#: a second member (the five-member template under
#: ``tests/fixtures/real/aruba_aoss`` configures ports of member 1
#: only).  The port names are the ones the family's VSF mode gives --
#: ``<member>/<port>``, uplinks included -- and the ``vsf`` stanza is
#: the nested form of HPE's guide, with placeholder addresses.  Ports
#: 51-52 of each member are the fabric's own links, so nothing else
#: names them.
#:
#: The two members are configured DIFFERENTLY on purpose.  With the
#: same VLANs on both, a config written under the other member's names
#: would read back exactly the same.
_VSF_FABRIC_OF = """; hpStack_WC Configuration Editor; Created on release #WC.16.07.0002
hostname "fabric"
vsf
   enable domain 1
   member 1
      type "JL260A" mac-address aabbcc-000001
      priority 200
      link 1 1/51-1/52
      exit
   member {m}
      type "JL260A" mac-address aabbcc-00000{m}
      link 1 {m}/51-{m}/52
      exit
   port-speed 1g
   exit
trunk 1/49,{m}/49 trk1 lacp
interface 1/1
   name "desk-a"
   exit
interface {m}/1
   name "desk-b"
   exit
interface {m}/48
   name "printer"
   exit
vlan 1
   name "DEFAULT_VLAN"
   no untagged 1/1-1/10,{m}/1-{m}/30
   untagged 1/11-1/48,1/50,{m}/31-{m}/48,{m}/50
   tagged Trk1
   exit
vlan 10
   name "users"
   untagged 1/1-1/10,{m}/1-{m}/4
   tagged Trk1,{m}/50
   ip address 192.0.2.1 255.255.255.0
   exit
vlan 20
   name "voice"
   untagged {m}/5-{m}/30
   tagged Trk1,1/50
   exit
"""
_VSF_FABRIC = _VSF_FABRIC_OF.format(m=2)

#: The same fabric with a third member, which the LAG reaches too.
_VSF_FABRIC_OF_THREE = _VSF_FABRIC.replace(
    "trunk 1/49,2/49 trk1 lacp", "trunk 1/49,2/49,3/49 trk1 lacp",
).replace("   port-speed 1g", """   member 3
      type "JL260A" mac-address aabbcc-000003
      link 1 3/51-3/52
      exit
   port-speed 1g""") + """vlan 30
   name "third"
   untagged 3/1-3/4
   exit
"""

_F48 = {"model": "JL260A"}
_M48 = {"model": "JL322A", "modules": {"A": "JL083A"}}
VSF_PAIR = _device("vsf", {**_F48, "id": 1}, {**_F48, "id": 2})
STACK_PAIR = _device("stacked", {**_M48, "id": 1}, {**_M48, "id": 2})


def _lists_not_where_the_job_says(raw_text: str, job: MigrationJob) -> list[str]:
    """VLAN lists and LAG member lists of the rendered output that
    are not the source's with every name moved to where the job says
    it went.

    An AOS-S port carries no address, so the address checks every job
    gets cannot say which port its config is on -- and between two
    stacks the names of one member are names of the other, so a
    member written under the other's names leaves the SET of names in
    the output exactly right.  What a port does carry is its VLANs and
    its LAG.  This compares, list by list, the names the output holds
    with the names the source holds, each put through the job's own
    report; a VLAN the output has and the source has not is listed
    too.

    Both sides are read with one parser, so a shape that parser reads
    wrongly twice is not seen here, nor a list it does not read.  And
    it is not for a job with two ports on one target: a parser gives
    back one list per name.
    """
    dropped = set(job.port_drops)

    def moved(names) -> set[str]:
        return {
            job.port_renames.get(name, name).casefold() for name in names if name not in dropped
        }

    def differ(where: str, said: set[str], found: set[str]) -> list[str]:
        if said == found:
            return []
        return [
            f"{where}: not in the output {sorted(said - found)}, "
            f"not in the report {sorted(found - said)}"
        ]

    before, after = AOSS.parse(raw_text), AOSS.parse(job.rendered)
    wrong: list[str] = []
    vlans = {vlan.id: vlan for vlan in after.vlans}
    for vlan in before.vlans:
        for kind in ("untagged_ports", "tagged_ports"):
            found = {name.casefold() for name in getattr(vlans.get(vlan.id), kind, [])}
            wrong += differ(f"vlan {vlan.id} {kind}", moved(getattr(vlan, kind)), found)
    for extra in sorted(set(vlans) - {vlan.id for vlan in before.vlans}):
        wrong.append(f"vlan {extra}: in the output and not in the source")
    lags = {lag.name.casefold(): lag for lag in after.lags}
    for lag in before.lags:
        name = job.port_renames.get(lag.name, lag.name).casefold()
        said = set() if lag.name in dropped else moved(lag.members)
        found = {member.casefold() for member in getattr(lags.get(name), "members", [])}
        wrong += differ(f"lag {lag.name} members", said, found)
    return wrong


def _stanza_names(rendered: str) -> dict[str, str]:
    """Interface to the name its stanza gives it, in a rendered config."""
    lines = [line.strip() for line in rendered.splitlines()]
    return {
        line.split()[1]: lines[at + 1].removeprefix("name ").strip('"')
        for at, line in enumerate(lines)
        if line.startswith("interface ") and lines[at + 1].startswith("name ")
    }


def _slashed(names) -> dict[str, str]:
    """The entries of a rename map for ports (a LAG has no slash)."""
    return {name: final for name, final in names.items() if "/" in name}


class TestAStackOnBothSides:
    """A two-member 2930F VSF fabric onto a two-member 2930M stack,
    each member with a JL083A.  Members pair in the order the two
    declarations list them; within a member the ports pair as they do
    on a single switch."""

    @pytest.fixture(scope="class")
    @classmethod
    def job(cls):
        return run_plan_with_models(AOSS, AOSS, _VSF_FABRIC, VSF_PAIR, STACK_PAIR)

    def test_every_used_port_of_both_members_has_a_place(self, job) -> None:
        plan = job.port_mapping_plan
        assert plan.applied and plan.is_clean
        assert job.status == MigrationJobStatus.completed
        assert job.port_drops == [] and plan.unplaced == [] and plan.off_inventory == []
        # 104 ports, less the four the fabric uses as its own links.
        assert len(plan.pairings) == 104 and len(plan.used_pairings) == 100
        assert [p.source for p in plan.pairings if not p.used] == [
            "1/51", "1/52", "2/51", "2/52",
        ]

    def test_each_member_goes_to_the_member_in_its_position(self, job) -> None:
        """An access port keeps its name, member number and all; an
        uplink becomes a module port of the SAME member."""
        assert _slashed(job.port_renames) == {
            "1/49": "1/A1", "1/50": "1/A2", "2/49": "2/A1", "2/50": "2/A2",
        }
        placed = {p.source: (p.target, p.role, p.member_rank, p.position)
                  for p in job.port_mapping_plan.pairings}
        assert placed["1/48"] == ("1/48", "access", 0, 47)
        assert placed["2/48"] == ("2/48", "access", 1, 47)
        assert placed["2/49"] == ("2/A1", "uplink", 1, 0)
        assert placed["2/52"] == ("2/A4", "uplink", 1, 3)
        for source, (target, _role, rank, _position) in placed.items():
            assert (source.partition("/")[0], target.partition("/")[0]) == (
                str(rank + 1), str(rank + 1),
            ), source

    def test_the_plan_says_what_each_stack_is(self, job) -> None:
        plan = job.port_mapping_plan
        assert [(m.rank, m.member_id, m.model) for m in plan.source.members] == [
            (0, 1, "2930F-48G-4SFP"), (1, 2, "2930F-48G-4SFP"),
        ]
        assert [(m.rank, m.member_id, m.model, m.modules) for m in plan.target.members] == [
            (0, 1, "2930M-48G-PoEP", {"A": "JL083A"}),
            (1, 2, "2930M-48G-PoEP", {"A": "JL083A"}),
        ]
        assert (plan.source.mode, plan.target.mode) == ("vsf", "stacked")
        assert (plan.source.port_count, plan.target.port_count) == (104, 104)
        # The fabric's links are ports that take no configuration; the
        # plan carries the family's own words for it -- and says, for
        # each side, that the stack's own configuration is not
        # translated: nothing else on the job does.
        assert any("bound to a VSF link" in caveat for caveat in plan.caveats)
        assert any("the vsf stanza" in c and "is not translated" in c for c in plan.caveats)
        assert any("the stacking stanza" in c and "is not translated" in c for c in plan.caveats)

    def test_the_output_is_written_in_the_target_stacks_names(self, job) -> None:
        names = _hardware_names(job.rendered)
        assert names == {p.target for p in job.port_mapping_plan.used_pairings}
        assert names < set(STACK_PAIR.names())
        # A LAG with a port on each member keeps one on each.
        assert "trunk 1/A1,2/A1 trk1 lacp" in job.rendered
        assert _stanza_names(job.rendered) == {
            "1/1": "desk-a", "2/1": "desk-b", "2/48": "printer",
        }

    def test_every_port_took_its_vlans_with_it(self, job) -> None:
        assert _lists_not_where_the_job_says(_VSF_FABRIC, job) == []
        # ...and two of the lists typed out, so that this does not rest
        # on the job's report alone.
        vlans = {vlan.id: vlan for vlan in AOSS.parse(job.rendered).vlans}
        assert set(vlans[10].untagged_ports) == (
            {f"1/{n}" for n in range(1, 11)} | {f"2/{n}" for n in range(1, 5)}
        )
        assert set(vlans[10].tagged_ports) == {"trk1", "2/A2"}
        assert set(vlans[20].untagged_ports) == {f"2/{n}" for n in range(5, 31)}
        assert set(vlans[20].tagged_ports) == {"trk1", "1/A2"}

    def test_the_fabrics_own_stanza_is_not_carried(self, job) -> None:
        """Which switches the fabric is made of, their addresses and
        its link ports are the SOURCE fabric's.  They are not
        translated (the documents say so), and they do not leak into
        the config of another stack either."""
        for text in ("vsf", "aabbcc", "JL260A", "port-speed", "1/51", "2/52"):
            assert text not in job.rendered, text

    def test_nothing_is_said_where_the_member_numbers_agree(self, job) -> None:
        assert not [w for w in job.warnings if w.startswith("port mapping:")]

    def test_and_back_again(self, job) -> None:
        """The output, as the config of the 2930M stack it now is, onto
        the fabric it came from: every port is back under its name."""
        back = run_plan_with_models(AOSS, AOSS, job.rendered, STACK_PAIR, VSF_PAIR)
        assert back.status == MigrationJobStatus.completed
        assert _slashed(back.port_renames) == {
            "1/A1": "1/49", "1/A2": "1/50", "2/A1": "2/49", "2/A2": "2/50",
        }
        before, after = AOSS.parse(_VSF_FABRIC), AOSS.parse(back.rendered)
        assert [(lag.name, lag.members) for lag in after.lags] == [
            (lag.name, lag.members) for lag in before.lags
        ]
        assert {
            (vlan.id, tuple(sorted(vlan.untagged_ports)), tuple(sorted(vlan.tagged_ports)))
            for vlan in after.vlans
        } == {
            (vlan.id, tuple(sorted(vlan.untagged_ports)), tuple(sorted(vlan.tagged_ports)))
            for vlan in before.vlans
        }
        assert _stanza_names(back.rendered) == {
            "1/1": "desk-a", "2/1": "desk-b", "2/48": "printer",
        }

    def test_members_pair_by_position_not_by_number(self) -> None:
        """A fabric whose second member is number 3 -- member numbers
        stay with a switch when another leaves -- onto a stack numbered
        1 and 2.  Member 3 is the second member, and lands on member 2;
        the plan says in a line why every one of its ports was renamed."""
        raw = _VSF_FABRIC_OF.format(m=3)
        source = _device("vsf", {**_F48, "id": 1}, {**_F48, "id": 3})
        job = run_plan_with_models(AOSS, AOSS, raw, source, STACK_PAIR)
        assert job.status == MigrationJobStatus.completed
        assert job.port_mapping_plan.is_clean
        renames = _slashed(job.port_renames)
        assert (renames["3/1"], renames["3/48"], renames["3/49"], renames["3/50"]) == (
            "2/1", "2/48", "2/A1", "2/A2",
        )
        assert {name for name in renames if name.startswith("1/")} == {"1/49", "1/50"}
        assert "trunk 1/A1,2/A1 trk1 lacp" in job.rendered
        assert not [name for name in _hardware_names(job.rendered) if name.startswith("3/")]
        assert _stanza_names(job.rendered) == {
            "1/1": "desk-a", "2/1": "desk-b", "2/48": "printer",
        }
        assert _lists_not_where_the_job_says(raw, job) == []
        (line,) = [w for w in job.warnings if w.startswith("port mapping:")]
        assert line == (
            "port mapping: stack members pair in the order they are declared, "
            "not by member number: source member 3 with target member 2"
        )

    def test_the_order_of_a_declaration_chooses_which_member_goes_where(self) -> None:
        """The same two stacks, with the fabric's members listed the
        other way round: its member 2 lands on member 1 of the stack.
        Every name of one member is then a name of the other -- the
        renames are a permutation, which no check that looks for an old
        name left behind can read.  The VLAN lists can.  Each member's
        number is declared on the other side too, so the plan calls it
        a crossing and says how to undo it."""
        source = _device("vsf", {**_F48, "id": 2}, {**_F48, "id": 1})
        job = run_plan_with_models(AOSS, AOSS, _VSF_FABRIC, source, STACK_PAIR)
        assert job.status == MigrationJobStatus.completed
        renames = _slashed(job.port_renames)
        assert len(renames) == 100
        assert (renames["1/1"], renames["2/1"], renames["2/48"]) == ("2/1", "1/1", "1/48")
        assert (renames["1/49"], renames["2/49"]) == ("2/A1", "1/A1")
        assert _stanza_names(job.rendered) == {
            "2/1": "desk-a", "1/1": "desk-b", "1/48": "printer",
        }
        assert _lists_not_where_the_job_says(_VSF_FABRIC, job) == []
        vlans = {vlan.id: vlan for vlan in AOSS.parse(job.rendered).vlans}
        assert set(vlans[20].untagged_ports) == {f"1/{n}" for n in range(5, 31)}
        assert set(vlans[20].tagged_ports) == {"trk1", "2/A2"}
        (line,) = [w for w in job.warnings if w.startswith("port mapping:")]
        assert line.startswith(
            "port mapping: 2 stack member(s) are paired with a member of ANOTHER number"
        )
        assert (
            "(source member 2 with target member 1; source member 1 with target member 2)" in line
        )
        assert line.endswith("give them the same place in both lists")

    def test_a_swap_reaches_the_tagged_lists_and_a_lag_on_access_ports(self) -> None:
        """Each of these names is a name another port is renamed TO: a
        list or a LAG renamed twice would put it back.  (The fabric
        above tags uplinks only, and its LAG is the same port of each
        member, so it cannot show that.)"""
        raw = """; hpStack_WC Configuration Editor; Created on release #WC.16.07.0002
hostname "fabric"
trunk 1/5,2/6 trk1 lacp
vlan 1
   name "DEFAULT_VLAN"
   untagged 1/6,2/5
   tagged Trk1
   exit
vlan 10
   name "users"
   untagged 1/1-1/4
   tagged 2/7,Trk1
   exit
vlan 20
   name "voice"
   untagged 2/1-2/4
   tagged 1/7
   exit
"""
        source = _device("vsf", {**_F48, "id": 2}, {**_F48, "id": 1})
        job = run_plan_with_models(AOSS, AOSS, raw, source, STACK_PAIR)
        assert _lists_not_where_the_job_says(raw, job) == []
        vlans = {vlan.id: vlan for vlan in AOSS.parse(job.rendered).vlans}
        assert set(vlans[1].untagged_ports) == {"2/6", "1/5"}
        assert set(vlans[10].untagged_ports) == {"2/1", "2/2", "2/3", "2/4"}
        assert set(vlans[10].tagged_ports) == {"1/7", "trk1"}
        assert set(vlans[20].tagged_ports) == {"2/7"}
        assert "trunk 2/5,1/6 trk1 lacp" in job.rendered

    def test_each_member_is_summarised_with_what_it_is_fitted_with(self) -> None:
        """A different module in each member, and a bay nobody stated:
        the summary a response shows says each member's own."""
        target = _device(
            "stacked", {**_M48, "id": 1},
            {"model": "JL322A", "id": 2, "modules": {"A": "JL078A"}}, {"model": "JL320A", "id": 3},
        )
        assert [(m.member_id, m.modules, m.unstated_bays) for m in target.members] == [
            (1, {"A": "JL083A"}, []), (2, {"A": "JL078A"}, []), (3, {}, ["A"]),
        ]
        names = target.names()
        assert names[51] == "1/A4" and names[52] == "2/1"
        # The JL078A is one QSFP+ port; the third member has no uplink.
        assert [name for name in names if "A" in name] == [
            "1/A1", "1/A2", "1/A3", "1/A4", "2/A1",
        ]

    def test_a_fabric_shaped_like_a_real_one(self) -> None:
        """Links on ACCESS ports, two LAGs that each cross the members,
        and a range of LAG names in the VLAN lists -- none of which the
        fabric above has.  The four ports in the links' positions are
        the four the target has to spare."""
        target = _device(
            "stacked",
            {"model": "JL320A", "id": 1, "modules": {"A": "JL083A"}},
            {"model": "JL320A", "id": 2, "modules": {"A": "JL083A"}},
        )
        source = _device("vsf", {"model": "JL259A", "id": 1}, {"model": "JL259A", "id": 2})
        job = run_plan_with_models(AOSS, AOSS, _VSF_FABRIC_OF_24S, source, target)
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.completed and plan.is_clean
        assert plan.unused_target == ["1/23", "1/24", "2/23", "2/24"]
        assert _slashed(job.port_renames) == {
            f"{member}/{25 + n}": f"{member}/A{1 + n}" for member in (1, 2) for n in range(4)
        }
        assert "trunk 1/22,2/22 trk1 lacp" in job.rendered
        assert "trunk 1/21,2/21 trk2 lacp" in job.rendered
        assert _lists_not_where_the_job_says(_VSF_FABRIC_OF_24S, job) == []
        vlans = {vlan.id: vlan for vlan in AOSS.parse(job.rendered).vlans}
        assert set(vlans[10].tagged_ports) == {"trk1", "trk2"}
        assert set(vlans[1].untagged_ports) == {
            "trk1", "trk2", *(f"{member}/A{n}" for member in (1, 2) for n in (1, 2, 3, 4)),
        }
        for text in ("vsf", "aabbcc", "JL259A", "1/23", "2/24"):
            assert text not in job.rendered, text

    def test_a_member_the_target_does_not_have(self) -> None:
        """Three members onto two.  The third member's ports have no
        member to go to: they are dropped and reported, not put on a
        spare port of another member, and the first two members land
        as they do without it."""
        source = _device("vsf", *({**_F48, "id": n} for n in (1, 2, 3)))
        job = run_plan_with_models(AOSS, AOSS, _VSF_FABRIC_OF_THREE, source, STACK_PAIR)
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.partial
        assert job.port_drops == ["3/1", "3/2", "3/3", "3/4", "3/49"]
        assert plan.unresolved_ports == ["3/1", "3/2", "3/3", "3/4", "3/49"]
        assert {(p.reason, p.dropped, p.member_rank) for p in plan.used_unplaced} == {
            ("no-member", True, 2),
        }
        # The whole member is without a place, whichever of its ports
        # the config uses.
        assert [p.source for p in plan.unplaced] == [
            name for name in source.names() if name.startswith("3/")
        ]
        (line,) = [w for w in job.warnings if "no target member in its position" in w]
        assert line.startswith("port mapping: 5 source port(s)") and line.endswith(
            "3/1, 3/2, 3/3, 3/4, 3/49"
        )
        # The LAG keeps its ports on the two members that are there.
        assert [name.casefold() for name in plan.shrunk_lags] == ["trk1"]
        assert "trunk 1/A1,2/A1 trk1 lacp" in job.rendered
        assert plan.unused_target == ["1/A3", "1/A4", "2/A3", "2/A4"]
        assert _slashed(job.port_renames) == {
            "1/49": "1/A1", "1/50": "1/A2", "2/49": "2/A1", "2/50": "2/A2",
        }
        assert _lists_not_where_the_job_says(_VSF_FABRIC_OF_THREE, job) == []
        assert not [name for name in _hardware_names(job.rendered) if name.startswith("3/")]

    def test_deciding_the_missing_members_ports_completes_the_job(self) -> None:
        source = _device("vsf", *({**_F48, "id": n} for n in (1, 2, 3)))
        decided: dict[str, str | None] = dict.fromkeys(("3/1", "3/2", "3/3", "3/4"))
        # One of them is given a free port of a member that is there.
        decided["3/49"] = "2/A3"
        job = run_plan_with_models(
            AOSS, AOSS, _VSF_FABRIC_OF_THREE, source, STACK_PAIR, port_rename_map=decided,
        )
        assert job.status == MigrationJobStatus.completed and job.error is None
        assert job.port_drops == ["3/1", "3/2", "3/3", "3/4"]
        assert "trunk 1/A1,2/A1,2/A3 trk1 lacp" in job.rendered
        assert job.port_mapping_plan.overridden == sorted(decided)

    def test_a_spare_member_of_the_target_is_listed_and_left_alone(self) -> None:
        target = _device("stacked", *({**_M48, "id": n} for n in (1, 2, 3)))
        job = run_plan_with_models(AOSS, AOSS, _VSF_FABRIC, VSF_PAIR, target)
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.completed and plan.is_clean
        third = [name for name in target.names() if name.startswith("3/")]
        assert len(third) == 52
        assert plan.unused_target == ["1/A3", "1/A4", "2/A3", "2/A4", *third]
        assert not [name for name in _hardware_names(job.rendered) if name.startswith("3/")]

    def test_a_port_a_member_has_no_place_for_is_not_put_on_another_member(self) -> None:
        """A 24-port and a 48-port switch onto a 48-port and a 24-port
        one.  The second source member has twenty-four access ports too
        many for the second target member, and the first target member
        has twenty-four to spare.  They stay spare."""
        raw = (
            "; hpStack_WC Configuration Editor; Created on release #WC.16.07.0002\n"
            'hostname "uneven"\nvlan 1\n   name "DEFAULT_VLAN"\n'
            "   untagged 1/1-1/28,2/1-2/52\n   exit\n"
        )
        source = _device("vsf", {"model": "JL259A", "id": 1}, {**_F48, "id": 2})
        target = _device(
            "stacked", {**_M48, "id": 1},
            {"model": "JL320A", "id": 2, "modules": {"A": "JL083A"}},
        )
        job = run_plan_with_models(AOSS, AOSS, raw, source, target)
        plan = job.port_mapping_plan
        overflow = [f"2/{n}" for n in range(25, 49)]
        assert job.status == MigrationJobStatus.partial
        assert job.port_drops == overflow
        assert {(p.source, p.reason, p.member_rank) for p in plan.used_unplaced} == {
            (name, "no-position", 1) for name in overflow
        }
        spare = [f"1/{n}" for n in range(25, 49)]
        assert plan.unused_target == spare
        assert _hardware_names(job.rendered) == set(target.names()) - set(spare)
        # Each member's uplinks went to its own module.
        assert [job.port_renames[n] for n in ("1/25", "1/28", "2/49", "2/52")] == [
            "1/A1", "1/A4", "2/A1", "2/A4",
        ]
        (line,) = [w for w in job.warnings if w.startswith("port mapping:")]
        assert "24 source access port(s) have no access port left on the target" in line

    def test_an_override_can_send_a_port_to_another_member(self) -> None:
        job = run_plan_with_models(
            AOSS, AOSS, _VSF_FABRIC, VSF_PAIR, STACK_PAIR, port_rename_map={"2/48": "1/A3"},
        )
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.completed
        assert plan.overridden == ["2/48"] and plan.rename_map["2/48"] == "2/48"
        assert _stanza_names(job.rendered) == {
            "1/1": "desk-a", "2/1": "desk-b", "1/A3": "printer",
        }
        assert plan.unused_target == ["1/A4", "2/48", "2/A3", "2/A4"]
        assert _lists_not_where_the_job_says(_VSF_FABRIC, job) == []

    def test_a_stack_onto_a_switch_that_stands_alone(self) -> None:
        """The first member's ports lose their member number; the
        second member has no switch to go to."""
        target = _device("standalone", {"model": "JL254A"})
        job = run_plan_with_models(AOSS, AOSS, _VSF_FABRIC, VSF_PAIR, target)
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.partial
        renames = _slashed(job.port_renames)
        assert (renames["1/1"], renames["1/48"], renames["1/49"], renames["1/50"]) == (
            "1", "48", "49", "50",
        )
        used_of_two = [p.source for p in plan.pairings + plan.unplaced
                       if p.used and p.source.startswith("2/")]
        assert len(used_of_two) == 50 and sorted(job.port_drops) == sorted(used_of_two)
        assert {p.reason for p in plan.used_unplaced} == {"no-member"}
        assert "trunk 49 trk1 lacp" in job.rendered
        assert [name.casefold() for name in plan.shrunk_lags] == ["trk1"]
        assert _hardware_names(job.rendered) == {str(n) for n in range(1, 51)}
        assert _lists_not_where_the_job_says(_VSF_FABRIC, job) == []

    def test_a_fabric_declared_one_member_short(self) -> None:
        """The config names ports of two members and one is declared.
        The second member's names are not ports of the declared source:
        the job says so and is not a success.  The first member is
        paired all the same."""
        source = _device("vsf", {**_F48, "id": 1})
        job = run_plan_with_models(AOSS, AOSS, _VSF_FABRIC, source, STACK_PAIR)
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.partial
        assert len(plan.off_inventory) == 50
        assert {name.partition("/")[0] for name in plan.off_inventory} == {"2"}
        assert plan.unresolved_ports == plan.off_inventory
        (line,) = [w for w in job.warnings if "not ports of the declared source device" in w]
        assert "50 port name(s)" in line and "check the source model" in line
        assert (job.port_renames["1/49"], job.port_renames["1/50"]) == ("1/A1", "1/A2")


#: Two JL259A as a fabric, shaped like a real one: its links are
#: ACCESS ports (23-24 of each member), two LAGs each have a port on
#: both members, and the VLAN lists name the LAGs as a range.  Written
#: after the layout of a config posted on the HPE community
#: ("vlan-tagging-and-trunk-on-a-vsf-setup", 21 Nov 2019); not a copy
#: of it -- placeholder addresses and names.
_VSF_FABRIC_OF_24S = """; hpStack_WC Configuration Editor; Created on release #WC.16.05.0007
hostname "fabric-a"
vsf
   enable domain 9001
   member 1
      type "JL259A" mac-address aabbcc-000001
      priority 255
      link 1 1/23-1/24
      exit
   member 2
      type "JL259A" mac-address aabbcc-000002
      priority 128
      link 1 2/23-2/24
      exit
   port-speed 1g
   exit
trunk 1/22,2/22 trk1 lacp
trunk 1/21,2/21 trk2 lacp
vlan 1
   name "DEFAULT_VLAN"
   no untagged 1/1-1/20,2/1-2/20
   untagged 1/25-1/28,2/25-2/28,Trk1-Trk2
   exit
vlan 10
   name "v10"
   untagged 1/1,2/1
   tagged Trk1-Trk2
   exit
vlan 20
   name "v20"
   untagged 1/2-1/20,2/2-2/20
   tagged Trk1-Trk2
   exit
"""


class TestTheListCheckCanFail:
    """The check the stack tests lean on -- and the every-job wrapper
    calls between two AOS-S configs -- handed each thing it is for."""

    @pytest.fixture(scope="class")
    @classmethod
    def job(cls):
        return run_plan_with_models(AOSS, AOSS, _VSF_FABRIC, VSF_PAIR, STACK_PAIR)

    def test_a_good_job_passes(self, job) -> None:
        assert _lists_not_where_the_job_says(_VSF_FABRIC, job) == []

    def test_one_members_config_under_the_other_members_names(self, job) -> None:
        """The whole output with the two member numbers exchanged: the
        same set of port names, every one a port of the target, and
        nothing where the job says it is."""
        swapped = job.rendered.replace("1/", "@/").replace("2/", "1/").replace("@/", "2/")
        assert _hardware_names(swapped) == _hardware_names(job.rendered)
        wrong = _lists_not_where_the_job_says(
            _VSF_FABRIC, job.model_copy(update={"rendered": swapped}),
        )
        # Every list but the one that holds the LAG alone, and the LAG
        # itself: it has the same port of each member.
        assert [line.partition(":")[0] for line in wrong] == [
            "vlan 1 untagged_ports", "vlan 10 untagged_ports", "vlan 10 tagged_ports",
            "vlan 20 untagged_ports", "vlan 20 tagged_ports",
        ]

    def test_a_port_missing_from_one_list(self, job) -> None:
        spoiled = job.rendered.replace("untagged 2/5-2/30", "untagged 2/6-2/30", 1)
        assert spoiled != job.rendered
        (wrong,) = _lists_not_where_the_job_says(
            _VSF_FABRIC, job.model_copy(update={"rendered": spoiled}),
        )
        assert wrong.startswith("vlan 20 untagged_ports: not in the output ['2/5']")

    def test_a_port_the_report_puts_somewhere_else(self, job) -> None:
        """The output as it is, and a report that says ``2/50`` went to
        ``2/A3``."""
        lying = job.model_copy(update={
            "port_renames": {**job.port_renames, "2/50": "2/A3"},
        })
        wrong = _lists_not_where_the_job_says(_VSF_FABRIC, lying)
        assert len(wrong) == 2
        assert all("['2/a3']" in line and "['2/a2']" in line for line in wrong)

    def test_a_port_the_output_adds_to_a_list(self, job) -> None:
        """A port left in a list beside its new name, or one that was
        dropped and is still there, shows as this.  The port added is in
        no list of VLAN 20: one the VLAN holds untagged as well (``2/7``)
        is read in neither list, a different defect."""
        spoiled = job.rendered.replace("tagged 1/A2,", "tagged 1/A2,1/1,", 1)
        assert spoiled != job.rendered
        (wrong,) = _lists_not_where_the_job_says(
            _VSF_FABRIC, job.model_copy(update={"rendered": spoiled}),
        )
        assert wrong == "vlan 20 tagged_ports: not in the output [], not in the report ['1/1']"

    def test_a_vlan_the_output_lost(self, job) -> None:
        lines = job.rendered.splitlines()
        start = lines.index("vlan 20")
        end = lines.index("   exit", start)
        spoiled = "\n".join(lines[:start] + lines[end + 1:]) + "\n"
        wrong = _lists_not_where_the_job_says(
            _VSF_FABRIC, job.model_copy(update={"rendered": spoiled}),
        )
        assert [line.partition(":")[0] for line in wrong] == [
            "vlan 20 untagged_ports", "vlan 20 tagged_ports",
        ]

    def test_a_vlan_the_source_does_not_have(self, job) -> None:
        spoiled = job.rendered + 'vlan 99\n   name "new"\n   untagged 1/A3\n   exit\n'
        assert _lists_not_where_the_job_says(
            _VSF_FABRIC, job.model_copy(update={"rendered": spoiled}),
        ) == ["vlan 99: in the output and not in the source"]

    def test_a_lag_with_another_port(self, job) -> None:
        spoiled = job.rendered.replace("trunk 1/A1,2/A1 trk1 lacp", "trunk 1/A1,2/A3 trk1 lacp")
        assert spoiled != job.rendered
        assert _lists_not_where_the_job_says(
            _VSF_FABRIC, job.model_copy(update={"rendered": spoiled}),
        ) == ["lag trk1 members: not in the output ['2/a1'], not in the report ['2/a3']"]


# ---------------------------------------------------------------------------
# Flat target profiles as either end
# ---------------------------------------------------------------------------


class TestLegacyProfilesAsDevices:
    """A model no family describes yet can still be declared, through
    its flat target profile — one device, in the one state the profile
    documents."""

    def test_a_profile_works_as_the_target(self) -> None:
        target = inventory_from_profile(PROFILES["aruba_aoss/3810M-48G-PoEP"], "JL083A")
        job = run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, target)
        assert job.port_renames["48"] == "1/48"
        assert job.port_renames["49"] == "1/A1"
        assert job.port_mapping_plan.target.origin == "legacy-profile"
        assert any("list order of a target profile" in w for w in job.warnings)

    def test_cross_vendor_with_a_profile_on_each_side(self) -> None:
        """Catalyst 9300-24UX -> Aruba 3810M-24G.  The access ports
        pair one to one, and a management port is not deleted for want
        of a management interface on AOS-S."""
        ios = get_codec("cisco_iosxe_cli")
        raw = (
            REPO_ROOT / "tests/fixtures/real/cisco_iosxe/user_contrib_cat9300_iosxe1712.txt"
        ).read_text(encoding="utf-8")
        job = run_plan_with_models(
            ios, AOSS, raw,
            inventory_from_profile(PROFILES["cisco_iosxe/C9300-24UX"]),
            inventory_from_profile(PROFILES["aruba_aoss/3810M-24G-PoEP"], "JL083A"),
        )
        plan = job.port_mapping_plan
        assert job.port_renames["TenGigabitEthernet1/0/1"] == "1/1"
        assert job.port_renames["TenGigabitEthernet1/0/24"] == "1/24"
        assert job.port_renames["TenGigabitEthernet1/1/1"] == "1/A1"
        management = [p for p in plan.unplaced if p.role == "mgmt"]
        assert [(p.source, p.dropped) for p in management] == [
            ("GigabitEthernet0/0", False),
        ]
        assert "GigabitEthernet0/0" not in job.port_drops
        assert job.port_renames["GigabitEthernet0/0"] == "oobm"
        assert management[0].landed == "oobm"
        # Kept -- but the target profile lists no management port, and
        # whether the switch has one is not something the plan knows.
        assert "GigabitEthernet0/0" in plan.unresolved_ports
        # 10G multigigabit access ports onto gigabit ones: said, not hidden.
        assert len([p for p in plan.pairings if p.slower]) == 24

    def test_a_name_the_plan_left_alone_cannot_take_an_assigned_port(self) -> None:
        """The same run.  ``AppGigabitEthernet1/0/1`` is not a port of
        the declared source; by name shape it becomes ``1/1`` -- the
        port ``TenGigabitEthernet1/0/1`` was paired onto.  It is
        dropped instead, and the job says so in ``error`` although it
        was already partial for another reason."""
        ios = get_codec("cisco_iosxe_cli")
        raw = (
            REPO_ROOT / "tests/fixtures/real/cisco_iosxe/user_contrib_cat9300_iosxe1712.txt"
        ).read_text(encoding="utf-8")
        job = run_plan_with_models(
            ios, AOSS, raw,
            inventory_from_profile(PROFILES["cisco_iosxe/C9300-24UX"]),
            inventory_from_profile(PROFILES["aruba_aoss/3810M-24G-PoEP"], "JL083A"),
        )
        plan = job.port_mapping_plan
        assert plan.displaced == ["AppGigabitEthernet1/0/1"]
        assert "AppGigabitEthernet1/0/1" in job.port_drops
        assert "AppGigabitEthernet1/0/1" not in job.port_renames
        assert job.port_renames["TenGigabitEthernet1/0/1"] == "1/1"
        assert job.status == MigrationJobStatus.partial
        assert job.error.startswith("The target left out ")
        assert "Port mapping is incomplete:" in job.error
        assert "AppGigabitEthernet1/0/1" in plan.unresolved_ports

    def test_a_catalyst_config_lists_modules_that_are_not_fitted(self) -> None:
        """KNOWN LIMITATION, pinned so it is not mistaken for a clean
        result.  IOS-XE prints the interfaces of EVERY network module
        the chassis could take, whichever one is fitted, plus an
        application-hosting port.  Declared with one module, the other
        modules' names are in the config and not in the inventory, so
        they are reported as off-inventory.  Telling them apart from a
        wrongly declared model needs the Catalyst family data."""
        ios = get_codec("cisco_iosxe_cli")
        raw = (
            REPO_ROOT / "tests/fixtures/real/cisco_iosxe/user_contrib_cat9300_iosxe1712.txt"
        ).read_text(encoding="utf-8")
        job = run_plan_with_models(
            ios, AOSS, raw,
            inventory_from_profile(PROFILES["cisco_iosxe/C9300-24UX"]),
            inventory_from_profile(PROFILES["aruba_aoss/3810M-24G-PoEP"], "JL083A"),
        )
        assert job.port_mapping_plan.off_inventory == [
            "AppGigabitEthernet1/0/1",
            "FortyGigabitEthernet1/1/1", "FortyGigabitEthernet1/1/2",
            "GigabitEthernet1/1/1", "GigabitEthernet1/1/2",
            "GigabitEthernet1/1/3", "GigabitEthernet1/1/4",
            "TwentyFiveGigE1/1/1", "TwentyFiveGigE1/1/2",
        ]

    def test_a_profile_that_lists_no_ports_is_not_modelled(self) -> None:
        """A generic profile with no port list must not read as "a
        device with no ports" — that would drop everything."""
        empty = inventory_from_profile(TargetProfile(vendor="aruba_aoss", model="Generic"))
        job = run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, empty)
        plan = job.port_mapping_plan
        assert plan is not None and not plan.applied
        assert plan.rename_map == {}
        assert job.port_drops == [] and job.port_renames == {}
        assert any("lists no ports" in w for w in job.warnings)
        # Devices were declared and no pairing was made: every name
        # went by name shape, which is what declaring them was for.
        assert job.status == MigrationJobStatus.partial
        assert job.error.startswith(_LEFT_OUT_ONE + " Port mapping was not made: the target device")

    def test_a_plan_that_was_not_made_drops_nothing_of_its_own(self) -> None:
        """Two Junos management ports both become ``oobm`` on AOS-S by
        name shape.  With both devices modelled the second is
        displaced; with no pairing made there is no plan to protect,
        and the output is the ordinary translation's, untouched."""
        junos = get_codec("juniper_junos")
        empty = inventory_from_profile(TargetProfile(vendor="juniper_junos", model="Generic"))
        job = run_plan_with_models(junos, AOSS, _JUNOS_TWO_MGMT, empty, TARGET_2930M_48G)
        plain = run_plan_with_overrides(junos, AOSS, _JUNOS_TWO_MGMT, port_rename_map={})
        plan = job.port_mapping_plan
        assert not plan.applied and plan.displaced == []
        assert plain.port_renames["em0"] == plain.port_renames["em1"] == "oobm"
        assert (job.port_drops, job.port_renames) == (plain.port_drops, plain.port_renames)
        assert job.rendered == plain.rendered


# ---------------------------------------------------------------------------
# It never changes how a failure is reported
# ---------------------------------------------------------------------------


class TestFailuresAreThePipelinesOwn:
    def test_a_parse_failure_is_the_same_failed_job(self, monkeypatch) -> None:
        from netcanon.migration.codecs.base import ParseError

        def boom(_raw):
            raise ParseError("not a config")

        monkeypatch.setattr(AOSS, "parse", boom)
        job = run_plan_with_models(AOSS, AOSS, "x", SOURCE_2930F_48G, TARGET_2930M_48G)
        assert job.status == MigrationJobStatus.failed
        assert job.error == "parse failed: not a config"
        assert job.port_mapping_plan is None

    def test_a_refused_device_class_pair_is_refused_as_before(self, monkeypatch) -> None:
        """The class guard runs before any parse; a refused pair gets
        no plan and no pairing warnings.  No shipped codec pair is
        refused today, so the refusal is forced."""
        refused = SimpleNamespace(compatible=False, reasons=["no class in common"])
        monkeypatch.setattr(migration_pipeline, "check_class_compat", lambda *_: refused)
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
        )
        assert job.status == MigrationJobStatus.failed
        assert job.error.startswith("Device-class guard refused")
        assert job.port_mapping_plan is None and job.rendered is None
        assert not [w for w in job.warnings if w.startswith("port mapping:")]

    def test_input_the_source_codec_does_not_recognise(self) -> None:
        job = run_plan_with_models(
            AOSS, AOSS, "this is not a switch config\n",
            SOURCE_2930F_48G, TARGET_2930M_48G,
        )
        plain = run_plan_with_overrides(
            AOSS, AOSS, "this is not a switch config\n", port_rename_map={},
        )
        assert job.status == plain.status
        assert job.error == plain.error


# ---------------------------------------------------------------------------
# source_ports, with or without models
# ---------------------------------------------------------------------------


class TestSourcePortsAreCaptured:
    def test_every_hardware_port_is_listed_even_when_none_is_renamed(self) -> None:
        """A same-vendor translation renames nothing, so
        ``port_renames`` is empty.  The rename modal used to show "No
        port names recognised" for exactly that reason."""
        job = run_plan_with_overrides(AOSS, AOSS, CAPTURE_2930F, port_rename_map={})
        assert job.port_renames == {}
        assert sorted(job.source_ports, key=int) == _bare(1, 52)

    def test_svis_are_not_hardware_ports(self) -> None:
        """The AOS-S parser gives each routed VLAN an interface named
        ``Vlan<N>``.  It is a name the translator rewrites, and not a
        port a switch model has."""
        tree = AOSS.parse(CAPTURE_2930F)
        every = set(collect_port_names(tree))
        hardware = set(collect_hardware_port_names(tree))
        svis = {n for n in every if n.startswith("Vlan")}
        assert svis and hardware == every - svis

    def test_a_lag_is_not_a_hardware_port_in_either_case(self) -> None:
        """AOS-S prints a trunk as ``trk1`` where it is defined and as
        ``Trk1`` in a VLAN's port list.  Neither spelling is a port;
        the trunk's MEMBERS are."""
        tree = AOSS.parse(_CONFIG_WITH_A_TRUNK)
        every = collect_port_names(tree)
        hardware = collect_hardware_port_names(tree)
        assert {n.lower() for n in every} >= {"trk1", "51", "52"}
        assert not [n for n in hardware if n.lower() == "trk1"]
        assert {"51", "52", "1", "50"} <= set(hardware)

    def test_a_port_named_only_in_a_vlan_list_counts(self) -> None:
        """The 2930F capture has ONE interface stanza; the other 51
        ports appear only in VLAN membership lines.  The parser gives
        each of them a record -- and a tree that holds such a port in
        a VLAN's list alone, as a tree built by hand may, counts it
        all the same."""
        assert CAPTURE_2930F.count("\ninterface ") == 1
        tree = AOSS.parse(CAPTURE_2930F)
        assert len([i for i in tree.interfaces if i.name.isdigit()]) == 52
        assert len(collect_hardware_port_names(tree)) == 52
        tree.interfaces = [i for i in tree.interfaces if not i.name.isdigit()]
        assert len(collect_hardware_port_names(tree)) == 52


class TestTheOtherNamesAreCapturedToo:
    """``source_other_names``: what the translator rewrites that is
    no hardware port.  Between two configs of one codec no rename
    changes such a name and no warning quotes it, and the job said
    nothing of it at all -- so the rename modal had no row for a
    LAG."""

    def test_a_lag_and_a_routed_vlan_on_aoss(self) -> None:
        """In the order the config first uses them, as the sweep
        meets them: the routed VLAN has an interface record, the
        LAG is named by a VLAN's list."""
        text = _CONFIG_WITH_A_TRUNK + "vlan 20\n   ip address 10.20.0.1 255.255.255.0\n   exit\n"
        job = run_plan_with_overrides(AOSS, AOSS, text, port_rename_map={})
        assert job.port_renames == {} and job.warnings == []
        assert job.source_other_names == ["Vlan20", "trk1"]
        assert not set(job.source_other_names) & set(job.source_ports)

    def test_an_entry_keyed_by_one_renames_it(self) -> None:
        """Which is what a row for it is for."""
        job = run_plan_with_overrides(
            AOSS, AOSS, _CONFIG_WITH_A_TRUNK, port_rename_map={"trk1": "trk7"},
        )
        assert job.port_renames == {"trk1": "trk7"}
        assert "trunk 51-52 trk7 lacp" in job.rendered and "tagged Trk7" in job.rendered
        # The names are the SOURCE's, whatever was done with them.
        assert job.source_other_names == ["trk1"]

    def test_the_list_is_the_sources_own(self) -> None:
        junos = get_codec("juniper_junos")
        plain = run_plan_with_overrides(AOSS, AOSS, _CONFIG_WITH_A_TRUNK, port_rename_map={})
        other = run_plan_with_overrides(AOSS, junos, _CONFIG_WITH_A_TRUNK, port_rename_map={})
        declared = run_plan_with_models(
            AOSS, AOSS, _CONFIG_WITH_A_TRUNK, SOURCE_2930F_48G, TARGET_2930M_48G,
        )
        assert plain.source_other_names == ["trk1"]
        assert other.source_other_names == declared.source_other_names == ["trk1"]

    def test_the_bare_pipeline_captures_neither(self) -> None:
        job = migration_pipeline.run_plan(AOSS, AOSS, _CONFIG_WITH_A_TRUNK)
        assert job.source_ports == [] and job.source_other_names == []

    def test_a_reference_to_no_interface_is_one(self) -> None:
        """The translator sweeps a route's interface without asking what
        it names, so a name the config has no stanza for is a name it
        rewrites.  `Null0` in the route that discards is not: it is the
        tree's word for that route, which every renderer writes in its
        own form (up to 0.8.2 it was listed here)."""
        ios = get_codec("cisco_iosxe_cli")
        text = _IOS_ROUTES_TO_NOWHERE + "ip route 10.7.0.0 255.255.0.0 Dialer1\n"
        job = run_plan_with_overrides(ios, ios, text, port_rename_map={})
        assert "Dialer1" in job.source_other_names
        assert "Dialer1" not in job.source_ports
        assert "Null0" not in [*job.source_other_names, *job.source_ports]

    def test_a_vtep_address_is_no_name(self) -> None:
        """Up to 0.8.2 an AOS-CX VTEP's address was kept in the field for
        its source interface, and listed here as a name.  It has a field
        of its own: the loopback that holds it is the name."""
        aoscx = get_codec("aruba_aoscx")
        raw = (
            REPO_ROOT / "tests/fixtures/real/aruba_aoscx/aoscx_dcn_arch3_ebgp_leaf1a.cfg"
        ).read_text(encoding="utf-8")
        job = run_plan_with_overrides(aoscx, aoscx, raw, port_rename_map={})
        assert "192.168.100.1" not in [*job.source_other_names, *job.source_ports]
        assert "loopback 1" in job.source_other_names

    def test_the_two_lists_are_every_name(self) -> None:
        """Each name the translator rewrites is in exactly one of
        them, in the order the config first uses it."""
        checked = 0
        for directory in sorted((REPO_ROOT / "tests/fixtures/real").iterdir()):
            name = DIR_TO_CODEC_NAME.get(directory.name)
            if name is None or not directory.is_dir():
                continue
            codec = get_codec(name)
            for path in sorted(directory.iterdir()):
                if path.suffix.lower() not in {".txt", ".cfg", ".xml", ".conf", ".rsc", ".set"}:
                    continue
                text = path.read_text(encoding="utf-8")
                job = run_plan_with_overrides(codec, codec, text, port_rename_map={})
                every = collect_port_names(codec.parse(text))
                hardware = set(job.source_ports)
                assert job.source_other_names == [n for n in every if n not in hardware], path.name
                assert sorted([*job.source_ports, *job.source_other_names]) == sorted(every), path.name
                checked += len(job.source_other_names)
        assert checked > 200


# ---------------------------------------------------------------------------
# Names the plan does not decide
# ---------------------------------------------------------------------------

_ROUTEROS = """/interface ethernet
set [ find default-name=ether1 ] comment="oob management"
set [ find default-name=sfp-sfpplus1 ] comment="to-core"
/ip address
add address=192.0.2.10/24 interface=ether1
add address=10.0.0.1/30 interface=sfp-sfpplus1
"""

_IOS_BARE_MGMT = """hostname sw
interface GigabitEthernet0/0
 ip address 192.0.2.10 255.255.255.0
!
interface GigabitEthernet1/0/1
 description user
 switchport mode access
 switchport access vlan 10
!
"""

_EOS_MGMT = """hostname sw
interface Management1
   ip address 192.0.2.10/24
!
interface Ethernet1
   description up
!
"""

_IOS_ROUTE_ONLY = """hostname sw
interface GigabitEthernet1/0/1
 description user
!
ip route 10.50.0.0 255.255.0.0 GigabitEthernet1/0/30 10.0.100.254
"""


def _profile(key: str, module: str | None = None) -> Inventory:
    return inventory_from_profile(PROFILES[key], module)


def _find_lines(job: MigrationJob) -> list[str]:
    """The RouterOS lines that look a port up on the device."""
    return [line for line in job.rendered.splitlines() if "find default-name=" in line]


class TestNamesThePlanDoesNotDecide:
    """The pairing decides paired and unplaced data ports.  An unplaced
    management port and an off-inventory name go to the name-shape
    translator -- whose answer may be a port the pairing gave to
    another.  Left unchecked that is two ports fused into one in a job
    that reports success, so the finished run is checked."""

    def test_a_management_port_cannot_take_an_access_ports_name(self) -> None:
        """Two shipped MikroTik profiles.  ``ether1`` is the management
        port of one and the first access port of the other; the first
        SFP+ port is paired onto ``ether1``.  Before the check, both
        addresses ended on one interface and the job was ``completed``."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS,
            _profile("mikrotik_routeros/CCR2004-1G-12S+2XS"),
            _profile("mikrotik_routeros/CRS310-8G+2S+"),
        )
        plan = job.port_mapping_plan
        assert job.port_renames == {"sfp-sfpplus1": "ether1"}
        assert plan.displaced == ["ether1"]
        assert job.port_drops == ["ether1"]
        assert "192.0.2.10" not in job.rendered
        assert job.rendered.count("interface=ether1") == 1
        assert job.status == MigrationJobStatus.partial
        assert plan.unresolved_ports == ["ether1"]
        # The line that finds the port on the TARGET names the target's
        # port, not the source's.
        assert _find_lines(job) == ['set [ find default-name=ether1 ] comment="to-core" disabled=no']

    def test_the_operator_can_place_it_instead(self) -> None:
        """Naming the port in the override map is the operator deciding
        it: it goes where they say and nothing is displaced."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS,
            _profile("mikrotik_routeros/CCR2004-1G-12S+2XS"),
            _profile("mikrotik_routeros/CRS310-8G+2S+"),
            port_rename_map={"ether1": "ether8"},
        )
        assert job.port_renames == {"sfp-sfpplus1": "ether1", "ether1": "ether8"}
        assert job.port_mapping_plan.displaced == []
        assert job.port_drops == []
        assert job.port_mapping_plan.unresolved_ports == []
        assert job.status == MigrationJobStatus.completed
        # This test once pinned everything above while the output said
        # "find the port called ether1 and name it ether8".
        assert sorted(_find_lines(job)) == [
            'set [ find default-name=ether1 ] comment="to-core" disabled=no',
            'set [ find default-name=ether8 ] comment="oob management" disabled=no',
        ]

    def test_a_management_port_the_classifier_does_not_know_is_one(self) -> None:
        """A Catalyst ``GigabitEthernet0/0`` with no ``vrf forwarding
        Mgmt-vrf`` line is not stamped as management by the parser, so
        by name shape it becomes port ``1`` of a standalone 2930F --
        where ``GigabitEthernet1/0/1`` was paired."""
        job = run_plan_with_models(
            get_codec("cisco_iosxe_cli"), AOSS, _IOS_BARE_MGMT,
            _profile("cisco_iosxe/C9300-48P"),
            _device("standalone", {"model": "JL260A"}),
        )
        assert job.port_renames == {"GigabitEthernet1/0/1": "1"}
        assert job.port_mapping_plan.displaced == ["GigabitEthernet0/0"]
        assert job.status == MigrationJobStatus.partial

    def test_a_management_port_the_target_cannot_express_is_reported_dropped(self) -> None:
        """RouterOS has no form for a management interface, so the
        name-shape translator drops ``Management1``.  The plan must not
        go on saying the port was kept, and the job is not complete."""
        job = run_plan_with_models(
            get_codec("arista_eos"), get_codec("mikrotik_routeros"), _EOS_MGMT,
            _profile("arista_eos/DCS-7050SX-64"),
            _profile("mikrotik_routeros/CRS310-8G+2S+"),
        )
        plan = job.port_mapping_plan
        assert job.port_drops == ["Management1"]
        (port,) = plan.used_unplaced
        assert (port.source, port.role, port.dropped) == ("Management1", "mgmt", True)
        assert plan.displaced == []
        assert plan.unresolved_ports == ["Management1"]
        assert job.status == MigrationJobStatus.partial
        (line,) = [w for w in job.warnings if "management port(s)" in w]
        assert "DROPPED" in line and "translated by name shape" not in line

    def test_a_port_named_only_by_a_static_route_is_part_of_the_plan(self) -> None:
        """The rename sweep rewrites a route's interface, so the plan
        has to account for it: port 30 of a 48-port switch has no place
        on a 24-port one, and must not survive under its old name."""
        ios = get_codec("cisco_iosxe_cli")
        job = run_plan_with_models(
            ios, ios, _IOS_ROUTE_ONLY,
            _profile("cisco_iosxe/C9300-48P"), _profile("cisco_iosxe/C9300-24P"),
        )
        assert "GigabitEthernet1/0/30" in job.source_ports
        assert job.port_drops == ["GigabitEthernet1/0/30"]
        assert "GigabitEthernet1/0/30" not in job.rendered
        assert job.status == MigrationJobStatus.partial
        # The translator removes a route with the port it names.  That
        # is a loss the port's own line does not mention.
        assert "ip route" not in job.rendered
        assert job.port_mapping_plan.lost_routes == ["10.50.0.0/16"]
        (line,) = [w for w in job.warnings if "static route(s)" in w]
        assert "removed with it: 10.50.0.0/16" in line

    def test_a_logical_interface_is_not_a_port_of_the_wrong_model(self) -> None:
        """An OPNsense tree does not type its interfaces, so ``lo0`` and
        every ``vlan0.N`` used to count as hardware -- and a correctly
        declared firewall was ``partial``, told to check its source
        model.  The codec's own classifier knows they are not ports."""
        opnsense = get_codec("opnsense")
        raw = (
            REPO_ROOT / "tests/fixtures/real/opnsense/user_contrib_supergate_opn25.xml"
        ).read_text(encoding="utf-8")
        device = _profile("opnsense/Protectli-VP6600-IGC-IXL")
        job = run_plan_with_models(opnsense, opnsense, raw, device, device)
        assert job.source_ports == ["igc0", "ixl0"]
        assert job.port_mapping_plan.off_inventory == []
        # ``partial`` for its filter rules, and for no port.
        assert job.status == MigrationJobStatus.partial
        assert job.error == filters_lost(1)

    def test_a_lag_left_without_ports_is_named(self) -> None:
        """Both members of the trunk are uplinks; the target has none.
        Dropping them leaves a LAG the renderer cannot emit and a VLAN
        that still refers to it."""
        job = run_plan_with_models(
            AOSS, AOSS, _CONFIG_WITH_A_TRUNK, SOURCE_2930F_48G,
            _device("stacked", {"model": "JL322A", "modules": {"A": None}}),
        )
        plan = job.port_mapping_plan
        assert job.port_drops == ["49", "50", "51", "52"]
        assert [name.lower() for name in plan.emptied_lags] == ["trk1"]
        assert any("every member port of 1 LAG(s) was dropped" in w for w in job.warnings)


class TestOverridesThatDoNotFit:
    """An operator's entry always wins.  What it produces is still
    described truthfully."""

    SAME = _device("standalone", {"model": "JL260A"})

    def test_an_override_onto_a_port_the_pairing_uses(self) -> None:
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, self.SAME,
            port_rename_map={"5": "1"}, expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {"1": ["1", "5"]}
        assert job.status == MigrationJobStatus.partial
        assert "1 target port(s) received more than one source port" in job.error
        assert any("1 <- 1, 5" in w for w in job.warnings)

    def test_naming_both_ports_does_not_make_a_fused_target_complete(self) -> None:
        """Acknowledging a port clears a drop.  It cannot clear two
        ports sharing a name."""
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, self.SAME,
            port_rename_map={"5": "1", "1": "1"}, expect_fused=True,
        )
        assert job.status == MigrationJobStatus.partial

    def test_an_override_to_a_name_the_target_does_not_have(self) -> None:
        """Allowed -- the operator may know something the model data
        does not -- and said."""
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, self.SAME,
            port_rename_map={"5": "77"},
        )
        assert job.port_mapping_plan.off_target == ["77"]
        assert _held_for_the_account_alone(job)
        assert any(
            "override target(s) are not names the declared target device lists" in w
            and ": 77;" in w for w in job.warnings
        )

    def test_keeping_unplaced_ports_under_their_old_names(self) -> None:
        """The rename modal's "keep verbatim" sends ``{port: port}``.
        Onto a 24-port switch that keeps 48 access names; four of them
        are names the uplinks were paired onto.  The plan must not say
        those ports "were DROPPED" when the drop list is empty."""
        keep = {n: n for n in _bare(25, 24)}
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G,
            _device("standalone", {"model": "JL253A"}),
            port_rename_map=keep, expect_fused=True,
        )
        plan = job.port_mapping_plan
        assert job.port_drops == []
        assert not [w for w in job.warnings if "were DROPPED" in w]
        assert sorted(plan.fused) == ["25", "26", "27", "28"]
        assert plan.off_target == _bare(29, 20)
        assert job.status == MigrationJobStatus.partial


class TestWhichNamesAreHardware:
    """``collect_hardware_port_names`` -- the set a mapping is made for."""

    def test_a_port_named_only_by_a_route_counts_when_it_is_recognised(self) -> None:
        """A route's interface is a REFERENCE, not evidence that the
        device has such a port: it counts when the classifier says it
        is a port, or the declared inventory lists it."""
        ios = get_codec("cisco_iosxe_cli")
        tree = ios.parse(_IOS_ROUTE_ONLY)
        both = ["GigabitEthernet1/0/1", "GigabitEthernet1/0/30"]
        assert collect_hardware_port_names(tree) == both[:1]
        assert collect_hardware_port_names(tree, classify=ios.classify_port_name) == both
        assert collect_hardware_port_names(tree, always=both[1:]) == both

    def test_a_positive_classification_takes_a_name_out(self) -> None:
        tree = AOSS.parse(_CONFIG_WITH_A_TRUNK)

        def classify(name: str) -> PortIdentity:
            return PortIdentity(kind="loopback" if name == "50" else "unknown")

        assert "50" in collect_hardware_port_names(tree)
        assert "50" not in collect_hardware_port_names(tree, classify=classify)

    def test_unknown_is_never_grounds_for_leaving_a_name_out(self) -> None:
        """On AOS-S the classifier returns ``unknown`` for a real uplink
        named ``A1`` -- which is why the split is not made on it."""
        tree = AOSS.parse(_CONFIG_WITH_A_TRUNK)
        everything = collect_hardware_port_names(tree)
        assert collect_hardware_port_names(
            tree, classify=lambda _name: PortIdentity(kind="unknown"),
        ) == everything

    def test_a_declared_port_counts_whatever_the_classifier_says(self) -> None:
        """A classifier that misreads a real port must not be able to
        take it out of the set a mapping is made for."""
        tree = AOSS.parse(_CONFIG_WITH_A_TRUNK)
        names = collect_hardware_port_names(
            tree,
            classify=lambda _name: PortIdentity(kind="virtual"),
            always=["1", "2"],
        )
        assert names == ["1", "2"]

    def test_a_classifier_that_raises_cannot_fail_the_read(self) -> None:
        """A per-vendor classifier, an arbitrary string from a
        pasted config.  A name one of them chokes on is kept, which is
        what ``unknown`` already means."""
        tree = AOSS.parse(_CONFIG_WITH_A_TRUNK)

        def classify(name: str) -> PortIdentity:
            if name == "50":
                raise ValueError("cannot read this one")
            return PortIdentity(kind="unknown")

        assert "50" in collect_hardware_port_names(tree, classify=classify)

    def test_the_pipeline_protects_a_declared_port_from_its_classifier(self, monkeypatch) -> None:
        """``always=`` is passed: a port of the declared source is part
        of the mapping even if the codec's classifier calls its name
        something else."""
        real = AOSS.classify_port_name
        monkeypatch.setattr(
            AOSS, "classify_port_name",
            lambda name: PortIdentity(kind="virtual") if name == "7" else real(name),
        )
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
        )
        assert job.port_renames["7"] == "1/7"
        assert len(job.port_mapping_plan.used_pairings) == 52


def _tree(**parts) -> CanonicalIntent:
    return CanonicalIntent(**parts)


class TestWhereATreeHoldsPortNames:
    """``collect_port_names`` lists the port names a canonical tree
    holds.  Each place it reads is pinned here, because a place missing
    from it is a name the fusion check never looks at.  That pins the
    list against itself; whether the list is COMPLETE is what the
    experiment in ``test_port_name_universe.py`` looks for, as far as
    the committed captures reach."""

    @pytest.mark.parametrize(
        ("parts", "name"),
        [
            ({"interfaces": [{"name": "p1"}]}, "p1"),
            ({"interfaces": [{"name": "p1", "lag_member_of": "ae0"}]}, "ae0"),
            ({"interfaces": [{"name": "p1", "vrrp_groups": [
                {"group_id": 1, "track_interfaces": ["p9"]}]}]}, "p9"),
            ({"vlans": [{"id": 2, "tagged_ports": ["p2"]}]}, "p2"),
            ({"vlans": [{"id": 2, "untagged_ports": ["p3"]}]}, "p3"),
            ({"lags": [{"name": "ae1", "members": ["p4"]}]}, "ae1"),
            ({"lags": [{"name": "ae1", "members": ["p4"]}]}, "p4"),
            ({"static_routes": [{"destination": "0.0.0.0/0", "interface": "p5"}]}, "p5"),
            ({"dhcp_servers": [{"interface": "p6"}]}, "p6"),
            ({"vxlan_vnis": [{"vni": 10, "vlan_id": 10, "source_interface": "lo0"}]},
             "lo0"),
        ],
    )
    def test_each_place(self, parts: dict, name: str) -> None:
        assert name in collect_port_names(_tree(**parts))

    def test_which_places_are_evidence_of_a_port(self) -> None:
        """An interface stanza, a VLAN list and a LAG member list are
        evidence.  The other places are references: without a
        classifier or an inventory to vouch for them they do not count."""
        tree = _tree(
            interfaces=[{"name": "p1", "lag_member_of": "ae0",
                         "vrrp_groups": [{"group_id": 1, "track_interfaces": ["1"]}]}],
            vlans=[{"id": 2, "tagged_ports": ["p2"], "untagged_ports": ["p3"]}],
            lags=[{"name": "ae1", "members": ["p4"]}],
            static_routes=[
                {"destination": "0.0.0.0/0", "interface": "r1"},
                # The route that discards: its `Null0` is no name.
                {"destination": "10.0.0.0/8", "interface": "Null0"},
            ],
            dhcp_servers=[{"interface": "lan"}],
            vxlan_vnis=[{"vni": 10, "vlan_id": 10, "source_interface": "192.168.100.1"}],
        )
        assert collect_hardware_port_names(tree) == ["p1", "p2", "p3", "p4"]
        physical = collect_hardware_port_names(
            tree, classify=lambda _name: PortIdentity(kind="physical"),
        )
        assert physical == ["p1", "1", "p2", "p3", "p4", "r1", "lan", "192.168.100.1"]

    def test_the_kinds_and_types_that_are_not_hardware(self) -> None:
        """The membership of both sets, written out: a kind moved from
        one to the other changes which names a mapping is made for."""
        assert {
            "lag", "svi", "loopback", "tunnel", "vtep", "virtual", "hw_aggregate",
        } == NON_HARDWARE_PORT_KINDS
        assert {"physical", "breakout", "mgmt"} == HARDWARE_PORT_KINDS
        assert {
            "ianaift:l3ipvlan", "ianaift:l2vlan", "ianaift:ieee8023adLag",
            "ianaift:softwareLoopback", "ianaift:bridge", "ianaift:tunnel",
        } == NON_HARDWARE_INTERFACE_TYPES

    @pytest.mark.parametrize("kind", sorted(NON_HARDWARE_PORT_KINDS))
    def test_a_positive_non_hardware_kind_takes_evidence_out(self, kind: str) -> None:
        tree = _tree(interfaces=[{"name": "x1"}, {"name": "x2"}])
        names = collect_hardware_port_names(
            tree, classify=lambda name: PortIdentity(kind=kind if name == "x1" else "unknown"),
        )
        assert names == ["x2"]

    @pytest.mark.parametrize("kind", sorted(HARDWARE_PORT_KINDS))
    def test_a_hardware_kind_lets_a_reference_in(self, kind: str) -> None:
        tree = _tree(static_routes=[{"destination": "0.0.0.0/0", "interface": "r1"}])
        assert collect_hardware_port_names(
            tree, classify=lambda _name: PortIdentity(kind=kind),
        ) == ["r1"]

    @pytest.mark.parametrize("iftype", sorted(NON_HARDWARE_INTERFACE_TYPES))
    def test_a_non_hardware_type_takes_an_interface_out(self, iftype: str) -> None:
        tree = _tree(interfaces=[
            {"name": "x1", "interface_type": iftype}, {"name": "x2"},
        ])
        assert collect_hardware_port_names(tree, always=["x1"]) == ["x2"]

    def test_a_lag_named_only_by_its_member_is_not_a_port(self) -> None:
        tree = _tree(interfaces=[{"name": "p1", "lag_member_of": "Bond0"}],
                     vlans=[{"id": 2, "tagged_ports": ["bond0"]}])
        assert collect_hardware_port_names(tree) == ["p1"]


# ---------------------------------------------------------------------------
# Names that are not ports of anything
# ---------------------------------------------------------------------------

_IOS_ROUTES_TO_NOWHERE = """hostname sw
interface GigabitEthernet1/0/1
 description user
!
interface GigabitEthernet1/0/2
 description user2
!
ip route 0.0.0.0 0.0.0.0 dhcp
ip route 10.0.0.0 255.0.0.0 Null0
"""


class TestTokensThatAreNotPorts:
    """A route to ``Null0`` (up to 0.8.2; the route that discards is
    no name now, and the sweep does not visit it) or (up to 0.8.2,
    when such a route was not left out) to the keyword ``dhcp``, a
    VTEP source address (up to 0.8.2), a DHCP pool keyed by a zone
    name: the rename sweep visited those fields, and none of them
    holds a port.  A correctly declared
    device must not be told to check its source model on their
    account."""

    def test_a_route_to_null0_or_to_dhcp(self) -> None:
        ios = get_codec("cisco_iosxe_cli")
        same = _profile("cisco_iosxe/C9300-48P")
        job = run_plan_with_models(ios, ios, _IOS_ROUTES_TO_NOWHERE, same, same)
        assert job.source_ports == ["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"]
        assert job.port_mapping_plan.off_inventory == []
        plain = run_plan_with_overrides(ios, ios, _IOS_ROUTES_TO_NOWHERE, port_rename_map={})
        assert plain.source_ports == job.source_ports
        # The default route from DHCP is not in the output, which holds
        # the job; with that line taken out nothing else does.
        assert job.status == MigrationJobStatus.partial
        without = _IOS_ROUTES_TO_NOWHERE.replace("ip route 0.0.0.0 0.0.0.0 dhcp\n", "")
        assert without != _IOS_ROUTES_TO_NOWHERE
        job = run_plan_with_models(ios, ios, without, same, same)
        assert job.status == MigrationJobStatus.completed

    def test_a_vtep_source_address(self) -> None:
        aoscx = get_codec("aruba_aoscx")
        raw = (
            REPO_ROOT / "tests/fixtures/real/aruba_aoscx/aoscx_dcn_arch3_ebgp_leaf1a.cfg"
        ).read_text(encoding="utf-8")
        # Up to 0.8.2 the sweep visited the address as a name; it is a
        # field of its own now, and the loopback that holds it is.
        names = collect_port_names(aoscx.parse(raw))
        assert "192.168.100.1" not in names and "loopback 1" in names
        device = _profile("aruba_aoscx/6300M-48G-PoE4-SFP56")
        job = run_plan_with_models(aoscx, aoscx, raw, device, device)
        assert "192.168.100.1" not in job.source_ports
        assert "192.168.100.1" not in job.port_mapping_plan.off_inventory

    def test_every_real_capture_lists_only_names_its_tree_has_evidence_for(self) -> None:
        """Over the committed corpus: a name in ``source_ports`` either
        has an interface stanza, a VLAN membership or a LAG membership,
        or its own codec's classifier calls it a hardware port."""
        checked = 0
        for name in ("cisco_iosxe_cli", "cisco_iosxr", "aruba_aoscx", "opnsense",
                     "arista_eos", "juniper_junos", "aruba_aoss"):
            codec = get_codec(name)
            folder = {"cisco_iosxe_cli": "cisco_iosxe", "juniper_junos": "junos"}.get(name, name)
            for path in sorted((REPO_ROOT / "tests/fixtures/real" / folder).iterdir()):
                if not path.is_file() or path.suffix in {".md"}:
                    continue
                try:
                    tree = codec.parse(path.read_text(encoding="utf-8", errors="replace"))
                except Exception:
                    continue
                evidenced = {i.name for i in tree.interfaces}
                for vlan in tree.vlans:
                    evidenced.update(vlan.tagged_ports)
                    evidenced.update(vlan.untagged_ports)
                for lag in tree.lags:
                    evidenced.update(lag.members)
                for port in collect_hardware_port_names(tree, classify=codec.classify_port_name):
                    kind = codec.classify_port_name(port).kind
                    assert port in evidenced or kind in HARDWARE_PORT_KINDS, (path.name, port)
                    checked += 1
        assert checked > 500


# ---------------------------------------------------------------------------
# Logical names, and names that clash only with each other
# ---------------------------------------------------------------------------

_FORTIGATE = """config system interface
    edit "dmz"
        set ip 10.10.10.1 255.255.255.0
        set type physical
    next
    edit "fortilink"
        set ip 10.255.1.1 255.255.255.0
        set type aggregate
        set member "port15" "port16"
    next
end
"""

#: A loopback an operator called ``port1``: typed as a loopback by the
#: parser, so no hardware port, and a port by its name.
_FORTIGATE_LOOPBACK = """config system interface
    edit "dmz"
        set ip 10.10.10.1 255.255.255.0
        set type physical
    next
    edit "port1"
        set ip 10.255.1.1 255.255.255.0
        set type loopback
    next
end
"""

_JUNOS_TWO_MGMT = """set system host-name sw
set interfaces em0 unit 0 family inet address 192.0.2.10/24
set interfaces em1 unit 0 family inet address 192.0.2.11/24
set interfaces xe-0/0/0 description up
"""


def _landings(codec: str, profile: str, name: str, final: str, **decided) -> dict[str, str]:
    """What ``_unlisted_landings`` says of a run that gave the FortiOS
    name *name*, which is no port of the config, the name *final*.
    Written out by hand: the translator goes by what the config
    states, and gives no such name a port's."""
    job = SimpleNamespace(port_renames={name: final}, port_drops=[])
    return migration_pipeline._unlisted_landings(
        [name], [], decided, job, get_codec("fortigate_cli"), get_codec(codec),
        list(_profile(profile).names()), True,
    )


class TestTheCheckLooksAtEveryName:
    """The translator rewrites every name in the tree.  The check for
    two names on one target therefore has to read every name too -- a
    check over only the hardware ports the plan was made for misses a
    loopback that the source codec's classifier calls a physical
    port, should the translator take its word.  (An aggregate it calls
    one is a LAG by the config's own list, and is asked nothing.)"""

    @pytest.mark.parametrize("name", ["port99", "DMZ", "mgmt9"])
    @pytest.mark.parametrize(
        ("codec", "target"),
        [
            ("arista_eos", lambda: _profile("arista_eos/DCS-7050SX-64")),
            ("aruba_aoss", lambda: _device("standalone", {"model": "JL260A"})),
            ("juniper_junos", lambda: _profile("juniper_junos/EX4300-48T")),
        ],
    )
    def test_a_loopback_is_no_port_whatever_its_name(self, codec, target, name) -> None:
        """The config states it as a loopback, so it is left under its
        own name with its address, listed, and no port is touched."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec(codec),
            _FORTIGATE_LOOPBACK.replace("port1", name),
            _profile("fortigate/100E"), target(), free_text=(name,),
        )
        plan = job.port_mapping_plan
        assert (plan.displaced, plan.unresolved_ports, plan.fused) == ([], [], {})
        assert plan.landed_off_target == {} and job.port_drops == []
        assert job.untranslated_ports == [name] and list(job.port_renames) == ["dmz"]
        assert "10.255.1.1" in job.rendered and "10.10.10.1" in job.rendered
        assert job.status == MigrationJobStatus.partial

    @pytest.mark.parametrize(
        ("codec", "target", "taken"),
        [
            ("arista_eos", lambda: _profile("arista_eos/DCS-7050SX-64"), "Ethernet1"),
            ("aruba_aoss", lambda: _device("standalone", {"model": "JL260A"}), "1"),
        ],
    )
    def test_a_loopback_cannot_take_a_paired_ports_name(self, codec, target, taken) -> None:
        """A loopback keeps its own name, and it is called what the
        target calls the port ``dmz`` was paired onto.  The port has
        the name; the loopback is left out, and a comment line of the
        output says what it held."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec(codec),
            _FORTIGATE_LOOPBACK.replace("port1", taken),
            _profile("fortigate/100E"), target(), free_text=(taken,),
        )
        assert taken not in job.source_ports        # it is not a hardware port...
        assert job.unresolved_ports == [taken]      # ...and it is still checked
        assert job.port_drops == [taken] and job.port_renames == {"dmz": taken}
        (said,) = [line for line in job.rendered.splitlines() if "10.255.1.1" in line]
        assert f"loopback {taken} -- review: left out: dmz of the source" in said
        assert "10.10.10.1" in job.rendered
        assert job.status == MigrationJobStatus.partial

    @pytest.mark.parametrize(
        ("codec", "target"),
        [
            ("arista_eos", lambda: _profile("arista_eos/DCS-7050SX-64")),
            ("aruba_aoss", lambda: _device("standalone", {"model": "JL260A"})),
        ],
    )
    def test_a_hardware_switch_read_as_a_port_cannot_either(self, codec, target) -> None:
        """A FortiOS hardware switch called ``DMZ`` is typed as a plain
        port, and becomes the first port of every target.  This input
        changes when the parser reads ``set type hard-switch``."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec(codec),
            _FORTIGATE_LOOPBACK.replace("port1", "DMZ").replace("loopback", "hard-switch"),
            _profile("fortigate/100E"), target(), free_text=("DMZ",),
        )
        plan = job.port_mapping_plan
        assert plan.displaced == job.port_drops == plan.unresolved_ports == ["DMZ"]
        assert "10.255.1.1" not in job.rendered and "10.10.10.1" in job.rendered
        assert job.status == MigrationJobStatus.partial

    def test_a_loopback_cannot_take_a_spare_port_of_the_target_either(self) -> None:
        """Nothing else holds ``ge-0/0/9``, the loopback's own name:
        not a fusion, and still a loopback's address on a physical
        port of the declared target.  It is left out, and a comment
        line of the output says what it held."""
        target = _profile("juniper_junos/EX4300-48T")
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("juniper_junos"),
            _FORTIGATE_LOOPBACK.replace("port1", "ge-0/0/9"),
            _profile("fortigate/100E"), target, free_text=("ge-0/0/9",),
        )
        assert "ge-0/0/9" in target.names()
        assert job.port_mapping_plan.displaced == ["ge-0/0/9"]
        (said,) = [line for line in job.rendered.splitlines() if "10.255.1.1" in line]
        assert said.startswith("#") and (
            "loopback ge-0/0/9 -- review: left out: the declared target device "
            "has a port of this name; it holds address 10.255.1.1/24"
        ) in said
        assert job.status == MigrationJobStatus.partial

    @pytest.mark.parametrize(
        ("codec", "target"),
        [
            ("arista_eos", lambda: _profile("arista_eos/DCS-7050SX-64")),
            ("aruba_aoss", lambda: _device("standalone", {"model": "JL260A"})),
            ("juniper_junos", lambda: _profile("juniper_junos/EX4300-48T")),
        ],
    )
    def test_an_aggregate_is_no_port_whatever_its_name(self, codec, target) -> None:
        """The stock FortiGate ``fortilink`` aggregate, which the
        classifier calls ``physical`` too, is in the config's list of
        LAGs.  It was displaced and dropped, its address with it; it is
        left under its own name now, and listed, as an aggregate the
        classifier cannot read is."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec(codec), _FORTIGATE,
            _profile("fortigate/100E"), target(),
        )
        plan = job.port_mapping_plan
        assert (plan.displaced, plan.unresolved_ports, plan.fused) == ([], [], {})
        assert job.port_drops == [] and job.untranslated_ports == ["fortilink"]
        assert "10.255.1.1" in job.rendered and "10.10.10.1" in job.rendered
        assert job.status == MigrationJobStatus.partial
        assert "Port names are not settled: 1 name(s) could not be read" in job.error
        assert "Port mapping is incomplete" not in job.error
        assert sum("outside any LAG" in line for line in job.warnings) == 1

    def test_the_operator_can_give_the_aggregate_a_name(self) -> None:
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("arista_eos"), _FORTIGATE,
            _profile("fortigate/100E"), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"fortilink": "Port-Channel1"},
        )
        assert job.port_renames["fortilink"] == "Port-Channel1"
        assert job.port_mapping_plan.displaced == []

    def test_an_operator_decided_name_is_never_displaced(self) -> None:
        """Displacement is for names NOBODY decided.  If the operator
        points the aggregate at the paired port, that is theirs: it is
        done, and reported as a fused target."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("arista_eos"), _FORTIGATE,
            _profile("fortigate/100E"), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"fortilink": "Ethernet1"}, expect_fused=True,
        )
        plan = job.port_mapping_plan
        assert plan.displaced == [] and job.port_drops == []
        assert plan.fused == {"Ethernet1": ["dmz", "fortilink"]}
        assert job.status == MigrationJobStatus.partial

    def test_names_that_clash_only_with_each_other_do_not_all_lose(self) -> None:
        """A Junos EX4600 has two management ports.  Onto AOS-S both
        become ``oobm``.  Nobody decided either, so the first keeps the
        name -- its place was good -- and only the second is dropped.
        Dropping both would lose the management address altogether."""
        job = run_plan_with_models(
            get_codec("juniper_junos"), AOSS, _JUNOS_TWO_MGMT,
            _profile("juniper_junos/EX4600-40F"),
            _device("stacked", {"model": "JL322A", "id": 1, "modules": {"A": "JL083A"}}),
        )
        plan = job.port_mapping_plan
        assert job.port_renames["em0"] == "oobm"
        assert "192.0.2.10" in job.rendered and "192.0.2.11" not in job.rendered
        assert plan.displaced == ["em1"] and job.port_drops == ["em1"]
        assert plan.unresolved_ports == ["em0", "em1"]


class TestTheRuleOnWrittenOutOutcomes:
    """``_undecided_clashes`` on outcomes written out by hand: the
    rule itself, apart from what any codec makes of a name.  Every
    case above reaches the rule through a target port; these are the
    ones that do not."""

    @staticmethod
    def _losers(every, used, merged, renames, drops=(), target=("1", "2")) -> list[str]:
        job = SimpleNamespace(port_renames=dict(renames), port_drops=list(drops))
        return migration_pipeline._undecided_clashes(
            list(every), list(used), dict(merged), job, list(target),
        )

    def test_a_logical_name_sharing_a_name_the_target_does_not_list(self) -> None:
        """The operator sent port ``a`` to a name outside the target
        inventory, and an aggregate nobody decided ends there too.
        ``X`` is no port of the target, so nothing but a comparison
        over EVERY name can see the two together."""
        assert self._losers(
            every=["a", "agg"], used=["a"], merged={"a": "X"},
            renames={"a": "X", "agg": "X"},
        ) == ["agg"]

    def test_a_hardware_port_keeps_the_name_ahead_of_a_logical_one(self) -> None:
        """Nobody decided either name.  The aggregate comes first in
        the config; the port is still the one that keeps the name."""
        assert self._losers(
            every=["agg", "p9"], used=["p9"], merged={},
            renames={"agg": "Y", "p9": "Y"},
        ) == ["agg"]

    def test_every_undecided_name_loses_to_a_decided_one(self) -> None:
        """Three names on one target, one of them decided by the
        operator: both undecided ones lose, in whatever order."""
        assert self._losers(
            every=["agg1", "a", "agg2"], used=["a"], merged={"a": "X"},
            renames={"agg1": "X", "a": "X", "agg2": "X"},
        ) == ["agg1", "agg2"]

    def test_two_logical_names_alone_are_left_as_the_translator_made_them(self) -> None:
        """No hardware port is involved and the shared name is not a
        port of the target: what the ordinary translation does with
        two loopbacks is not this check's to change."""
        assert self._losers(
            every=["lo0", "lo1"], used=[], merged={},
            renames={"lo0": "Z", "lo1": "Z"},
        ) == []

    def test_a_name_already_dropped_clashes_with_nothing(self) -> None:
        assert self._losers(
            every=["a", "agg"], used=["a"], merged={"a": "X"},
            renames={"a": "X", "agg": "X"}, drops=["agg"],
        ) == []

    def test_a_logical_name_left_under_its_own_name_on_a_target_port(self) -> None:
        """The run renamed nothing: the name went through as it was,
        and as it was it is a port of the target."""
        assert self._losers(
            every=["1"], used=[], merged={}, renames={},
        ) == ["1"]


class TestAKeptManagementPort:
    """A management port with no management port in the target model is
    kept by the name-shape translator where the target has a form for
    one.  Whether the target DEVICE has a management interface is not
    something the plan knows -- a 2930F has none -- so the port needs a
    decision, and the job says where it went."""

    CONFIG = """hostname sw
interface GigabitEthernet0/0
 vrf forwarding Mgmt-vrf
 ip address 192.0.2.10 255.255.255.0
!
interface GigabitEthernet1/0/1
 description user
!
"""

    def _run(self, **kwargs) -> MigrationJob:
        return run_plan_with_models(
            get_codec("cisco_iosxe_cli"), AOSS, self.CONFIG,
            _profile("cisco_iosxe/C9300-48P"), _device("standalone", {"model": "JL260A"}),
            **kwargs,
        )

    def test_it_is_kept_and_the_job_is_not_complete(self) -> None:
        job = self._run()
        (port,) = job.port_mapping_plan.used_unplaced
        assert (port.role, port.dropped, port.landed) == ("mgmt", False, "oobm")
        assert "oobm" in job.rendered
        assert job.port_mapping_plan.unresolved_ports == ["GigabitEthernet0/0"]
        assert job.status == MigrationJobStatus.partial
        assert "Unplaced ports were dropped" not in job.error
        (line,) = [w for w in job.warnings if "management port(s)" in w]
        assert "GigabitEthernet0/0 -> oobm" in line

    @pytest.mark.parametrize("answer", ["oobm", None])
    def test_naming_it_is_the_decision(self, answer) -> None:
        job = self._run(port_rename_map={"GigabitEthernet0/0": answer})
        plan = job.port_mapping_plan
        assert plan.unresolved_ports == [] and plan.off_target == []
        assert job.status == MigrationJobStatus.completed
        assert ("oobm" in job.rendered) == (answer is not None)


# ---------------------------------------------------------------------------
# What a dropped port takes with it
# ---------------------------------------------------------------------------


_FORTIGATE_DHCP = """config system interface
    edit "wan1"
        set ip 192.0.2.10 255.255.255.0
        set type physical
    next
    edit "internal1"
        set ip 10.1.0.1 255.255.255.0
        set type physical
    next
end
config system dhcp server
    edit 1
        set default-gateway 10.1.0.1
        set netmask 255.255.255.0
        set interface "internal1"
        config ip-range
            edit 1
                set start-ip 10.1.0.50
                set end-ip 10.1.0.200
            next
        end
    next
end
"""


class TestWhatADroppedPortTakesWithIt:
    def test_a_lag_that_loses_some_members(self) -> None:
        config = _CONFIG_WITH_A_TRUNK.replace("trunk 51-52 trk1", "trunk 48,51 trk1").replace(
            "untagged 1-50", "untagged 1-47,49-50,52",
        )
        job = run_plan_with_models(
            AOSS, AOSS, config, SOURCE_2930F_48G,
            _device("stacked", {"model": "JL322A", "modules": {"A": None}}),
        )
        plan = job.port_mapping_plan
        assert "51" in job.port_drops and "48" not in job.port_drops
        assert [name.lower() for name in plan.shrunk_lags] == ["trk1"]
        assert plan.emptied_lags == []
        assert any("lost a member port" in w for w in job.warnings)

    def test_an_operators_own_drop_reports_its_route_too(self) -> None:
        ios = get_codec("cisco_iosxe_cli")
        same = _profile("cisco_iosxe/C9300-48P")
        job = run_plan_with_models(
            ios, ios, _IOS_ROUTE_ONLY, same, same,
            port_rename_map={"GigabitEthernet1/0/30": None},
        )
        assert job.status == MigrationJobStatus.completed
        assert job.port_mapping_plan.lost_routes == ["10.50.0.0/16"]

    def test_a_dhcp_pool_bound_to_a_dropped_port(self) -> None:
        """The translator removes a pool whose interface is dropped.
        The job lists the port; the plan says the pool went too."""
        fortigate = get_codec("fortigate_cli")
        same = _profile("fortigate/60F")
        kept = run_plan_with_models(fortigate, fortigate, _FORTIGATE_DHCP, same, same)
        assert "config system dhcp server" in kept.rendered
        assert kept.port_mapping_plan.lost_dhcp_pools == []
        job = run_plan_with_models(
            fortigate, fortigate, _FORTIGATE_DHCP, same, same,
            port_rename_map={"internal1": None},
        )
        assert "config system dhcp server" not in job.rendered
        assert job.port_mapping_plan.lost_dhcp_pools == ["10.1.0.0/24"]
        assert any(
            "1 DHCP pool(s) bound to a dropped port were removed with it" in w
            for w in job.warnings
        )

    def test_a_lag_whose_membership_is_stated_on_its_members(self, monkeypatch) -> None:
        """Some trees name a LAG's members only through each member's
        ``lag_member_of``.  The LAG is emptied all the same."""
        tree = AOSS.parse(_CONFIG_WITH_A_TRUNK)
        for lag in tree.lags:
            for member in lag.members:
                tree.interfaces.append(
                    CanonicalInterface(name=member, lag_member_of=lag.name),
                )
            lag.members = []
        assert all(not lag.members for lag in tree.lags)
        real = AOSS.parse
        seen: list[str] = []

        def parse(raw: str):
            seen.append(raw)
            return tree.model_copy(deep=True) if len(seen) == 1 else real(raw)

        monkeypatch.setattr(AOSS, "parse", parse)
        # Not through the wrapper: it parses the source again, and the
        # parse is patched to answer once.
        job = migration_pipeline.run_plan_with_models(
            AOSS, AOSS, _CONFIG_WITH_A_TRUNK, SOURCE_2930F_48G,
            _device("stacked", {"model": "JL322A", "modules": {"A": None}}),
        )
        assert [n.lower() for n in job.port_mapping_plan.emptied_lags] == ["trk1"]


# ---------------------------------------------------------------------------
# Sub-interfaces
# ---------------------------------------------------------------------------

_JUNOS_UNITS = (
    REPO_ROOT / "tests/fixtures/real/junos/tsg8139_evpn_leaf_dhcpv6_junos232.set"
).read_text(encoding="utf-8")


#: What the AOS-S renderer writes for unit ``1.54`` of port 1, which
#: has no tag: AOS-S writes a unit of a port only as the VLAN of its
#: tag.
_AOSS_NO_UNIT_OF_A_PORT = (
    "; review: interface 1.54 is a unit of 1 with no 802.1Q tag read for it, "
    "and AOS-S writes a unit of a port only as the VLAN of its tag; not written"
)

#: An IOS-XE sub-interface whose stanza states no ``encapsulation``.
_IOS_UNIT_WITH_NO_TAG = "\n".join([
    "!", "version 17.9", "hostname r1", "!",
    "interface GigabitEthernet1/0/1", " description PARENT", "!",
    "interface GigabitEthernet1/0/1.54", " ip address 10.54.0.1 255.255.255.0", "!",
    "interface GigabitEthernet1/0/2", " description OTHER", "!", "end", "",
])

#: An AOS-CX sub-interface, with tag 300, which is not its number.
_AOSCX_UNIT = "\n".join([
    "!Version ArubaOS-CX FL.10.10.1010", "hostname r1", "!",
    "interface 1/1/1", "    no shutdown", "    routing", "    description PARENT",
    "interface 1/1/1.54", "    no shutdown", "    encapsulation dot1q 300",
    "    ip address 10.54.0.1/24",
    "interface 1/1/2", "    no shutdown", "    routing", "    ip address 10.2.0.1/24", "",
])

#: The same, with a stanza that states no tag.
_AOSCX_UNIT_WITH_NO_TAG = _AOSCX_UNIT.replace("    encapsulation dot1q 300\n", "")

#: An IOS-XE unit typed in another letter case than its port, tagged.
_IOS_UNIT_IN_ANOTHER_CASE = "\n".join([
    "!", "version 17.9", "hostname r1", "!",
    "interface GigabitEthernet1/0/1", " description PARENT", "!",
    "interface gigabitethernet1/0/1.54", " encapsulation dot1Q 54",
    " ip address 10.54.0.1 255.255.255.0", "!",
    "interface GigabitEthernet1/0/2", " description OTHER", "!", "end", "",
])

#: A Junos unit 0 that carries a tag, beside a unit 10, on one port.
_JUNOS_TAGGED_UNIT_0 = "\n".join([
    "set system host-name sw",
    "set interfaces ge-0/0/1 description PARENT",
    "set interfaces ge-0/0/1 vlan-tagging",
    "set interfaces ge-0/0/1 unit 0 vlan-id 54",
    "set interfaces ge-0/0/1 unit 0 family inet address 10.54.0.1/24",
    "set interfaces ge-0/0/1 unit 10 vlan-id 10",
    "set interfaces ge-0/0/1 unit 10 family inet address 10.1.0.1/24",
    "set interfaces ge-0/0/2 description OTHER",
    "",
])

#: A unit of a unit: a name no running-config prints.
_JUNOS_UNIT_OF_A_UNIT = "\n".join([
    "set system host-name r1",
    "set interfaces ge-0/0/1 unit 54 vlan-id 54",
    "set interfaces ge-0/0/1 unit 54 family inet address 10.54.0.1/24",
    "set interfaces ge-0/0/1.54 unit 2 family inet address 10.54.2.1/24",
    "set interfaces ge-0/0/2 unit 0 family inet address 10.2.0.1/24",
    "",
])


#: Where each unit of that capture is on an Arista 7050SX-64, back
#: to its name in the capture.
_JUNOS_UNIT_OF = {
    "Ethernet1.54": "ge-0/0/0.54", "Ethernet1.55": "ge-0/0/0.55",
    "Ethernet2.54": "ge-0/0/1.54", "Ethernet2.55": "ge-0/0/1.55",
}


def _standalone(vendor: str, model: str) -> Inventory:
    return compile_deployment(
        Deployment(vendor=vendor, mode="standalone", members=[MemberSpec(model=model)]),
        REGISTRY,
    )


_NCS540 = "N540-24Z8Q2C-SYS"

#: An NCS 540 whose port 0 has an address and whose port 1 has only a
#: unit: the config has no line for port 1 itself.
_IOSXR_UNIT_OF_PORT_1 = "\n".join([
    "hostname r1",
    "interface TenGigE0/0/0/0",
    " ipv4 address 10.1.0.1 255.255.255.0",
    "!",
    "interface TenGigE0/0/0/1.100",
    " ipv4 address 10.1.100.1 255.255.255.0",
    " encapsulation dot1q 100",
    "!",
    "end", "",
])


class TestSubInterfaces:
    """``ge-0/0/0.54`` is a port of no inventory; its parent is."""

    def test_a_unit_whose_port_has_no_line_follows_the_pairing(self) -> None:
        """IOS XR to EOS.  Port 1 has no line of its own, only its
        unit: the port is paired all the same, and the unit is a
        sub-interface of the port it was paired with.  It was given
        the name the shape of its name gives, ``Ethernet1.100`` --
        port 1's VLAN on the port port 0 was paired with -- and held
        the job as a name of no inventory."""
        eos = get_codec("arista_eos")
        job = run_plan_with_models(
            get_codec("cisco_iosxr"), eos, _IOSXR_UNIT_OF_PORT_1,
            _standalone("cisco_iosxr", _NCS540), _profile("arista_eos/DCS-7050SX-64"),
        )
        plan = job.port_mapping_plan
        paired = {pairing.source: pairing.target for pairing in plan.used_pairings}
        assert paired == {"TenGigE0/0/0/0": "Ethernet1", "TenGigE0/0/0/1": "Ethernet2"}
        assert plan.sub_interfaces == {"TenGigE0/0/0/1.100": "Ethernet2.100"}
        assert plan.off_inventory == [] and job.port_drops == []
        assert job.status == MigrationJobStatus.completed, job.error
        tags = {iface.name: iface.dot1q_vlan for iface in eos.parse(job.rendered).interfaces}
        assert tags["Ethernet2.100"] == 100
        assert "Ethernet1.100" not in tags

    def test_an_entry_that_sends_a_port_where_a_unit_is_shares_it(self) -> None:
        """Port 0 sent to the port port 1 is paired with: port 1's
        unit is on that port, and the plan says the two ports share
        it, though the config has no line for port 1."""
        job = run_plan_with_models(
            get_codec("cisco_iosxr"), get_codec("arista_eos"), _IOSXR_UNIT_OF_PORT_1,
            _standalone("cisco_iosxr", _NCS540), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"TenGigE0/0/0/0": "Ethernet2"}, expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {
            "Ethernet2": ["TenGigE0/0/0/0", "TenGigE0/0/0/1"],
        }
        assert job.status == MigrationJobStatus.partial

    def test_a_port_with_no_line_is_reported_as_its_units_went(self) -> None:
        """Onto an 8201, where neither port has a place and nobody
        decided: port 1 went as its unit went, dropped -- the plan
        does not say it was kept under its own name."""
        xr = get_codec("cisco_iosxr")
        job = run_plan_with_models(
            xr, xr, _IOSXR_UNIT_OF_PORT_1,
            _standalone("cisco_iosxr", _NCS540), _standalone("cisco_iosxr", "8201-SYS"),
        )
        plan = job.port_mapping_plan
        assert [(p.source, p.dropped, p.landed) for p in plan.used_unplaced] == [
            ("TenGigE0/0/0/0", True, ""), ("TenGigE0/0/0/1", True, ""),
        ]
        assert plan.sub_interfaces == {"TenGigE0/0/0/1.100": None}
        assert "TenGigE0/0/0/1.100" in job.port_drops
        assert job.status == MigrationJobStatus.partial

    def test_between_two_configs_of_one_codec_a_unit_follows_its_port(self) -> None:
        """With the same model declared on both sides each unit keeps
        its own name, and so its VLAN id, and the plan says it followed
        a port that stayed where it was."""
        junos = get_codec("juniper_junos")
        device = _profile("juniper_junos/EX4300-48T")
        job = run_plan_with_models(junos, junos, _JUNOS_UNITS, device, device)
        plan = job.port_mapping_plan
        assert plan.sub_interfaces == {
            name: name for name in
            ("ge-0/0/0.54", "ge-0/0/0.55", "ge-0/0/1.54", "ge-0/0/1.55")
        }
        assert plan.displaced == [] and job.port_drops == []
        assert not [n for n in plan.off_inventory if "." in n]
        assert "set interfaces ge-0/0/0 unit 54 vlan-id 54" in job.rendered
        assert "set interfaces ge-0/0/1 unit 55 vlan-id 55" in job.rendered

    def test_it_follows_where_the_operator_sends_the_port(self) -> None:
        junos = get_codec("juniper_junos")
        device = _profile("juniper_junos/EX4300-48T")
        job = run_plan_with_models(
            junos, junos, _JUNOS_UNITS, device, device,
            port_rename_map={"ge-0/0/0": "ge-0/0/7"},
        )
        assert job.port_mapping_plan.sub_interfaces["ge-0/0/0.54"] == "ge-0/0/7.54"
        assert "set interfaces ge-0/0/7 unit 54 vlan-id 54" in job.rendered
        assert "ge-0/0/0" not in job.rendered

    def test_it_is_dropped_with_a_port_that_is_dropped(self) -> None:
        junos = get_codec("juniper_junos")
        device = _profile("juniper_junos/EX4300-48T")
        job = run_plan_with_models(
            junos, junos, _JUNOS_UNITS, device, device,
            port_rename_map={"ge-0/0/1": None},
        )
        plan = job.port_mapping_plan
        assert plan.sub_interfaces["ge-0/0/1.54"] is None
        assert {"ge-0/0/1", "ge-0/0/1.54", "ge-0/0/1.55"} <= set(job.port_drops)
        assert any("DROPPED with the port they belong to" in w for w in job.warnings)

    def test_the_operators_own_entry_for_a_unit_wins(self) -> None:
        """Following its port is what a unit does when nobody says
        otherwise.  One the operator named goes where they said, and
        is not reported as having followed."""
        junos = get_codec("juniper_junos")
        device = _profile("juniper_junos/EX4300-48T")
        job = run_plan_with_models(
            junos, junos, _JUNOS_UNITS, device, device,
            port_rename_map={"ge-0/0/0.54": None},
        )
        plan = job.port_mapping_plan
        assert job.port_drops == ["ge-0/0/0.54"]
        assert "set interfaces ge-0/0/0 unit 54 vlan-id 54" not in job.rendered
        assert "set interfaces ge-0/0/0 unit 55 vlan-id 55" in job.rendered
        assert sorted(plan.sub_interfaces) == ["ge-0/0/0.55", "ge-0/0/1.54", "ge-0/0/1.55"]
        assert "ge-0/0/0.54" not in plan.unresolved_ports

    def test_across_codecs_a_unit_follows_too(self) -> None:
        """Junos to EOS.  Each unit is a sub-interface of the port
        its own port was PAIRED with, tagged as it was -- not of the
        port the shape of its parent's name gives (``Ethernet0``), and
        not on the parent itself, where the Junos classifier puts a
        unit.  The plan says where each went; none needs a decision."""
        junos, eos = get_codec("juniper_junos"), get_codec("arista_eos")
        job = run_plan_with_models(
            junos, eos, _JUNOS_UNITS,
            _profile("juniper_junos/EX4300-48T"), _profile("arista_eos/DCS-7050SX-64"),
        )
        plan = job.port_mapping_plan
        paired = {pairing.source: pairing.target for pairing in plan.used_pairings}
        assert (paired["ge-0/0/0"], paired["ge-0/0/1"]) == ("Ethernet1", "Ethernet2")
        assert plan.sub_interfaces == {
            "ge-0/0/0.54": "Ethernet1.54", "ge-0/0/0.55": "Ethernet1.55",
            "ge-0/0/1.54": "Ethernet2.54", "ge-0/0/1.55": "Ethernet2.55",
        }
        assert plan.displaced == [] and job.port_drops == []
        assert not [name for name in plan.off_inventory if "." in name]
        assert not [name for name in plan.unresolved_ports if "." in name]
        tags = {iface.name: iface.dot1q_vlan for iface in eos.parse(job.rendered).interfaces}
        for where in plan.sub_interfaces.values():
            assert job.port_renames[_JUNOS_UNIT_OF[where]] == where
            assert tags[where] == int(where.rpartition(".")[2])

    def test_across_codecs_it_goes_with_its_port(self) -> None:
        junos, eos = get_codec("juniper_junos"), get_codec("arista_eos")
        job = run_plan_with_models(
            junos, eos, _JUNOS_UNITS,
            _profile("juniper_junos/EX4300-48T"), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"ge-0/0/1": None},
        )
        plan = job.port_mapping_plan
        assert plan.sub_interfaces == {
            "ge-0/0/0.54": "Ethernet1.54", "ge-0/0/0.55": "Ethernet1.55",
            "ge-0/0/1.54": None, "ge-0/0/1.55": None,
        }
        assert {"ge-0/0/1", "ge-0/0/1.54", "ge-0/0/1.55"} <= set(job.port_drops)
        assert any(
            "2 sub-interface name(s) were DROPPED with the port they belong to" in w
            for w in job.warnings
        )

    def test_across_codecs_its_own_entry_wins(self) -> None:
        """As between two configs of one codec: a unit the operator
        named is theirs, and is not reported as having followed."""
        junos, eos = get_codec("juniper_junos"), get_codec("arista_eos")
        job = run_plan_with_models(
            junos, eos, _JUNOS_UNITS,
            _profile("juniper_junos/EX4300-48T"), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"ge-0/0/0.54": "Ethernet9.54", "ge-0/0/1": "Ethernet7"},
        )
        plan = job.port_mapping_plan
        assert job.port_renames["ge-0/0/0.54"] == "Ethernet9.54"
        assert plan.sub_interfaces == {
            "ge-0/0/0.55": "Ethernet1.55",
            "ge-0/0/1.54": "Ethernet7.54", "ge-0/0/1.55": "Ethernet7.55",
        }
        assert "ge-0/0/0.54" not in plan.unresolved_ports

    def test_onto_a_target_with_no_units(self) -> None:
        """Junos to AOS-S.  The units follow all the same, to
        ``1.54`` -- which is no name of an AOS-S port: the platform
        writes a tagged routed interface as a VLAN.  The plan says
        where each went, and the job is not complete: the validation
        report lists the tag as lossy at error level, since AOS-S
        writes a routed sub-interface as the VLAN of its tag.  (The
        units used to be given one and the same name, and three of
        them dropped.)"""
        job = run_plan_with_models(
            get_codec("juniper_junos"), AOSS, _JUNOS_UNITS,
            _profile("juniper_junos/EX4300-48T"),
            _device("standalone", {"model": "JL260A"}),
        )
        plan = job.port_mapping_plan
        assert plan.sub_interfaces == {
            "ge-0/0/0.54": "1.54", "ge-0/0/0.55": "1.55",
            "ge-0/0/1.54": "2.54", "ge-0/0/1.55": "2.55",
        }
        assert plan.displaced == [] and job.port_drops == []
        assert "/interfaces/interface/dot1q-vlan" in {
            entry.path for entry in job.validation.lossy_paths
        }
        assert job.status == MigrationJobStatus.partial

    def test_a_unit_with_no_tag_needs_a_decision(self) -> None:
        """An IOS-XE unit whose stanza states no ``encapsulation``,
        onto AOS-S.  It goes where its port goes like any unit, and
        the tree holds no tag to go with it: AOS-S, which writes a unit
        of a port only as the VLAN of its tag, leaves ``1.54`` out
        under a review line (before, the output had ``interface 1.54``
        and nothing that said which VLAN it is).
        There is no tag for the validation report to list either,
        so counted as having followed it left the job ``completed``
        with nothing said.  It is recorded apart, stays among the
        names that need a decision, and has a line of its own --
        not the line for a unit that did NOT move, which it did."""
        ios = get_codec("cisco_iosxe_cli")
        unit = "GigabitEthernet1/0/1.54"
        tags = [i.dot1q_vlan for i in ios.parse(_IOS_UNIT_WITH_NO_TAG).interfaces]
        assert tags == [None, None, None]
        job = run_plan_with_models(
            ios, AOSS, _IOS_UNIT_WITH_NO_TAG, _profile("cisco_iosxe/C9300-24P"),
            _device("standalone", {"model": "JL260A"}),
        )
        plan = job.port_mapping_plan
        assert job.port_renames[unit] == "1.54"
        assert "interface 1.54" not in job.rendered.splitlines()
        assert _AOSS_NO_UNIT_OF_A_PORT in job.rendered.splitlines()
        assert plan.untagged_units == {unit: "1.54"} and plan.sub_interfaces == {}
        assert plan.off_inventory == [unit] and plan.unresolved_ports == [unit]
        assert job.status == MigrationJobStatus.partial
        (line,) = [w for w in plan.warnings if "sub-interface" in w]
        assert "1 sub-interface name(s) moved with their port" in line
        assert f"({unit} -> 1.54)" in line and "no 802.1Q tag was read" in line
        assert "did NOT move" not in line and "'" not in line
        assert line in job.warnings

    @pytest.mark.parametrize("answer", ["1.54", None])
    def test_naming_such_a_unit_is_the_decision(self, answer) -> None:
        ios = get_codec("cisco_iosxe_cli")
        job = run_plan_with_models(
            ios, AOSS, _IOS_UNIT_WITH_NO_TAG, _profile("cisco_iosxe/C9300-24P"),
            _device("standalone", {"model": "JL260A"}),
            port_rename_map={"GigabitEthernet1/0/1.54": answer},
        )
        plan = job.port_mapping_plan
        assert plan.untagged_units == {} and plan.unresolved_ports == []
        # Nothing more is said of its tag; but an entry that names the
        # unit does not give AOS-S a form for it, and the renderer says
        # it is not written -- which holds the job, as every record a
        # target leaves out does.
        said = [w for w in job.warnings if "802.1Q" in w]
        assert said == ([] if answer is None else [_AOSS_NO_UNIT_OF_A_PORT[len("; review: "):]])
        assert "interface 1.54" not in job.rendered.splitlines()
        assert job.status == (
            MigrationJobStatus.completed if answer is None else MigrationJobStatus.partial
        )
        # And that is the end of it.  The plan's line says to name
        # the unit; a unit of a port the target lists is where the
        # plan itself puts one, so the entry is not then reported
        # as a name the target device does not list.
        assert plan.off_target == []
        assert not [w for w in plan.warnings if "override target(s)" in w]

    def test_a_unit_named_off_the_target_is_said(self) -> None:
        """The entry is still read: a unit of a port the target does
        NOT list is off-target, and so is a PORT put on a unit of
        one across vendors, where a unit means another thing."""
        ios, eos = get_codec("cisco_iosxe_cli"), get_codec("arista_eos")
        devices = (_profile("cisco_iosxe/C9300-24P"), _profile("arista_eos/DCS-7050SX-64"))
        job = run_plan_with_models(
            ios, eos, _IOS_UNIT_WITH_NO_TAG, *devices,
            port_rename_map={"GigabitEthernet1/0/1.54": "Ethernet999.54"},
        )
        assert job.port_mapping_plan.off_target == ["Ethernet999.54"]
        job = run_plan_with_models(
            ios, eos, _IOS_UNIT_WITH_NO_TAG, *devices,
            port_rename_map={"GigabitEthernet1/0/2": "Ethernet7.54"},
        )
        assert job.port_mapping_plan.off_target == ["Ethernet7.54"]
        job = run_plan_with_models(
            ios, eos, _IOS_UNIT_WITH_NO_TAG, *devices,
            port_rename_map={"GigabitEthernet1/0/1.54": "Ethernet7.300"},
        )
        assert job.port_mapping_plan.off_target == []

    def test_moving_its_port_is_not_the_decision(self) -> None:
        """The operator moves the PORT of a unit that has no tag.
        The unit goes there with it, still with none: an entry for
        the port says nothing of the unit's VLAN.  So the unit asks
        for a decision as before, under the name it has now."""
        ios, eos = get_codec("cisco_iosxe_cli"), get_codec("arista_eos")
        unit = "GigabitEthernet1/0/1.54"
        job = run_plan_with_models(
            ios, eos, _IOS_UNIT_WITH_NO_TAG, _profile("cisco_iosxe/C9300-24P"),
            _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"GigabitEthernet1/0/1": "Ethernet9"},
        )
        plan = job.port_mapping_plan
        assert job.port_renames[unit] == "Ethernet9.54"
        assert plan.untagged_units == {unit: "Ethernet9.54"} and plan.sub_interfaces == {}
        assert plan.unresolved_ports == [unit]
        assert job.status == MigrationJobStatus.partial
        (line,) = [w for w in plan.warnings if "sub-interface" in w]
        assert f"({unit} -> Ethernet9.54)" in line

    @pytest.mark.parametrize(
        ("target", "profile", "where"),
        [
            ("arista_eos", "arista_eos/DCS-7050SX-64", "Ethernet1.54"),
            ("cisco_iosxe_cli", "cisco_iosxe/C9300-48P", "GigabitEthernet1/0/1.54"),
        ],
    )
    def test_one_in_another_case_is_said_to_move(
        self, target: str, profile: str, where: str,
    ) -> None:
        """IOS names have no letter case, so
        ``gigabitethernet1/0/1.54`` is a unit of
        ``GigabitEthernet1/0/1`` and goes where that port goes,
        with its tag.  The plan reads a unit's port by the name the
        config gives the port and does not count this one as
        having followed; it asks for a decision.  Listed among the
        names "left to name-shape translation -- check the source
        model" it would be told neither what happened to it nor
        what is wrong with it.  The plan says what happened, and
        why it does not vouch for it."""
        ios = get_codec("cisco_iosxe_cli")
        unit = "gigabitethernet1/0/1.54"
        job = run_plan_with_models(
            ios, get_codec(target), _IOS_UNIT_IN_ANOTHER_CASE,
            _profile("cisco_iosxe/C9300-24P"), _profile(profile),
        )
        plan = job.port_mapping_plan
        assert job.port_renames[unit] == where
        assert plan.unvouched_units == {unit: where}
        assert plan.sub_interfaces == {} and plan.untagged_units == {}
        assert plan.off_inventory == [unit] and plan.unresolved_ports == [unit]
        assert job.status == MigrationJobStatus.partial
        (line,) = [w for w in plan.warnings if "sub-interface" in w]
        assert line.startswith(
            f"port mapping: 1 sub-interface name(s) moved with their port "
            f"({unit} -> {where}), but the plan does not vouch for where they went: "
        )
        assert "another letter case than their port" in line
        assert line.endswith("check each, then name it in the port map, or drop it")
        assert "'" not in line and line in job.warnings
        assert not [w for w in plan.warnings if "name-shape translation" in w]

    def test_naming_that_one_ends_it_too(self) -> None:
        ios, eos = get_codec("cisco_iosxe_cli"), get_codec("arista_eos")
        job = run_plan_with_models(
            ios, eos, _IOS_UNIT_IN_ANOTHER_CASE,
            _profile("cisco_iosxe/C9300-24P"), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"gigabitethernet1/0/1.54": "Ethernet1.54"},
        )
        plan = job.port_mapping_plan
        assert plan.unvouched_units == {} and plan.unresolved_ports == []
        assert plan.off_target == []
        assert not [w for w in plan.warnings if "sub-interface" in w or "override" in w]
        assert job.status == MigrationJobStatus.completed

    def test_a_unit_whose_tag_is_read_follows_with_it(self) -> None:
        """The AOS-CX parser reads a sub-interface's tag (it read none,
        and every AOS-CX unit was one that moved with no tag): the unit
        follows its port with tag 300, which is not its number, and
        nothing is asked."""
        aoscx, eos = get_codec("aruba_aoscx"), get_codec("arista_eos")
        job = run_plan_with_models(
            aoscx, eos, _AOSCX_UNIT, _profile("aruba_aoscx/6300M-48G-PoE4-SFP56"),
            _profile("arista_eos/DCS-7050SX-64"),
        )
        plan = job.port_mapping_plan
        assert plan.sub_interfaces == {"1/1/1.54": "Ethernet1.54"} and plan.untagged_units == {}
        assert plan.unresolved_ports == []
        assert job.status == MigrationJobStatus.completed
        stanza = job.rendered.split("interface Ethernet1.54\n", 1)[1].split("!\n", 1)[0]
        assert "   encapsulation dot1q vlan 300\n" in stanza
        assert "   ip address 10.54.0.1/24\n" in stanza

    def test_a_unit_that_states_no_tag(self) -> None:
        """An AOS-CX unit whose stanza states no tag is such a unit --
        onto a target that has tagged sub-interfaces as much as onto one
        that has not."""
        aoscx, eos = get_codec("aruba_aoscx"), get_codec("arista_eos")
        job = run_plan_with_models(
            aoscx, eos, _AOSCX_UNIT_WITH_NO_TAG, _profile("aruba_aoscx/6300M-48G-PoE4-SFP56"),
            _profile("arista_eos/DCS-7050SX-64"),
        )
        plan = job.port_mapping_plan
        assert plan.untagged_units == {"1/1/1.54": "Ethernet1.54"}
        assert plan.sub_interfaces == {} and plan.unresolved_ports == ["1/1/1.54"]
        assert job.status == MigrationJobStatus.partial
        # Written with its address and no tag: a sub-interface EOS does
        # not bring up, which is why the job asks.  Read as text, since
        # the EOS parser reads it back as a stanza held and not run.
        assert "interface Ethernet1.54\n   ip address 10.54.0.1/24\n!\n" in job.rendered
        assert eos.parse(job.rendered).dropped_tier3_sections == [
            "untagged: interface Ethernet1.54 "
            "(states no 802.1Q tag, so the source passes no traffic on it; not translated)"
        ]

    def test_one_codec_both_sides_asks_nothing(self) -> None:
        """One grammar on both sides: a unit is written as the tree
        holds it.  The same two units have followed, and nothing is
        asked.  (The AOS-CX one states no tag here.  One that does is
        written with it: ``test_an_aoscx_sub_interface_states_its_tag.py``.)"""
        ios, aoscx = get_codec("cisco_iosxe_cli"), get_codec("aruba_aoscx")
        for codec, text, source, target, unit in (
            (ios, _IOS_UNIT_WITH_NO_TAG, "cisco_iosxe/C9300-24P", "cisco_iosxe/C9300-48P",
             "GigabitEthernet1/0/1.54"),
            (aoscx, _AOSCX_UNIT_WITH_NO_TAG, "aruba_aoscx/6300M-48G-PoE4-SFP56",
             "aruba_aoscx/6300M-48G-PoE4-SFP56", "1/1/1.54"),
        ):
            job = run_plan_with_models(codec, codec, text, _profile(source), _profile(target))
            plan = job.port_mapping_plan
            assert plan.sub_interfaces == {unit: unit} and plan.untagged_units == {}
            assert plan.unresolved_ports == []
            assert job.status == MigrationJobStatus.completed

    def test_dropped_with_its_port_is_only_that(self) -> None:
        aoscx, eos = get_codec("aruba_aoscx"), get_codec("arista_eos")
        job = run_plan_with_models(
            aoscx, eos, _AOSCX_UNIT, _profile("aruba_aoscx/6300M-48G-PoE4-SFP56"),
            _profile("arista_eos/DCS-7050SX-64"), port_rename_map={"1/1/1": None},
        )
        plan = job.port_mapping_plan
        assert plan.sub_interfaces == {"1/1/1.54": None} and plan.untagged_units == {}
        assert job.port_drops == ["1/1/1", "1/1/1.54"]
        assert job.status == MigrationJobStatus.completed

    @pytest.mark.parametrize(
        ("target", "profile"),
        [("juniper_junos", "juniper_junos/EX4300-48T"), ("arista_eos", "arista_eos/DCS-7050SX-64")],
    )
    def test_a_unit_of_a_unit_is_not_vouched_for(self, target: str, profile: str) -> None:
        """``ge-0/0/1.54 unit 2`` is a name no running-config prints,
        and the rule for a unit is for one level.  Whatever becomes
        of it, the plan does not vouch for it: it stays a name the
        declared device does not have and asks for a decision,
        between two configs of one codec and across vendors alike.
        It is in neither list of units -- it has no tag, and is not
        said to have moved without one.  The unit it is written
        under has followed."""
        junos = get_codec("juniper_junos")
        job = run_plan_with_models(
            junos, get_codec(target), _JUNOS_UNIT_OF_A_UNIT,
            _profile("juniper_junos/EX4300-48T"), _profile(profile),
        )
        plan = job.port_mapping_plan
        assert list(plan.sub_interfaces) == ["ge-0/0/1.54"] and plan.untagged_units == {}
        assert plan.off_inventory == ["ge-0/0/1.54.2"]
        assert plan.unresolved_ports == ["ge-0/0/1.54.2"]
        assert job.status == MigrationJobStatus.partial
        # It went where the unit it is written under went, and the
        # plan says that of it -- not that it was left to the shape
        # of its name.
        where = plan.sub_interfaces["ge-0/0/1.54"] + ".2"
        assert job.port_renames.get("ge-0/0/1.54.2", "ge-0/0/1.54.2") == where
        assert plan.unvouched_units == {"ge-0/0/1.54.2": where}
        (line,) = [w for w in plan.warnings if "moved with their port" in w]
        assert f"(ge-0/0/1.54.2 -> {where})" in line and "units of a unit" in line
        assert not [w for w in plan.warnings if "name-shape translation" in w]

    def test_no_pairing_says_nothing_of_units(self) -> None:
        """With no pairing every name went by its shape, units among
        them.  Such a plan lists no name as off-inventory, so it has
        no unit to call followed or untagged -- which is also why
        reading the run for them is asked only of a plan that was
        applied: there is nothing to read it for."""
        junos, eos = get_codec("juniper_junos"), get_codec("arista_eos")
        empty = inventory_from_profile(TargetProfile(vendor="juniper_junos", model="Generic"))
        # Not through the wrapper: no pairing is made, so it has
        # nothing to check.
        job = migration_pipeline.run_plan_with_models(
            junos, eos, _JUNOS_UNITS, empty, _profile("arista_eos/DCS-7050SX-64"),
        )
        plan = job.port_mapping_plan
        assert not plan.applied and plan.off_inventory == []
        assert plan.sub_interfaces == {} and plan.untagged_units == {}
        assert plan.unvouched_units == {}
        assert job.port_renames["ge-0/0/0.54"] == job.port_renames["ge-0/0/0"] + ".54"

    @pytest.mark.parametrize(
        ("off_inventory", "operator", "names", "renames", "drops", "expected"),
        [
            # Where its port went, with its unit.
            (["p1.5"], {}, {"p1": "q7"}, {"p1": "q7", "p1.5": "q7.5"}, [], {"p1.5": "q7.5"}),
            # A port that kept its name: its unit is still where it is.
            (["p1.5"], {}, {"p1": "p1"}, {}, [], {"p1.5": "p1.5"}),
            # Gone with a port that is gone.
            (["p1.5"], {}, {"p1": None}, {}, ["p1", "p1.5"], {"p1.5": None}),
            # Gone while its port is not: it did not follow anything.
            (["p1.5"], {}, {"p1": "q7"}, {"p1": "q7"}, ["p1.5"], {}),
            # A unit the operator named is theirs, wherever they sent
            # it -- to where its port went, too.
            (["p1.5"], {"p1.5": "q7.5"}, {"p1": "q7", "p1.5": "q7.5"}, {"p1": "q7", "p1.5": "q7.5"}, [], {}),
            # Read as something else and sent elsewhere (a VLAN
            # interface a codec names after its port).
            (["p1.5"], {}, {"p1": "q7"}, {"p1": "q7", "p1.5": "Vlan5"}, [], {}),
            # A unit of a name nobody decided.
            (["p9.5"], {}, {"p1": "q7"}, {"p9": "q9", "p9.5": "q9.5"}, [], {}),
            # A name with a dot in it is not a unit.
            (["p1.backup"], {}, {"p1": "q7"}, {"p1": "q7"}, [], {}),
        ],
    )
    def test_what_followed_is_read_from_the_run(
        self, off_inventory, operator, names, renames, drops, expected,
    ) -> None:
        plan = SimpleNamespace(off_inventory=off_inventory)
        job = SimpleNamespace(port_renames=renames, port_drops=drops)
        assert migration_pipeline._units_that_followed(plan, operator, names, job) == expected

    @pytest.mark.parametrize(
        ("names", "renames", "drops", "expected"),
        [
            # Where its port went, named by its tag.
            ({"p1": "q7"}, {"p1": "q7", "gn": "q7.84"}, [], {"gn": "q7.84"}),
            # Gone with a port that is gone.
            ({"p1": None}, {}, ["p1", "gn"], {"gn": None}),
            # Left where it was: it did not follow anything.
            ({"p1": "q7"}, {"p1": "q7"}, [], {}),
            # On a port nobody decided.
            ({"p2": "q2"}, {"p1": "q7", "gn": "q7.84"}, [], {}),
        ],
    )
    def test_a_sub_interface_whose_config_states_its_port(
        self, names, renames, drops, expected,
    ) -> None:
        """RouterOS ``gn`` on ``p1``, tag 84: its name has no unit in
        it, and what followed is read by its tag."""
        plan = SimpleNamespace(off_inventory=["gn"])
        job = SimpleNamespace(port_renames=renames, port_drops=drops)
        assert migration_pipeline._units_that_followed(
            plan, {}, names, job, {"gn": ("p1", 84)},
        ) == expected

    @pytest.mark.parametrize(
        ("off_inventory", "renames", "tags", "named_by_tag", "expected"),
        [
            # A unit 0 with a tag went named by it.
            (["p1.0"], {"p1": "q7", "p1.0": "q7.54"}, {"p1.0": 54}, False, {"p1.0": "q7.54"}),
            # ... and not as ``.0``, which is the port itself there.
            (["p1.0"], {"p1": "q7", "p1.0": "q7.0"}, {"p1.0": 54}, False, {}),
            # A unit above 0 goes with its unit number ...
            (["p1.5"], {"p1": "q7", "p1.5": "q7.5"}, {"p1.5": 300}, False, {"p1.5": "q7.5"}),
            # ... and by its tag onto a target that names a unit so.
            (["p1.5"], {"p1": "q7", "p1.5": "q7.300"}, {"p1.5": 300}, True, {"p1.5": "q7.300"}),
            (["p1.5"], {"p1": "q7", "p1.5": "q7.5"}, {"p1.5": 300}, True, {}),
        ],
    )
    def test_a_unit_named_by_its_tag(
        self, off_inventory, renames, tags, named_by_tag, expected,
    ) -> None:
        """Where the translator names a unit by its tag, what
        followed is read by its tag.  Read by its number, a Junos
        ``unit 0 vlan-id 54`` that went to ``Ethernet2.54`` was a
        name nobody decided."""
        plan = SimpleNamespace(off_inventory=off_inventory)
        job = SimpleNamespace(port_renames=renames, port_drops=[])
        assert migration_pipeline._units_that_followed(
            plan, {}, {"p1": "q7"}, job, {}, tags=tags, named_by_tag=named_by_tag,
        ) == expected

    @pytest.mark.parametrize(
        ("target", "profile"),
        [("arista_eos", "arista_eos/DCS-7050SX-64"), ("juniper_junos", "juniper_junos/EX4300-48T")],
    )
    def test_a_junos_unit_0_with_a_tag_goes_with_its_port(self, target: str, profile: str) -> None:
        """A Junos unit 0 that carries a tag is a sub-interface of
        its port: across vendors it goes named by its tag, between
        two Junos configs as unit 0, and holds no job either way."""
        junos = get_codec("juniper_junos")
        job = run_plan_with_models(
            junos, get_codec(target), _JUNOS_TAGGED_UNIT_0,
            _profile("juniper_junos/EX4300-48T"), _profile(profile),
        )
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.completed, job.error
        assert plan.off_inventory == [] and plan.unresolved_ports == []
        where = job.port_renames.get("ge-0/0/1", "ge-0/0/1")
        unit_0 = "ge-0/0/1.0" if target == "juniper_junos" else f"{where}.54"
        assert plan.sub_interfaces == {"ge-0/0/1.0": unit_0, "ge-0/0/1.10": f"{where}.10"}
        assert plan.untagged_units == {}

    @pytest.mark.parametrize(
        ("target", "profile", "where"),
        [
            ("arista_eos", "arista_eos/DCS-7050SX-64", "Ethernet3.84"),
            ("mikrotik_routeros", "mikrotik_routeros/CCR2004-1G-12S+2XS", "gn-mgmt"),
        ],
    )
    def test_a_routeros_vlan_interface_on_a_port_goes_with_it(
        self, target: str, profile: str, where: str,
    ) -> None:
        """``gn-mgmt`` rides on ``ether3``: a sub-interface of it,
        whose name says nothing of a unit.  It went with its port --
        named by its tag across vendors, under its own name between
        two RouterOS configs -- and holds no job.  It was listed as a
        name nobody decided, in a job that was ``partial`` for it."""
        job = run_plan_with_models(
            get_codec("mikrotik_routeros"), get_codec(target), _ROUTEROS_SUB_INTERFACES,
            _profile("mikrotik_routeros/CRS310-8G+2S+"), _profile(profile),
        )
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.completed, job.error
        assert plan.off_inventory == [] and plan.unresolved_ports == []
        assert plan.sub_interfaces == {"gn-mgmt": where}
        assert job.port_renames.get("gn-mgmt", "gn-mgmt") == where

    @pytest.mark.parametrize(
        ("target", "profile"),
        [
            ("arista_eos", "arista_eos/DCS-7050SX-64"),
            ("mikrotik_routeros", "mikrotik_routeros/CCR2004-1G-12S+2XS"),
        ],
    )
    def test_a_routeros_vlan_interface_on_a_dropped_port_goes(
        self, target: str, profile: str,
    ) -> None:
        job = run_plan_with_models(
            get_codec("mikrotik_routeros"), get_codec(target), _ROUTEROS_SUB_INTERFACES,
            _profile("mikrotik_routeros/CRS310-8G+2S+"), _profile(profile),
            port_rename_map={"ether3": None},
        )
        plan = job.port_mapping_plan
        assert plan.off_inventory == [] and plan.unresolved_ports == []
        assert plan.sub_interfaces == {"gn-mgmt": None}
        assert "gn-mgmt" in job.port_drops
        assert "10.99.99.1" not in job.rendered


# ---------------------------------------------------------------------------
# An override as it is typed
# ---------------------------------------------------------------------------


class TestAnOverrideAsItIsTyped:
    """An override target is typed by a person or built by a client.  It
    is read as the declared target device spells it."""

    @pytest.mark.parametrize("typed", ["1/a1", " 1/A1", "1/A1 ", "1/A1"])
    def test_another_case_or_a_space_is_still_that_port(self, typed: str) -> None:
        """``49`` is paired onto ``1/A1``.  Sending ``50`` to ``1/a1``
        puts two source ports on one physical port, however it is
        spelt."""
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
            port_rename_map={"50": typed}, expect_fused=True,
        )
        plan = job.port_mapping_plan
        assert plan.fused == {"1/A1": ["49", "50"]}
        assert plan.off_target == []
        assert job.port_renames["50"] == "1/A1"
        assert job.status == MigrationJobStatus.partial

    @pytest.mark.parametrize("blank", ["", "   ", "\u200b", "\x00", " \ufeff"])
    def test_a_blank_target_decides_nothing(self, blank: str) -> None:
        """An HTML form posts ``""`` for a field nobody touched.  That
        must not clear a drop, and must not render a port with no name
        -- nor may a target that draws nothing, a zero-width space."""
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_24G,
            port_rename_map={"25": blank, **dict.fromkeys(_bare(26, 23))},
        )
        plan = job.port_mapping_plan
        assert plan.ignored_overrides == ["25"]
        assert plan.unresolved_ports == ["25"]
        assert "25" in job.port_drops and "25" not in plan.overridden
        assert job.status == MigrationJobStatus.partial
        assert "untagged ," not in job.rendered and ",," not in job.rendered
        assert not set("\u200b\x00\ufeff").intersection(job.rendered)

    def test_an_entry_for_a_port_the_config_does_not_have(self) -> None:
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
            port_rename_map={"999": "77"},
        )
        assert job.port_mapping_plan.off_target == []
        assert _held_for_the_account_alone(job)


class TestTheRunIsRepeatedOnlyWhenItMustBe:
    def test_a_plan_that_could_not_be_made_displaces_nothing(self, monkeypatch) -> None:
        calls: list[dict] = []
        real = migration_pipeline.run_plan_with_overrides

        def spy(**kwargs):
            calls.append(kwargs["port_rename_map"])
            return real(**kwargs)

        monkeypatch.setattr(migration_pipeline, "run_plan_with_overrides", spy)
        empty = inventory_from_profile(TargetProfile(vendor="aruba_aoss", model="Generic"))
        # Not through the wrapper: no pairing is made, so it has
        # nothing to check.
        job = migration_pipeline.run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, empty,
        )
        assert calls == [{}]
        assert job.port_drops == [] and job.port_mapping_plan.displaced == []

    def test_a_second_run_that_fails_is_the_job(self, monkeypatch) -> None:
        """Displacement repeats the translation.  If that run does not
        render, its failure is what the caller gets -- not a plan
        attached to a job with no output."""
        real = migration_pipeline.run_plan_with_overrides
        runs: list[int] = []

        def flaky(**kwargs):
            runs.append(1)
            job = real(**kwargs)
            if len(runs) == 2:
                job.rendered = None
                job.status = MigrationJobStatus.failed
                job.error = "render failed"
            return job

        monkeypatch.setattr(migration_pipeline, "run_plan_with_overrides", flaky)
        mikrotik = get_codec("mikrotik_routeros")
        # Not through the wrapper: the second run is made to fail, and
        # there is no output to read.
        job = migration_pipeline.run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS,
            _profile("mikrotik_routeros/CCR2004-1G-12S+2XS"),
            _profile("mikrotik_routeros/CRS310-8G+2S+"),
        )
        assert len(runs) == 2
        assert job.status == MigrationJobStatus.failed
        assert job.port_mapping_plan is None


# ---------------------------------------------------------------------------
# A port with two names (RouterOS)
# ---------------------------------------------------------------------------

_CRS310_CAPTURE = (
    REPO_ROOT / "tests/fixtures/real/mikrotik/user_contrib_crs310_ros7.rsc"
).read_text(encoding="utf-8")

_ROUTEROS_NAMED = """/interface ethernet
set [ find default-name=sfp-sfpplus1 ] name=core-a comment="core A"
set [ find default-name=ether1 ] comment="oob"
/ip address
add address=10.0.0.1/30 interface=core-a
add address=192.0.2.10/24 interface=ether1
"""

_ROUTEROS_PLAIN = """/interface ethernet
set [ find default-name=ether1 ] comment="wan"
set [ find default-name=ether2 ] comment="lan"
/ip address
add address=192.0.2.2/30 interface=ether1
add address=10.0.0.1/24 interface=ether2
"""

_ROUTEROS_NAMED_ROUTE = """/interface ethernet
set [ find default-name=ether1 ] comment="wan"
set [ find default-name=ether2 ] name=core-a comment="core A"
set [ find default-name=sfp-sfpplus1 ] name=uplink
/ip address
add address=192.0.2.2/30 interface=ether1
add address=10.0.0.1/24 interface=core-a
add address=10.1.0.1/24 interface=uplink
/ip route
add dst-address=10.9.0.0/16 gateway=core-a
"""

_ROUTEROS_SWAPPED_NAMES = """/interface ethernet
set [ find default-name=ether1 ] name=ether2 comment="first"
set [ find default-name=ether2 ] name=ether1 comment="second"
/ip address
add address=10.0.1.1/24 interface=ether2
add address=10.0.2.1/24 interface=ether1
"""

_CCR2004 = "mikrotik_routeros/CCR2004-1G-12S+2XS"
_CRS310 = "mikrotik_routeros/CRS310-8G+2S+"


class TestAPortsFactoryName:
    """RouterOS keeps a port's factory name (``ether1``) beside the
    name an operator may have given it, and its renderer finds the
    port on the device by the factory name:
    ``set [ find default-name=ether1 ] ...``.  The factory name is the
    hardware.

    Whether an entry MOVES a port onto other hardware or NAMES it can
    only be told from the declared target, so it is decided here and
    never by the translator: a request that declares no devices
    renders a rename as it always did (``find default-name=ether1 ]
    name=WAN``; pinned in ``test_port_name_universe.py``)."""

    def test_a_real_capture_between_the_two_shipped_models(self) -> None:
        """A committed CRS310 capture, declared as a CRS310, onto the
        CCR2004.  Ten ports move by position (``ether1``-``ether8``,
        then the two SFP+ ports); each line must look up the port the
        pairing chose and keep the name the operator gave the port.

        The capture is a verbose export, which breaks a long line
        anywhere and goes on in the next -- nine of its ``name=``
        values among them.  While the parser did not join such a line
        no name survived, and this test pinned the lookups alone."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _CRS310_CAPTURE, _profile(_CRS310), _profile(_CCR2004),
        )
        # ``partial`` for its bridge's ports alone, which no output connects.
        assert job.status == MigrationJobStatus.partial
        assert job.error.startswith("The output does not hold every interface")
        assert "1 row(s) of what was not translated" in job.error
        found = {}
        for line in _find_lines(job):
            lookup = re.search(r'find default-name=(\S+) \](?: name=("[^"]*"|\S+))?', line)
            assert lookup is not None, line
            found[lookup.group(1)] = (lookup.group(2) or "").strip('"') or None
        paired = {
            "sfp-sfpplus1": "Desktop",  # ether1
            "sfp-sfpplus2": "Access Point",  # ether2
            "sfp-sfpplus3": "CLUSTER - PVENAS",  # ether3
            "sfp-sfpplus4": "PROD - PVENAS",  # ether4
            "sfp-sfpplus5": "CLUSTER - PVE5",  # ether5
            "sfp-sfpplus6": "PROD - PVE5",  # ether6
            "sfp-sfpplus7": "CLUSTER - PVE3",  # ether7
            "sfp-sfpplus8": "PROD - PVE3",  # ether8
            "sfp28-1": "UPLINKSFP",  # sfp-sfpplus1
            "sfp28-2": None,  # sfp-sfpplus2, which has no name of its own
        }
        assert found == paired
        assert job.port_mapping_plan.target_hardware == {
            name: port for port, name in paired.items() if name is not None
        }
        assert job.port_renames == {"sfp-sfpplus2": "sfp28-2"}
        # What the config puts on a named port stays on it.
        assert 'add address=192.168.88.1/24 interface="Access Point"' in job.rendered

    def test_an_entry_that_is_not_a_port_names_the_port(self) -> None:
        """The operator gives a paired port a name.  ``LAN`` is not a
        port of the CCR2004, so it is what the port is CALLED; the
        hardware still goes where the pairing put it.  Moved with the
        name, the line read ``find default-name=LAN``: a lookup that
        matches no port, in a job that said ``completed``."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PLAIN, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether2": "LAN"},
        )
        plan = job.port_mapping_plan
        assert sorted(_find_lines(job)) == [
            'set [ find default-name=sfp-sfpplus1 ] comment="wan" disabled=no',
            'set [ find default-name=sfp-sfpplus2 ] name=LAN comment="lan" disabled=no',
        ]
        assert "add address=10.0.0.1/24 interface=LAN" in job.rendered
        assert job.port_renames == {"ether1": "sfp-sfpplus1", "ether2": "LAN"}
        assert plan.target_hardware == {"ether2": "sfp-sfpplus2"}
        # A name is not an off-target port while the hardware has a place.
        assert plan.off_target == []
        assert job.status == MigrationJobStatus.completed
        # It is a decision taken for the operator between two readings
        # of what they typed, so it is said -- for the innocent case too.
        (line,) = [w for w in job.warnings if "taken as NAMES" in w]
        assert "(ether2 is on sfp-sfpplus2)" in line

    @pytest.mark.parametrize(
        "typed", ["sfp-sfpplus13", "SFP-SFPPLUS7", "sfp-sfplus7", "ether5"],
        ids=["one-past-the-last", "another-case", "a-letter-short", "a-port-of-the-source"],
    )
    def test_a_mistyped_port_is_a_name_and_the_plan_says_so(self, typed: str) -> None:
        """None of these is a port of the CCR2004 (RouterOS names are
        kept apart by case), so each NAMES the port, which stays on its
        pairing's hardware.  The job is clean -- and a job that reads
        clean after a typo has to say what it took the typo for."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PLAIN, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether2": typed},
        )
        assert f"set [ find default-name=sfp-sfpplus2 ] name={typed} " in job.rendered
        assert job.port_mapping_plan.off_target == []
        assert job.status == MigrationJobStatus.completed
        assert [w for w in job.warnings if "taken as NAMES" in w and "ether2 is on sfp-sfpplus2" in w]

    def test_a_name_that_reads_like_a_port_of_another_model_is_still_a_name(self) -> None:
        """``sfp1`` is a port of some RouterOS models and not of this
        one.  Only the declared target can tell, which is why the
        decision is made from its port list and not from the shape of
        the name."""
        mikrotik = get_codec("mikrotik_routeros")
        assert mikrotik.classify_port_name("sfp1").kind == "physical"
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PLAIN, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether2": "sfp1"},
        )
        assert (
            'set [ find default-name=sfp-sfpplus2 ] name=sfp1 comment="lan" disabled=no'
            in job.rendered
        )

    def test_an_entry_that_is_a_port_of_the_target_moves_the_port(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PLAIN, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether2": "sfp-sfpplus7"},
        )
        assert sorted(_find_lines(job)) == [
            'set [ find default-name=sfp-sfpplus1 ] comment="wan" disabled=no',
            'set [ find default-name=sfp-sfpplus7 ] comment="lan" disabled=no',
        ]
        assert job.port_mapping_plan.target_hardware == {}

    def test_a_port_the_operator_named_is_still_a_port_of_the_model(self) -> None:
        """``core-a`` is the first SFP+ cage under another name.  With
        the same model on both sides nothing moves, nothing is "not a
        port of the declared source", and the job is complete.  The
        port goes by the config's name everywhere; the plan says which
        port of the model it is."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CCR2004),
        )
        plan = job.port_mapping_plan
        assert job.status == MigrationJobStatus.completed
        assert plan.off_inventory == [] and plan.unresolved_ports == []
        assert plan.labelled_ports == {"core-a": "sfp-sfpplus1"}
        assert sorted(job.source_ports) == ["core-a", "ether1"]
        assert ("core-a", "sfp-sfpplus1") in [(p.source, p.target) for p in plan.used_pairings]
        assert (
            'set [ find default-name=sfp-sfpplus1 ] name=core-a comment="core A" disabled=no'
            in job.rendered
        )

    def test_its_hardware_moves_and_its_name_stays(self) -> None:
        """Onto the CRS310 the cage is paired with ``ether1``.  The
        port is found there by its new factory name and keeps the name
        the operator gave it, which is what the address refers to.
        No NAME changed, so ``port_renames`` has nothing; the plan says
        where the hardware is."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CRS310),
        )
        plan = job.port_mapping_plan
        assert job.port_renames == {}
        assert plan.target_hardware == {"core-a": "ether1"}
        assert _find_lines(job) == [
            'set [ find default-name=ether1 ] name=core-a comment="core A" disabled=no',
        ]
        assert "add address=10.0.0.1/30 interface=core-a" in job.rendered
        # The CCR2004's own management ether1 has no place, and would
        # have been a second port on that hardware under another name:
        # displaced, although the two share no NAME.
        assert plan.displaced == ["ether1"]
        assert "ether1" not in plan.unused_target

    def test_a_named_port_given_another_name_keeps_its_place(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CCR2004),
            port_rename_map={"core-a": "core-b"},
        )
        assert (
            'set [ find default-name=sfp-sfpplus1 ] name=core-b comment="core A" disabled=no'
            in job.rendered
        )
        assert "add address=10.0.0.1/30 interface=core-b" in job.rendered
        assert job.port_mapping_plan.off_target == []
        assert job.status == MigrationJobStatus.completed

    def test_a_named_port_sent_to_a_port_goes_there_under_that_ports_name(self) -> None:
        """An entry whose target IS a port moves the port there, and
        the port is then called what that hardware is called.  The
        hardware must not go one way and the name another: that was a
        port found by one factory name and given another real port's
        name."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CCR2004),
            port_rename_map={"core-a": "sfp-sfpplus3"},
        )
        assert 'set [ find default-name=sfp-sfpplus3 ] comment="core A" disabled=no' in job.rendered
        assert "add address=10.0.0.1/30 interface=sfp-sfpplus3" in job.rendered
        assert "core-a" not in job.rendered

    def test_two_ports_on_one_piece_of_hardware_are_fused(self) -> None:
        """``core-a`` keeps its name and is paired onto ``ether1``; the
        operator sends the management port to ``ether1`` as well.  The
        two share no name -- and the output would look one piece of
        hardware up twice."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CRS310),
            port_rename_map={"ether1": "ether1"}, expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {"ether1": ["ether1", "core-a"]}
        assert job.status == MigrationJobStatus.partial

    def test_onto_another_vendor_a_named_port_is_the_port_it_was_paired_with(self) -> None:
        """Only RouterOS can keep an operator's name beside the
        hardware.  On any other target the name IS the port, so a port
        the operator named takes the name of the port it was paired
        with -- and so does everything that referred to it.  It used to
        be reported as moved while the output still said
        ``interface core-a``, in a job that said ``completed``."""
        mikrotik, eos = get_codec("mikrotik_routeros"), get_codec("arista_eos")
        job = run_plan_with_models(
            mikrotik, eos, _ROUTEROS_NAMED_ROUTE,
            _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"),
        )
        plan = job.port_mapping_plan
        assert plan.labelled_ports == {"core-a": "ether2", "uplink": "sfp-sfpplus1"}
        assert job.port_renames == {
            "ether1": "Ethernet1", "core-a": "Ethernet2", "uplink": "Ethernet49/1",
        }
        stanzas = [line for line in job.rendered.splitlines() if line.startswith("interface ")]
        assert stanzas == ["interface Ethernet1", "interface Ethernet2", "interface Ethernet49/1"]
        assert "ip route 10.9.0.0/16 Ethernet2" in job.rendered
        assert "core-a" not in job.rendered and "uplink" not in job.rendered
        assert plan.off_inventory == [] and job.status == MigrationJobStatus.completed

    def test_the_key_of_an_entry_is_the_name_the_config_uses(self) -> None:
        """The plan, the job's lists and an entry's key all speak the
        name the config uses."""
        mikrotik, eos = get_codec("mikrotik_routeros"), get_codec("arista_eos")
        job = run_plan_with_models(
            mikrotik, eos, _ROUTEROS_NAMED_ROUTE,
            _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"core-a": "Ethernet7"},
        )
        assert "interface Ethernet7" in job.rendered and "interface Ethernet2" not in job.rendered
        assert job.port_mapping_plan.overridden == ["core-a"]

    @pytest.mark.parametrize(
        ("entry", "stanzas", "drops"),
        [
            ({"ether2": "Ethernet7"}, ["Ethernet1", "Ethernet7", "Ethernet49/1"], []),
            ({"ether2": None}, ["Ethernet1", "Ethernet49/1"], ["core-a"]),
        ],
        ids=["a-target", "a-drop"],
    )
    def test_an_entry_keyed_by_the_factory_name_is_taken_for_the_port(
        self, entry: dict, stanzas: list[str], drops: list[str],
    ) -> None:
        """The device model lists ``ether2``; the config calls the
        port ``core-a``.  With devices declared the plan knows which
        port ``ether2`` is, so the entry is taken for it.  Ignored, a
        requested drop was not made and the job said ``completed``."""
        mikrotik, eos = get_codec("mikrotik_routeros"), get_codec("arista_eos")
        job = run_plan_with_models(
            mikrotik, eos, _ROUTEROS_NAMED_ROUTE,
            _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map=entry,
        )
        found = [
            line.removeprefix("interface ") for line in job.rendered.splitlines()
            if line.startswith("interface ")
        ]
        assert found == stanzas
        assert job.port_drops == drops
        assert job.port_mapping_plan.overridden == ["core-a"]
        assert not [w for w in job.warnings if "does not exist in the parsed config" in w]

    def test_a_factory_key_beside_the_ports_own_name_is_not_guessed_at(self) -> None:
        """Both keys for one port: the config's name decides, and the
        other entry matches nothing, which the translator says."""
        mikrotik, eos = get_codec("mikrotik_routeros"), get_codec("arista_eos")
        job = run_plan_with_models(
            mikrotik, eos, _ROUTEROS_NAMED_ROUTE,
            _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"core-a": "Ethernet7", "ether2": "Ethernet9"},
        )
        assert job.port_renames["core-a"] == "Ethernet7"
        assert "Ethernet9" not in job.rendered
        assert any(
            "source port 'ether2' does not exist in the parsed config" in w
            for w in job.warnings
        )

    def test_without_devices_a_factory_key_matches_nothing(self) -> None:
        mikrotik, eos = get_codec("mikrotik_routeros"), get_codec("arista_eos")
        job = run_plan_with_overrides(
            mikrotik, eos, _ROUTEROS_NAMED_ROUTE, port_rename_map={"ether2": None},
        )
        assert job.port_drops == []
        assert "interface core-a" in job.rendered

    def test_a_name_that_is_a_port_of_the_target_is_not_kept(self) -> None:
        """The operator had swapped the names of two ports, and both
        are paired onto SFP+ cages of a CCR2004.  That device has a
        port ``ether1``: a port that carried ``ether1`` as a mere name
        could only be THAT port there, so it takes its paired port's
        name instead, like a port with no name of its own.  It has no
        ``ether2``, so there ``ether2`` is only a name, and is kept."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_SWAPPED_NAMES, _profile(_CRS310), _profile(_CCR2004),
        )
        plan = job.port_mapping_plan
        assert plan.labelled_ports == {"ether2": "ether1", "ether1": "ether2"}
        assert sorted(_find_lines(job)) == [
            'set [ find default-name=sfp-sfpplus1 ] name=ether2 comment="first" disabled=no',
            'set [ find default-name=sfp-sfpplus2 ] comment="second" disabled=no',
        ]
        assert "add address=10.0.1.1/24 interface=ether2" in job.rendered
        assert "add address=10.0.2.1/24 interface=sfp-sfpplus2" in job.rendered
        assert job.port_renames == {"ether1": "sfp-sfpplus2"}
        assert plan.target_hardware == {"ether2": "sfp-sfpplus1"}

    def test_a_port_named_like_another_port_cannot_be_told_apart(self) -> None:
        """``ether1`` is called ``ether2`` and the config says nothing
        of the real ``ether2``.  A name then no longer says which port
        is meant, and no pairing is made rather than a wrong one.

        Not through the wrapper: with no pairing it has nothing to
        check."""
        mikrotik = get_codec("mikrotik_routeros")
        job = migration_pipeline.run_plan_with_models(
            mikrotik, mikrotik,
            "/interface ethernet\nset [ find default-name=ether1 ] name=ether2\n"
            "/ip address\nadd address=10.0.1.1/24 interface=ether2\n",
            _profile(_CRS310), _profile(_CCR2004),
        )
        plan = job.port_mapping_plan
        assert plan.applied is False
        assert job.status == MigrationJobStatus.partial
        assert "the name another port of the source device has (ether2)" in job.error

    def test_the_two_names_of_one_port_in_a_tree(self) -> None:
        tree = _tree(interfaces=[
            {"name": "core-a", "default_name": "ether2"},
            {"name": "ether1", "default_name": "ether1"},
        ])
        # The names the CONFIG uses.  The factory name of a port the
        # operator named is not one of them: nothing refers to the port
        # by it, and an entry keyed by it matches nothing.
        assert collect_port_names(tree) == ["core-a", "ether1"]
        assert collect_hardware_port_names(tree) == ["core-a", "ether1"]


# ---------------------------------------------------------------------------
# A name the translator drops on its own
# ---------------------------------------------------------------------------

_IOS_AUTODROP = """hostname sw
!
interface GigabitEthernet1/0/5
 description KEEPME
 switchport mode access
 switchport access vlan 10
!
interface TenGigabitEthernet1/0/5
 vrf forwarding Mgmt-vrf
 ip address 192.0.2.5 255.255.255.0
!
end
"""


class TestANameTheTranslatorDropsOnItsOwn:
    def test_it_does_not_take_a_paired_port_with_it(self) -> None:
        """``TenGigabitEthernet1/0/5`` is not a port of the declared
        C9300-48P and nobody decided its name, and the pairing put
        ``GigabitEthernet1/0/5`` ON that name, so it is dropped.  The
        drop used to be applied by name after the renames, and took
        both."""
        ios = get_codec("cisco_iosxe_cli")
        job = run_plan_with_models(
            ios, ios, _IOS_AUTODROP,
            _profile("cisco_iosxe/C9300-48P"), _profile("cisco_iosxe/C9300-24UX"),
        )
        assert job.port_renames == {"GigabitEthernet1/0/5": "TenGigabitEthernet1/0/5"}
        assert job.port_drops == ["TenGigabitEthernet1/0/5"]
        assert job.rendered.count("interface TenGigabitEthernet1/0/5") == 1
        assert "description KEEPME" in job.rendered
        assert "192.0.2.5" not in job.rendered
        assert job.port_mapping_plan.off_inventory == ["TenGigabitEthernet1/0/5"]
        assert job.status == MigrationJobStatus.partial
        # One port was dropped and one kept: nothing was merged, and the
        # translator must not say that something was.
        assert not [w for w in job.warnings if "multiple source ports map to" in w]


# ---------------------------------------------------------------------------
# Letter case
# ---------------------------------------------------------------------------

_FORTIGATE_CASE = """config system interface
    edit "dmz"
        set ip 10.10.10.1 255.255.255.0
        set type physical
    next
    edit "port1"
        set ip 10.1.1.1 255.255.255.0
        set type physical
    next
    edit "DMZ"
        set ip 10.20.20.1 255.255.255.0
        set interface "internal"
        set vlanid 20
    next
end
"""


def _partial_for_its_parent_alone(job, name: str) -> bool:
    """A VLAN interface of these FortiGate inputs rides on ``internal``,
    which they do not define: FortiOS writes it on a parent of its own
    choosing under a review line, and the job is ``partial`` for that
    line and nothing else (``netcanon.migration._said.review``)."""
    said = [str(text) for text in job.warnings if str(text).startswith("Review:")]
    return (
        job.status == MigrationJobStatus.partial
        and "The target left out 1 record(s)" in job.error
        and said == [
            f'Review: interface {name} -- rides on "internal" in the source, '
            f"which is not in this output; the parent below was chosen."
        ]
    )


class TestCaseIsAFactAboutThePlatform:
    """On AOS-S ``1/a1`` is the port ``1/A1``.  On FortiOS ``DMZ`` and
    ``dmz`` are two interfaces.  Each codec says which its platform is."""

    def test_the_codecs_say_which_they_are(self) -> None:
        """There is no safe default, so no codec may leave it to one:
        each states the rule in its own class body.  ``True`` only
        where an operator chooses interface names as free text and
        case keeps them apart."""
        undecided = sorted(
            name for name in list_public_codecs()
            if "port_names_case_sensitive" not in vars(type(get_codec(name)))
        )
        assert undecided == []
        sensitive = {
            name for name in list_public_codecs()
            if get_codec(name).port_names_case_sensitive
        }
        assert sensitive == {"fortigate_cli", "mikrotik_routeros"}

    def test_a_misspelt_port_is_the_port_where_the_system_names_every_interface(self) -> None:
        """Junos names are case-sensitive, and that is the wrong
        question: every interface name is the system's, in lower case,
        so ``GE-0/0/2`` is never a second interface.  Taken as typed it
        came out as one, beside ``ge-0/0/2``, in a job that said
        ``completed``."""
        junos = get_codec("juniper_junos")
        same = _profile("juniper_junos/EX4300-48T")
        job = run_plan_with_models(
            junos, junos,
            "set interfaces ge-0/0/1 unit 0 family inet address 10.0.1.1/24\n"
            "set interfaces ge-0/0/2 unit 0 family inet address 10.0.2.1/24\n",
            same, same, port_rename_map={"ge-0/0/1": "GE-0/0/2"}, expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {"ge-0/0/2": ["ge-0/0/1", "ge-0/0/2"]}
        assert "GE-0/0/2" not in job.rendered
        assert job.status == MigrationJobStatus.partial

    def test_a_target_is_stripped_where_it_is_taken_as_typed(self) -> None:
        """On a platform with case the target is not re-spelt, and
        surrounding space is still not part of a name."""
        fortigate = get_codec("fortigate_cli")
        same = _profile("fortigate/100E")
        job = run_plan_with_models(
            fortigate, fortigate, _FORTIGATE_CASE, same, same,
            port_rename_map={"port1": " dmz "}, expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {"dmz": ["dmz", "port1"]}

    def test_an_interface_kept_under_its_own_name_is_not_turned_into_a_port(self) -> None:
        """A VLAN interface ``DMZ`` beside the physical ``dmz``, and the
        operator keeps it as it is.  Read without case that entry named
        the PORT: one interface came out, and the other's address was
        gone, in a job that said ``completed``."""
        fortigate = get_codec("fortigate_cli")
        same = _profile("fortigate/100E")
        job = run_plan_with_models(
            fortigate, fortigate, _FORTIGATE_CASE, same, same,
            port_rename_map={"DMZ": "DMZ"},
        )
        assert 'edit "dmz"' in job.rendered and 'edit "DMZ"' in job.rendered
        assert "10.10.10.1" in job.rendered and "10.20.20.1" in job.rendered
        assert job.port_renames == {}
        assert job.port_mapping_plan.fused == {}
        assert _partial_for_its_parent_alone(job, "DMZ"), (job.status, job.warnings)

    def test_sending_one_onto_the_other_is_two_interfaces_on_one_name(self) -> None:
        """The same two interfaces, and this time the operator does
        point ``DMZ`` at ``dmz``.  They are two source interfaces, not
        two spellings of one, so this is a fused target and the job is
        not a clean success -- the contract for every override."""
        fortigate = get_codec("fortigate_cli")
        same = _profile("fortigate/100E")
        job = run_plan_with_models(
            fortigate, fortigate, _FORTIGATE_CASE, same, same,
            port_rename_map={"DMZ": "dmz"}, expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {"dmz": ["dmz", "DMZ"]}
        assert job.status == MigrationJobStatus.partial

    def test_where_case_is_not_part_of_a_name_two_spellings_are_still_one_port(self) -> None:
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
            port_rename_map={"52": "1/a1"}, expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {"1/A1": ["49", "52"]}
        assert job.status == MigrationJobStatus.partial

    def test_the_rule_with_and_without_case(self) -> None:
        """An aggregate that ends on ``SFP1`` beside a target port
        ``sfp1``: the same port where case does not count, another
        name where it does."""
        job = SimpleNamespace(port_renames={"agg": "SFP1"}, port_drops=[])
        arguments = (["agg", "p1"], ["p1"], {"p1": "sfp2"}, job, ["sfp1", "sfp2"])
        assert migration_pipeline._undecided_clashes(*arguments) == ["agg"]
        assert migration_pipeline._undecided_clashes(*arguments, fold_target=False) == []


# ---------------------------------------------------------------------------
# A next hop that is an interface
# ---------------------------------------------------------------------------

_JUNOS_NEXT_HOP = """set system host-name sw
set interfaces et-0/0/24 unit 0 family inet address 10.0.0.1/30
set interfaces xe-0/0/1 unit 0 family inet address 10.1.0.1/24
set routing-options static route 0.0.0.0/0 next-hop et-0/0/24.0
"""

_JUNOS_NEXT_HOP_DROPPED = """set system host-name sw
set interfaces xe-0/0/30 unit 0 family inet address 10.30.0.1/24
set interfaces xe-0/0/1 unit 0 family inet address 10.1.0.1/24
set routing-options static route 10.30.0.0/16 next-hop xe-0/0/30.0
set routing-options static route 0.0.0.0/0 next-hop 10.1.0.254
"""

_ROUTEROS_NEXT_HOPS = """/interface ethernet
set [ find default-name=sfp28-1 ] comment="wan"
set [ find default-name=sfp-sfpplus1 ] comment="lan"
/ip address
add address=192.0.2.2/30 interface=sfp28-1
add address=10.9.0.1/24 interface=sfp-sfpplus1
/ip route
add dst-address=0.0.0.0/0 gateway=sfp28-1
add dst-address=10.9.0.0/16 gateway=sfp-sfpplus1
"""


class TestANextHopThatIsAnInterface:
    """Junos ``next-hop et-0/0/24.0`` and RouterOS ``gateway=ether1``
    put an interface name where an address usually is.  The route
    follows its interface, and goes with it when it is dropped."""

    def test_a_junos_route_follows_the_port(self) -> None:
        junos = get_codec("juniper_junos")
        job = run_plan_with_models(
            junos, junos, _JUNOS_NEXT_HOP,
            _profile("juniper_junos/EX4600-40F"), _profile("juniper_junos/QFX5120-48Y"),
        )
        assert job.port_renames == {"et-0/0/24": "et-0/0/48"}
        assert "static route 0.0.0.0/0 next-hop et-0/0/48.0" in job.rendered
        assert "et-0/0/24" not in job.rendered

    def test_a_junos_route_goes_with_a_dropped_port_and_is_listed(self) -> None:
        junos = get_codec("juniper_junos")
        job = run_plan_with_models(
            junos, junos, _JUNOS_NEXT_HOP_DROPPED,
            _profile("juniper_junos/QFX5120-48Y"), _profile("juniper_junos/EX4600-40F"),
        )
        plan = job.port_mapping_plan
        assert job.port_drops == ["xe-0/0/30"]
        assert plan.lost_routes == ["10.30.0.0/16"]
        assert "10.30.0.0/16" not in job.rendered
        assert "static route 0.0.0.0/0 next-hop 10.1.0.254" in job.rendered

    def test_routeros_gateways_follow_their_ports(self) -> None:
        """The two ports change places, more or less: before the fix
        ``gateway=sfp-sfpplus1`` was left naming the port the UPLINK had
        been paired onto -- a real port, and the wrong one."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NEXT_HOPS, _profile(_CCR2004), _profile(_CRS310),
        )
        assert job.port_renames == {"sfp-sfpplus1": "ether1", "sfp28-1": "sfp-sfpplus1"}
        assert "add dst-address=0.0.0.0/0 gateway=sfp-sfpplus1" in job.rendered
        assert "add dst-address=10.9.0.0/16 gateway=ether1" in job.rendered

    def test_an_address_is_never_taken_for_an_interface(self) -> None:
        def reference(gateway: str, names: set[str], units: bool = True):
            return route_port_reference(SimpleNamespace(gateway=gateway), names, units=units)

        assert reference("10.0.0.1", {"ether1", "10.0.0.2"}) is None
        assert reference("", {"ether1"}) is None
        assert reference("ether1", {"ether1"}) == ("ether1", "")
        assert reference("et-0/0/24.0", {"et-0/0/24"}) == ("et-0/0/24", ".0")
        assert reference("et-0/0/24.0", {"et-0/0/24"}, units=False) is None
        assert reference("et-0/0/24.x", {"et-0/0/24"}) is None


# ---------------------------------------------------------------------------
# What else a dropped port takes
# ---------------------------------------------------------------------------

_IOS_TRACK = """hostname sw
!
track 1 interface GigabitEthernet1/0/30 line-protocol
!
interface GigabitEthernet1/0/30
 description uplink
!
interface Vlan10
 ip address 10.10.0.2 255.255.255.0
 vrrp 20 ip 10.10.0.1
 vrrp 20 track 1 decrement 20
!
end
"""

_IOS_TUNNEL_ROUTE = """hostname sw
!
interface GigabitEthernet1/0/1
 description user
!
interface Tunnel0
 ip address 10.255.0.1 255.255.255.252
!
ip route 10.8.0.0 255.255.0.0 Tunnel0
!
end
"""

_IOS_TUNNEL_ENDS = """hostname sw
!
interface GigabitEthernet1/0/1
 description user
!
interface Loopback0
 ip address 192.0.2.1 255.255.255.255
!
interface Tunnel0
 ip address 10.9.0.1 255.255.255.252
 tunnel source Loopback0
 tunnel destination 198.51.100.7
!
end
"""

_EOS_VTEP = """hostname leaf
!
interface Ethernet1
   description up
!
interface Loopback0
   ip address 10.255.0.1/32
!
interface Vxlan1
   vxlan source-interface Loopback0
   vxlan udp-port 4789
   vxlan vlan 10 vni 10010
!
vlan 10
!
end
"""


class TestWhatElseADroppedPortTakes:
    def test_a_vrrp_track_entry_on_an_interface_that_stays(self) -> None:
        """Port 30 has no place on a 24-port switch.  ``Vlan10`` stays,
        and its VRRP group no longer tracks anything -- which the job
        used to leave for the operator to find."""
        ios = get_codec("cisco_iosxe_cli")
        job = run_plan_with_models(
            ios, ios, _IOS_TRACK,
            _profile("cisco_iosxe/C9300-48P"), _profile("cisco_iosxe/C9300-24P"),
        )
        plan = job.port_mapping_plan
        assert job.port_drops == ["GigabitEthernet1/0/30"]
        assert "interface Vlan10" in job.rendered and "track" not in job.rendered
        assert plan.lost_tracking == ["Vlan10"]
        assert any(
            "1 interface(s) lost a VRRP track entry with what it named" in w
            and "Vlan10" in w for w in job.warnings
        )

    def test_nothing_is_listed_when_the_tracked_port_has_a_place(self) -> None:
        ios = get_codec("cisco_iosxe_cli")
        same = _profile("cisco_iosxe/C9300-48P")
        job = run_plan_with_models(ios, ios, _IOS_TRACK, same, same)
        assert job.port_mapping_plan.lost_tracking == []
        assert "track 1 interface GigabitEthernet1/0/30 line-protocol" in job.rendered
        assert " vrrp 20 track 1 decrement 20" in job.rendered.splitlines()

    def test_a_vtep_source(self) -> None:
        """The operator drops the loopback the VTEP is bound to.

        Called without the wrapper on purpose: the Arista renderer
        writes its default source name, ``Loopback0``, when the binding
        is empty, so the dropped name IS still in the output -- which
        is exactly why the plan has to say the source is gone."""
        eos = get_codec("arista_eos")
        same = _profile("arista_eos/DCS-7050SX-64")
        job = migration_pipeline.run_plan_with_models(
            eos, eos, _EOS_VTEP, same, same, port_rename_map={"Loopback0": None},
        )
        assert job.port_mapping_plan.lost_vtep_sources == ["Loopback0"]
        assert "interface Loopback0" not in [
            line.strip() for line in job.rendered.splitlines()
        ]
        assert any("the VXLAN source interface was dropped (Loopback0)" in w for w in job.warnings)

    def test_a_tunnels_source(self) -> None:
        """The operator drops the loopback a tunnel leaves from: the
        tunnel stays, without a source, and the plan says so."""
        ios = get_codec("cisco_iosxe_cli")
        same = _profile("cisco_iosxe/C9300-48P")
        job = run_plan_with_models(
            ios, ios, _IOS_TUNNEL_ENDS, same, same, port_rename_map={"Loopback0": None},
        )
        assert job.port_mapping_plan.lost_tunnel_sources == ["Tunnel0"]
        assert "tunnel source" not in job.rendered
        assert "tunnel destination 198.51.100.7" in job.rendered
        (line,) = [w for w in job.warnings if "tunnel(s) left from" in w]
        assert line == (
            "port mapping: 1 tunnel(s) left from a dropped port, so the tunnel "
            "has no source on the target — give it one: Tunnel0"
        )

    def test_a_tunnels_source_that_moves_follows(self) -> None:
        ios = get_codec("cisco_iosxe_cli")
        same = _profile("cisco_iosxe/C9300-48P")
        job = run_plan_with_models(
            ios, ios, _IOS_TUNNEL_ENDS, same, same, port_rename_map={"Loopback0": "Loopback9"},
        )
        assert job.port_mapping_plan.lost_tunnel_sources == []
        assert " tunnel source Loopback9" in job.rendered.splitlines()

    def test_a_tunnel_that_went_did_not_lose_its_source(self) -> None:
        tree = _tree(interfaces=[
            {"name": "Tunnel0", "tunnel_source_interface": "Loopback0"},
            {"name": "Tunnel1", "tunnel_source_interface": "Loopback0"},
            {"name": "Tunnel2", "tunnel_source_interface": "Loopback1"},
            {"name": "Loopback0"},
        ])
        _dropped, taken = migration_pipeline._taken_with_dropped_ports(
            tree, ["Loopback0", "Tunnel1"],
        )
        assert taken["lost_tunnel_sources"] == ["Tunnel0"]

    def test_a_lag_no_member_of_which_was_parsed_is_not_emptied(self) -> None:
        """A LAG with no members cannot have lost them all."""
        tree = _tree(lags=[{"name": "fortilink", "members": []}])
        _dropped, taken = migration_pipeline._taken_with_dropped_ports(tree, ["port1"])
        assert taken["emptied_lags"] == [] and taken["shrunk_lags"] == []

    def test_members_are_counted_from_what_the_run_dropped(self) -> None:
        """...not from what a map asked for: a member the translator
        dropped on its own shrinks the LAG just the same."""
        tree = _tree(lags=[{"name": "Trk1", "members": ["51", "52"]}])
        _dropped, taken = migration_pipeline._taken_with_dropped_ports(tree, ["52"])
        assert taken["shrunk_lags"] == ["Trk1"] and taken["emptied_lags"] == []
        _dropped, taken = migration_pipeline._taken_with_dropped_ports(tree, ["51", "52"])
        assert taken["emptied_lags"] == ["Trk1"]

    def test_a_port_is_dropped_by_the_name_the_config_uses(self) -> None:
        tree = _tree(
            interfaces=[{"name": "core-a", "default_name": "ether2"}],
            static_routes=[{"destination": "10.0.0.0/8", "gateway": "core-a"}],
            dhcp_servers=[{"interface": "core-a", "network": "10.1.0.0/24"}],
        )
        dropped, taken = migration_pipeline._taken_with_dropped_ports(tree, ["core-a"])
        assert dropped == {"core-a"}
        assert taken["lost_routes"] == ["10.0.0.0/8"]
        assert taken["lost_dhcp_pools"] == ["10.1.0.0/24"]
        # Its factory name is not a key: nothing in the config goes by it.
        _dropped, taken = migration_pipeline._taken_with_dropped_ports(tree, ["ether2"])
        assert taken["lost_routes"] == [] and taken["lost_dhcp_pools"] == []

    def test_what_a_drop_took_is_read_from_the_run_not_from_the_map(self) -> None:
        """Nobody asked for the tunnel to go: the translator dropped
        it because the target cannot express one.  Its route went with
        it all the same, and the plan has to say so."""
        job = run_plan_with_models(
            get_codec("cisco_iosxe_cli"), AOSS, _IOS_TUNNEL_ROUTE,
            _profile("cisco_iosxe/C9300-48P"), _device("standalone", {"model": "JL260A"}),
        )
        assert "Tunnel0" in job.port_drops
        assert job.port_mapping_plan.lost_routes == ["10.8.0.0/16"]

    def test_a_vtep_source_that_stays_is_not_listed(self) -> None:
        eos = get_codec("arista_eos")
        same = _profile("arista_eos/DCS-7050SX-64")
        job = run_plan_with_models(
            eos, eos, _EOS_VTEP, same, same, port_rename_map={"Ethernet1": None},
        )
        assert job.port_drops == ["Ethernet1"]
        assert job.port_mapping_plan.lost_vtep_sources == []

    def test_an_interface_that_went_did_not_lose_its_tracking(self) -> None:
        """``lost_tracking`` is about an interface that STAYS and no
        longer follows the port it tracked."""
        tree = _tree(interfaces=[
            {"name": "Vlan10", "vrrp_groups": [{"group_id": 1, "track_interfaces": ["p30"]}]},
            {"name": "Vlan20", "vrrp_groups": [{"group_id": 2, "track_interfaces": ["p30"]}]},
            {"name": "p30"},
        ])
        _dropped, taken = migration_pipeline._taken_with_dropped_ports(tree, ["p30", "Vlan20"])
        assert taken["lost_tracking"] == ["Vlan10"]


# ---------------------------------------------------------------------------
# Smaller rules
# ---------------------------------------------------------------------------

_EOS_TWO_MGMT = """hostname sw
!
interface Management2
   vrf MGMT
   ip address 192.0.2.11/24
!
interface Management1
   vrf MGMT
   ip address 192.0.2.10/24
!
interface Ethernet1
   description user
!
end
"""

_IOS_ONE_MGMT = """hostname sw
!
interface GigabitEthernet0/0
 vrf forwarding Mgmt-vrf
 ip address 192.0.2.10 255.255.255.0
!
interface GigabitEthernet1/0/1
 description user
!
end
"""

_IOS_TWO_PORTS = """hostname sw
!
interface GigabitEthernet1/0/1
 description one
!
interface GigabitEthernet1/0/2
 description two
!
end
"""


class TestSmallerRules:
    def test_the_declared_devices_own_port_keeps_a_name_nobody_decided(self) -> None:
        """Two management ports, both ``oobm`` by name shape.  The one
        the config writes first is not a port of the declared 7050SX;
        the device's own port keeps the name all the same."""
        job = run_plan_with_models(
            get_codec("arista_eos"), AOSS, _EOS_TWO_MGMT,
            _profile("arista_eos/DCS-7050SX-64"), TARGET_2930M_48G,
        )
        assert job.port_renames["Management1"] == "oobm"
        assert job.port_mapping_plan.displaced == ["Management2"]
        assert "192.0.2.10" in job.rendered and "192.0.2.11" not in job.rendered

    def test_only_the_targets_own_form_for_a_management_port_is_exempt(self) -> None:
        """``oobm`` is where AOS-S keeps a management port, and naming
        it is not "a target the device does not list".  Keeping the
        port under its Cisco name is."""
        ios = get_codec("cisco_iosxe_cli")
        source = _profile("cisco_iosxe/C9300-48P")
        named = run_plan_with_models(
            ios, AOSS, _IOS_ONE_MGMT, source, TARGET_2930M_48G,
            port_rename_map={"GigabitEthernet0/0": "oobm"},
        )
        assert named.port_mapping_plan.off_target == []
        assert named.status == MigrationJobStatus.completed
        kept = run_plan_with_models(
            ios, AOSS, _IOS_ONE_MGMT, source, TARGET_2930M_48G,
            port_rename_map={"GigabitEthernet0/0": "GigabitEthernet0/0"},
        )
        assert kept.port_mapping_plan.off_target == ["GigabitEthernet0/0"]

    def test_a_target_that_is_not_text_is_set_aside(self) -> None:
        """Neither a name nor a drop.  Passed on, it replaced the
        pairing's entry with nothing and the port kept its old name."""
        ios = get_codec("cisco_iosxe_cli")
        job = run_plan_with_models(
            ios, AOSS, _IOS_TWO_PORTS,
            _profile("cisco_iosxe/C9300-48P"), TARGET_2930M_48G,
            port_rename_map={"GigabitEthernet1/0/2": 7},
        )
        plan = job.port_mapping_plan
        assert plan.ignored_overrides == ["GigabitEthernet1/0/2"] and plan.overridden == []
        assert job.port_renames["GigabitEthernet1/0/2"] == "1/2"

    def test_an_abbreviated_target_is_reported_but_not_recognised(self) -> None:
        """A limit, pinned so it is not mistaken for a guarantee:
        ``Gi1/0/1`` is the port ``GigabitEthernet1/0/1`` to the device
        and a different name to netcanon.  The job is ``completed``;
        what it says is that the name is not one the model lists, and
        that it may be another spelling of a port."""
        ios = get_codec("cisco_iosxe_cli")
        same = _profile("cisco_iosxe/C9300-48P")
        job = run_plan_with_models(
            ios, ios, _IOS_TWO_PORTS, same, same,
            port_rename_map={"GigabitEthernet1/0/2": "Gi1/0/1"},
        )
        plan = job.port_mapping_plan
        assert plan.off_target == ["Gi1/0/1"] and plan.fused == {}
        assert job.status == MigrationJobStatus.completed
        (line,) = [w for w in job.warnings if "override target(s)" in w]
        assert "it may share that port with the source port already paired to it" in line

    def test_a_unit_suffix_is_a_number(self) -> None:
        plan = SimpleNamespace(
            off_inventory=["ether1.backup", "ge-0/0/0.54", "ge-0/0/0."],
            rename_map={"ether1": "sfp1", "ge-0/0/0": "ge-0/0/5"},
        )
        names = dict(plan.rename_map)
        assert migration_pipeline._sub_interface_followers(plan, {}, names) == {
            "ge-0/0/0.54": "ge-0/0/5.54",
        }

    def test_a_sub_interface_whose_config_states_its_port_keeps_its_name(self) -> None:
        """Between two configs of one codec it stands, and goes where
        its port goes by the reference to it; dropped with it."""
        plan = SimpleNamespace(off_inventory=["gn-mgmt"])
        stated = {"gn-mgmt": ("ether3", 84)}
        follow = migration_pipeline._sub_interface_followers
        assert follow(plan, {}, {"ether3": "sfp-sfpplus3"}, stated) == {"gn-mgmt": "gn-mgmt"}
        assert follow(plan, {"ether3": None}, {"ether3": "sfp-sfpplus3"}, stated) == {"gn-mgmt": None}
        assert follow(plan, {}, {}, stated) == {}

    def test_a_unit_of_a_port_that_keeps_its_name_keeps_its_own(self) -> None:
        """The parent's NAME on the target is what a unit follows.  A
        port an operator named keeps that name while its hardware
        moves, so its unit keeps its name too."""
        plan = SimpleNamespace(
            off_inventory=["core-a.100"], rename_map={"core-a": "sfp-sfpplus2"},
        )
        assert migration_pipeline._sub_interface_followers(
            plan, {}, {"core-a": "core-a"},
        ) == {"core-a.100": "core-a.100"}
        assert migration_pipeline._sub_interface_followers(
            plan, {"core-a": "wan"}, {"core-a": "core-a"},
        ) == {"core-a.100": "wan.100"}

    def test_an_ignored_entry_for_a_name_the_config_lacks_is_not_listed(self) -> None:
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
            port_rename_map={"999": "", "7": " "},
        )
        assert job.port_mapping_plan.ignored_overrides == ["7"]

    def test_a_logical_name_an_operator_put_on_a_port_occupies_it(self) -> None:
        """``unused_target`` is the ports still free.  A port the
        operator gave to an aggregate is not one of them."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("arista_eos"), _FORTIGATE,
            _profile("fortigate/100E"), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"fortilink": "Ethernet9"},
        )
        unused = job.port_mapping_plan.unused_target
        assert "Ethernet9" not in unused and "Ethernet10" in unused


# ---------------------------------------------------------------------------
# A logical name on a port the target does not have
# ---------------------------------------------------------------------------


class TestALogicalNameOnAPortTheTargetLacks:
    """The complement of "a logical name ended on a port of the
    target".  A VLAN interface the FortiGate codec reads as a physical
    port was formatted as one for the target.  The translator goes by
    what the config states now, so the check is asked directly, of a
    run written out by hand.  Where the target has that
    port the name is displaced.  Where it has not, nothing collides --
    and the interface's address is on a port the declared device does
    not have, which used to be ``completed`` with nothing said.

    The VLAN is on the hardware switch ``internal``, so it is a VLAN
    interface; on a port it is a unit of that port, whose name is not
    put to the classifier (the last test)."""

    def test_a_vlan_interface_keeps_its_name_and_asks_for_a_decision(self) -> None:
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("cisco_iosxe_cli"), _FORTIGATE_CASE,
            _profile("fortigate/100E"), _profile("cisco_iosxe/C9300-24P"),
            free_text=("DMZ",),
        )
        plan = job.port_mapping_plan
        assert " name DMZ" in job.rendered.splitlines()
        assert plan.landed_off_target == {} and plan.unresolved_ports == []
        # Nothing shares the name, so it is not dropped.  (The
        # switch ``internal`` has no form on a Catalyst, and is.)
        assert plan.displaced == [] and job.port_drops == ["internal"]
        # Neither is a port, and the plan does not decide them: the
        # job lists them, as the same request with no devices does.
        assert job.unresolved_ports == ["internal"] and job.untranslated_ports == ["DMZ"]
        assert job.status == MigrationJobStatus.partial

    @pytest.mark.parametrize(
        ("codec", "profile", "landed"),
        [
            ("cisco_iosxe_cli", "cisco_iosxe/C9300-24P", "GigabitEthernet0/1"),
            ("juniper_junos", "juniper_junos/QFX5120-48Y", "ge-0/0/1"),
            ("opnsense", "opnsense/VirtIO-4port", "igb1"),
        ],
    )
    def test_whatever_form_the_target_gives(self, codec: str, profile: str, landed: str) -> None:
        """A C9300 has no ``GigabitEthernet0/1``, a QFX5120 no ``ge-``
        port and a VirtIO guest no ``igb``."""
        assert landed not in _profile(profile).names()
        assert _landings(codec, profile, "DMZ", landed) == {"DMZ": landed}
        assert _landings(codec, profile, "DMZ", landed, DMZ=landed) == {}

    def test_between_two_fortigates_it_stays(self) -> None:
        """A job from a codec to itself puts no name to the
        classifier.  ``DMZ`` is an operator's name for a VLAN
        interface and stays; it was read as a port and written
        ``dmz1``, a port a 100E does not have."""
        fortigate = get_codec("fortigate_cli")
        same = _profile("fortigate/100E")
        job = run_plan_with_models(fortigate, fortigate, _FORTIGATE_CASE, same, same)
        plan = job.port_mapping_plan
        assert job.port_renames == {} and job.port_drops == []
        assert plan.landed_off_target == {} and plan.unresolved_ports == []
        assert 'edit "DMZ"' in job.rendered and "dmz1" not in job.rendered
        assert _partial_for_its_parent_alone(job, "DMZ"), (job.status, job.warnings)

    def test_the_operator_deciding_it_clears_it(self) -> None:
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("cisco_iosxe_cli"), _FORTIGATE_CASE,
            _profile("fortigate/100E"), _profile("cisco_iosxe/C9300-24P"),
            port_rename_map={"DMZ": "Vlan20", "internal": None}, free_text=("DMZ",),
        )
        plan = job.port_mapping_plan
        assert plan.landed_off_target == {} and plan.unresolved_ports == []
        assert job.unresolved_ports == []
        assert job.status == MigrationJobStatus.completed

    def test_on_a_port_it_is_a_unit_that_follows_the_port(self) -> None:
        """``DMZ`` on ``port1`` tags the frames of ``port1`` alone: it
        is a sub-interface, and goes where ``port1`` goes with its tag.
        Its name is not read as the port ``dmz``, so nothing lands off
        the target."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("cisco_iosxe_cli"),
            _FORTIGATE_CASE.replace('"internal"', '"port1"'),
            _profile("fortigate/100E"), _profile("cisco_iosxe/C9300-24P"),
        )
        plan = job.port_mapping_plan
        port = job.port_renames["port1"]
        assert job.port_renames["DMZ"] == f"{port}.20"
        lines = job.rendered.splitlines()
        unit = lines.index(f"interface {port}.20")
        assert lines[unit + 1:unit + 3] == [
            " encapsulation dot1Q 20", " ip address 10.20.20.1 255.255.255.0",
        ]
        assert plan.landed_off_target == {} and plan.unresolved_ports == []

    def test_a_logical_name_given_the_targets_own_form_is_where_it_belongs(self) -> None:
        """A LAG that becomes the target's LAG name is not a landing
        on a port: only a name the target codec reads as a physical
        port counts."""
        job = SimpleNamespace(
            port_renames={"Port-channel1": "ae0", "Vlan10": "irb.10"}, port_drops=[],
        )
        junos = get_codec("juniper_junos")
        assert migration_pipeline._unlisted_landings(
            ["Port-channel1", "Vlan10", "p1"], ["p1"], {"p1": "ge-0/0/1"}, job,
            get_codec("cisco_iosxe_cli"), junos, ["ge-0/0/1"], True,
        ) == {}

    def test_a_classifier_that_raises_cannot_fail_the_job(self) -> None:
        def explode(_name: str):
            raise RuntimeError("no")

        job = SimpleNamespace(port_renames={"agg": "ge-0/0/9"}, port_drops=[])
        broken = SimpleNamespace(classify_port_name=explode)
        assert migration_pipeline._unlisted_landings(
            ["agg"], [], {}, job, broken, broken, ["ge-0/0/1"], True,
        ) == {}


# ---------------------------------------------------------------------------
# A next hop the rewrite does not reach
# ---------------------------------------------------------------------------

_ROUTEROS_HOP_FORMS = """/interface ethernet
set [ find default-name=ether1 ] comment="a"
set [ find default-name=ether2 ] comment="b"
set [ find default-name=ether3 ] comment="c"
set [ find default-name=ether4 ] comment="d"
/ip address
add address=192.0.2.2/30 interface=ether1
add address=192.0.2.6/30 interface=ether2
add address=192.0.2.10/30 interface=ether3
add address=192.0.2.14/30 interface=ether4
/ip route
add dst-address=0.0.0.0/0 gateway=ether1,ether2
add dst-address=10.23.0.0/16 gateway=ether3@main
add dst-address=10.24.0.0/16 gateway=ether4
add dst-address=10.25.0.0/16 gateway=192.0.2.1
"""


class TestANextHopTheRewriteDoesNotReach:
    """A next hop that is exactly an interface name follows the
    interface; a RouterOS list of them is a route a gateway, and each
    follows its port.  Across vendors a next hop that is an interface,
    or unit 0 of one, is a route out of it; a unit the config gives no
    interface of its own is left as written.  The job used to be ``completed`` with the route still
    naming a port that had moved; it now says which routes, and is
    ``partial``.  (A gateway resolved in the main table,
    ``ether3@main``, is read as that gateway, and follows.)"""

    def test_each_route_of_a_list_follows_its_port(self) -> None:
        """Up to 0.7.7 the list was one route whose gateway was the
        list as written, which the rewrite does not reach: it was
        listed here, and the job held."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_HOP_FORMS, _profile(_CRS310), _profile(_CCR2004),
        )
        plan = job.port_mapping_plan
        lines = job.rendered.splitlines()
        assert "add dst-address=0.0.0.0/0 gateway=sfp-sfpplus1" in lines
        assert "add dst-address=0.0.0.0/0 gateway=sfp-sfpplus2" in lines
        assert "gateway=ether1,ether2" not in job.rendered
        # The plain one followed, and so did the one resolved in main;
        # an address is never a port.
        assert "dst-address=10.23.0.0/16 gateway=sfp-sfpplus3" in job.rendered
        assert "dst-address=10.24.0.0/16 gateway=sfp-sfpplus4" in job.rendered
        assert "@main" not in job.rendered
        assert plan.stale_next_hops == []
        assert job.status == MigrationJobStatus.completed

    def test_on_routeros_6_the_list_is_written_with_the_ports_it_went_to(self) -> None:
        """Between two RouterOS 6 configs the routes are written as
        one list again -- after the rewrite, so the list names where
        each port went."""
        mikrotik = get_codec("mikrotik_routeros")
        text = "# jan/01/2026 00:00:00 by RouterOS 6.49.10\n" + _ROUTEROS_HOP_FORMS
        job = run_plan_with_models(
            mikrotik, mikrotik, text, _profile(_CRS310), _profile(_CCR2004),
        )
        assert "add dst-address=0.0.0.0/0 gateway=sfp-sfpplus1,sfp-sfpplus2" in job.rendered.splitlines()
        assert job.port_mapping_plan.stale_next_hops == []
        assert job.status == MigrationJobStatus.completed

    def test_nothing_is_reported_while_the_named_ports_stay_where_they_are(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        same = _profile(_CRS310)
        job = run_plan_with_models(mikrotik, mikrotik, _ROUTEROS_HOP_FORMS, same, same)
        assert job.port_mapping_plan.stale_next_hops == []
        assert job.status == MigrationJobStatus.completed

    def test_a_dropped_port_takes_its_route_of_the_list_with_it(self) -> None:
        """The route through the port that is kept stays; the one
        through the port dropped goes with it, and is said."""
        mikrotik = get_codec("mikrotik_routeros")
        same = _profile(_CRS310)
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_HOP_FORMS, same, same,
            port_rename_map={"ether2": None},
        )
        plan = job.port_mapping_plan
        assert plan.stale_next_hops == []
        assert plan.lost_routes == ["0.0.0.0/0"]
        assert "add dst-address=0.0.0.0/0 gateway=ether1" in job.rendered.splitlines()
        assert "gateway=ether2" not in job.rendered

    def test_across_vendors_a_unit_of_an_interface(self) -> None:
        """``next-hop xe-0/0/3.0`` is unit 0 of the port, which is the
        port's own record in the tree: onto another vendor the route
        goes out of the port, under the name it is paired with, and is
        not stale.  A unit the config gives no interface of its own
        (``xe-0/0/3.7``) means a unit only on Junos, so it is not
        rewritten -- and is said.  Dropped, the route goes with its
        port and is listed there instead."""
        junos, eos = get_codec("juniper_junos"), get_codec("arista_eos")
        text = _JUNOS_NEXT_HOP.replace("et-0/0/24", "xe-0/0/3")
        devices = (_profile("juniper_junos/QFX5120-48Y"), _profile("arista_eos/DCS-7050SX-64"))
        job = run_plan_with_models(junos, eos, text, *devices)
        moved = job.port_renames["xe-0/0/3"]
        assert moved != "xe-0/0/3"
        assert f"ip route 0.0.0.0/0 {moved}" in job.rendered.splitlines()
        assert "xe-0/0/3" not in job.rendered
        assert job.port_mapping_plan.stale_next_hops == []
        job = run_plan_with_models(
            junos, eos, text.replace("xe-0/0/3.0", "xe-0/0/3.7"), *devices,
        )
        assert "ip route 0.0.0.0/0 xe-0/0/3.7" in job.rendered.splitlines()
        assert job.port_mapping_plan.stale_next_hops == ["0.0.0.0/0"]
        assert job.status == MigrationJobStatus.partial
        job = run_plan_with_models(
            junos, eos, text, *devices, port_rename_map={"xe-0/0/3": None},
        )
        plan = job.port_mapping_plan
        assert plan.stale_next_hops == [] and plan.lost_routes == ["0.0.0.0/0"]

    def test_the_route_is_said_after_the_advice_on_ports(self) -> None:
        """"Map or drop each one" is about the names listed before
        it, and a stale route is not one of them: no entry rewrites
        it.  So the sentence on routes comes after that advice.  (The
        stale route is through a unit the config gives no interface
        of its own.)"""
        junos, eos = get_codec("juniper_junos"), get_codec("arista_eos")
        text = _JUNOS_NEXT_HOP.replace("et-0/0/24.0", "xe-0/0/3.7").replace(
            "et-0/0/24", "xe-0/0/3",
        ) + (
            "set interfaces xe-0/0/60 unit 0 family inet address 10.9.0.1/24\n"
        )
        devices = (_profile("juniper_junos/QFX5120-48Y"), _profile("arista_eos/DCS-7050SX-64"))
        job = run_plan_with_models(junos, eos, text, *devices)
        plan = job.port_mapping_plan
        assert plan.unresolved_ports == ["xe-0/0/60"]
        assert plan.stale_next_hops == ["0.0.0.0/0"]
        assert job.status == MigrationJobStatus.partial
        assert job.error.index("Review the port mapping") < job.error.index("static route(s) still name")

    def test_a_route_that_went_with_its_interface_is_not_stale(self) -> None:
        tree = _tree(
            interfaces=[{"name": "p1"}, {"name": "p2"}],
            static_routes=[
                {"destination": "10.0.0.0/8", "interface": "p1", "gateway": "p2,p1"},
                {"destination": "10.1.0.0/16", "gateway": "p2 , p9"},
                {"destination": "10.2.0.0/16", "gateway": "192.0.2.1"},
            ],
        )
        job = SimpleNamespace(port_renames={"p2": "q2"}, port_drops=["p1"])
        assert migration_pipeline._stale_next_hops(tree, job, True, {}) == ["10.1.0.0/16"]


# ---------------------------------------------------------------------------
# More small rules
# ---------------------------------------------------------------------------


class TestMoreSmallRules:
    def test_the_management_form_in_another_case_is_the_form(self) -> None:
        """``OOBM`` used to be exempt from the off-target report (the
        comparison folds case) and not re-spelt, so the output carried
        ``interface OOBM`` instead of the ``oobm`` block, with nothing
        reported."""
        job = run_plan_with_models(
            get_codec("cisco_iosxe_cli"), AOSS, _IOS_ONE_MGMT,
            _profile("cisco_iosxe/C9300-48P"), TARGET_2930M_48G,
            port_rename_map={"GigabitEthernet0/0": "OOBM"},
        )
        assert job.port_renames["GigabitEthernet0/0"] == "oobm"
        lines = [line.strip() for line in job.rendered.splitlines()]
        assert "oobm" in lines and "interface OOBM" not in lines
        assert job.port_mapping_plan.off_target == []

    def test_a_unit_of_a_port_of_the_target_is_not_off_target(self) -> None:
        junos = get_codec("juniper_junos")
        device = _profile("juniper_junos/EX4300-48T")
        job = run_plan_with_models(
            junos, junos, _JUNOS_UNITS, device, device,
            port_rename_map={"ge-0/0/0.54": "ge-0/0/7.54"},
        )
        assert job.port_renames["ge-0/0/0.54"] == "ge-0/0/7.54"
        assert job.port_mapping_plan.off_target == []

    def test_dropped_ports_are_mentioned_only_when_an_undecided_one_was(self) -> None:
        """The operator dropped a port themselves, and a kept
        management port still asks for a decision.  Nothing that needs
        deciding was dropped, so the job's sentence must not say
        "unplaced ports were dropped"."""
        job = run_plan_with_models(
            get_codec("cisco_iosxe_cli"), AOSS, _IOS_ONE_MGMT,
            _profile("cisco_iosxe/C9300-48P"), TARGET_2930M_48G,
            port_rename_map={"GigabitEthernet1/0/1": None},
        )
        assert job.port_drops == ["GigabitEthernet1/0/1"]
        assert job.port_mapping_plan.unresolved_ports == ["GigabitEthernet0/0"]
        assert "need a decision" in job.error
        assert "Unplaced ports were dropped" not in job.error


# ---------------------------------------------------------------------------
# The checks made on every job can fail
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Names the pairing does not decide
# ---------------------------------------------------------------------------

#: Two Junos VLAN interfaces, ``irb.100`` and the older ``vlan.100``,
#: which a target with one VLAN interface for each VLAN writes as one;
#: and ``fxp0``, a management port an EX4300 lists no place for.
_JUNOS_TWO_VLAN_INTERFACES = "\n".join([
    "set system host-name r1",
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24",
    "set interfaces lo0 unit 0 family inet address 192.0.2.1/32",
    "set interfaces irb unit 100 family inet address 192.0.2.65/26",
    "set interfaces vlan unit 100 family inet address 192.0.2.2/32",
    "set interfaces fxp0 unit 0 family inet address 198.51.100.9/24",
    "",
])

#: A FortiGate aggregate an operator called ``LAG_CORE``.  No
#: classifier reads the name, so the translator leaves it as it is.
_FORTIGATE_LAG_NAMED = """\
config system interface
    edit "internal1"
        set type physical
    next
    edit "internal2"
        set type physical
    next
    edit "LAG_CORE"
        set ip 192.168.1.1 255.255.255.0
        set type aggregate
        set member "internal1" "internal2"
    next
end
"""

#: A Catalyst's GRE tunnel.  AOS-S has no form for a tunnel.
_IOS_TUNNEL = """\
hostname r1
interface GigabitEthernet1/0/1
 description uplink
interface Tunnel0
 ip address 172.16.0.1 255.255.255.252
 tunnel source GigabitEthernet1/0/1
 tunnel destination 198.51.100.9
"""


class TestNamesThePairingLeaves:
    """The pairing decides hardware ports; every other name goes to
    the translator, and with both devices declared nothing asked what
    it made of them.  Each case below said ``completed`` (or was
    ``partial`` for its ports alone) where the same request with no
    devices said ``partial`` for the name.  The same three questions
    are asked now, the names are on the job apart from the plan's,
    and an entry settles each."""

    def test_a_name_left_under_the_sources_name(self) -> None:
        """The members join ``ae0``, and the aggregate's address is
        on ``LAG_CORE``, an interface no Junos device has.  The output
        says so beside the bundle, which is the one record the job
        counts as written otherwise than the source states it."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("juniper_junos"), _FORTIGATE_LAG_NAMED,
            _profile("fortigate/60F"), _profile("juniper_junos/EX4300-48T"),
        )
        assert "set interfaces LAG_CORE unit 0 family inet address 192.168.1.1/24" in (
            job.rendered.splitlines()
        )
        said = (
            "the LAG LAG_CORE is written as ae0, and other lines of this output "
            "have it as LAG_CORE, which is no bundle on Junos: an entry in the "
            "port map from the name the LAG has in the source to ae0 moves them"
        )
        assert f"# review: {said}" in job.rendered.splitlines()
        assert f"Review: {said}." in job.warnings
        assert job.untranslated_ports == ["LAG_CORE"]
        assert job.port_mapping_plan.unresolved_ports == []
        assert job.status == MigrationJobStatus.partial
        assert job.error == (
            "The target left out 1 record(s), or wrote them otherwise than the "
            "source states them, for a reason of its own; the job's warnings name "
            "each. "
            "Port names are not settled: 1 name(s) could not be read as any kind "
            "of port: whatever the output has of them is under the name the source "
            "config has for them, which the target may not accept. An entry in "
            "port_rename_map settles each: for a name left as it was, the name it "
            "is to have on the target (its own, if that is right there) or null."
        )

    def test_the_entry_that_settles_it_is_not_off_the_device(self) -> None:
        """``ae0`` is no port of an EX4300, and is where the aggregate
        belongs: the entry the job asked for raises nothing else."""
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("juniper_junos"), _FORTIGATE_LAG_NAMED,
            _profile("fortigate/60F"), _profile("juniper_junos/EX4300-48T"),
            port_rename_map={"LAG_CORE": "ae0"},
        )
        assert "set interfaces ae0 unit 0 family inet address 192.168.1.1/24" in (
            job.rendered.splitlines()
        )
        assert job.port_mapping_plan.off_target == []
        assert (job.status, job.untranslated_ports, job.error) == (
            MigrationJobStatus.completed, [], None,
        )

    def test_an_entry_that_puts_it_on_a_port_the_device_lacks_is(self) -> None:
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("juniper_junos"), _FORTIGATE_LAG_NAMED,
            _profile("fortigate/60F"), _profile("juniper_junos/EX4300-48T"),
            port_rename_map={"LAG_CORE": "ge-0/0/99"},
        )
        assert job.port_mapping_plan.off_target == ["ge-0/0/99"]

    def test_two_logical_names_on_one(self) -> None:
        """The pairing's account (``fxp0``) and the job's (the two
        VLAN interfaces) side by side, each in its own words."""
        junos, eos = get_codec("juniper_junos"), get_codec("arista_eos")
        devices = (_profile("juniper_junos/EX4300-48T"), _profile("arista_eos/DCS-7050SX-64"))
        job = run_plan_with_models(
            junos, eos, _JUNOS_TWO_VLAN_INTERFACES, *devices, expect_fused=True,
        )
        plan = job.port_mapping_plan
        assert job.fused_ports == {"Vlan100": ["irb.100", "vlan.100"]}
        assert plan.fused == {} and plan.unresolved_ports == ["fxp0"]
        assert job.unresolved_ports == [] and job.untranslated_ports == []
        assert job.status == MigrationJobStatus.partial
        assert job.error.startswith("Port mapping is incomplete: 1 name(s) in the source config")
        assert job.error.endswith(
            "Review the port mapping and map or drop each one. Port names are not "
            "settled: 1 name(s) in the output received more than one source name, "
            "so the config of two interfaces is written as one. An entry in "
            "port_rename_map settles each: a name of its own, or null, for all "
            "but one of the names that share one."
        )
        settled = run_plan_with_models(
            junos, eos, _JUNOS_TWO_VLAN_INTERFACES, *devices,
            port_rename_map={"vlan.100": None, "fxp0": None},
        )
        assert (settled.status, settled.fused_ports, settled.error) == (
            MigrationJobStatus.completed, {}, None,
        )

    def test_a_tunnel_the_target_has_no_form_for(self) -> None:
        devices = (_profile("cisco_iosxe/C9300-48P"), _profile("aruba_aoss/2930F-24G"))
        ios = get_codec("cisco_iosxe_cli")
        job = run_plan_with_models(ios, AOSS, _IOS_TUNNEL, *devices)
        assert "Tunnel0" in job.port_drops and "172.16.0.1" not in job.rendered
        assert job.unresolved_ports == ["Tunnel0"]
        assert job.status == MigrationJobStatus.partial
        assert job.error == (
            "Port names are not settled: 1 other name(s) the target has no form for "
            "(such as a loopback, a tunnel or a hardware switch) were dropped from "
            "the output. An entry in port_rename_map settles each: a target name "
            "for a dropped name, or null to say it is to go."
        )
        settled = run_plan_with_models(
            ios, AOSS, _IOS_TUNNEL, *devices, port_rename_map={"Tunnel0": None},
        )
        assert (settled.status, settled.unresolved_ports) == (MigrationJobStatus.completed, [])

    def test_between_two_configs_of_one_codec_nothing_is_listed(self) -> None:
        """No name is put to a classifier there: each stands."""
        same = _profile("juniper_junos/EX4300-48T")
        junos = get_codec("juniper_junos")
        job = run_plan_with_models(junos, junos, _JUNOS_TWO_VLAN_INTERFACES, same, same)
        assert (job.fused_ports, job.unresolved_ports, job.untranslated_ports) == ({}, [], [])
        assert "Port names are not settled" not in (job.error or "")

    def test_with_no_pairing_made_ports_are_asked_after_too(self) -> None:
        """No pairing, so every name went by its shape: the two
        management ports on ``oobm`` are listed like any two names."""
        junos = get_codec("juniper_junos")
        empty = inventory_from_profile(TargetProfile(vendor="juniper_junos", model="Generic"))
        job = run_plan_with_models(junos, AOSS, _JUNOS_TWO_MGMT, empty, TARGET_2930M_48G)
        assert not job.port_mapping_plan.applied
        assert job.fused_ports == {"oobm": ["em0", "em1"]}
        assert job.error.startswith("Port mapping was not made: ")
        assert "Port names are not settled: 1 name(s) in the output" in job.error
        # Devices are declared: the sentence does not offer them.
        assert "declare both devices" not in job.error.lower()


class TestTheChecksOnEveryJobCanFail:
    """Every test above calls the pipeline through a wrapper that
    reads the rendered output back.  A check nobody has seen fail is
    not known to check anything: each is handed, here, a job with the
    defect it is for.  Each defect is one this change really had."""

    def _two_routeros_ports_exchanged(self) -> tuple[MigrationJob, MigrationJob]:
        """A job that MOVES two ports onto each other's hardware, and
        the output an entry that merely NAMES them produces -- which
        is what the first job rendered while the factory name was left
        behind: ``find default-name=ether1 ] name=ether2``."""
        mikrotik = get_codec("mikrotik_routeros")
        same = _profile(_CRS310)
        swap = {"ether1": "ether2", "ether2": "ether1"}
        moved = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PLAIN, same, same, port_rename_map=swap,
        )
        named = run_plan_with_overrides(mikrotik, mikrotik, _ROUTEROS_PLAIN, port_rename_map=swap)
        return moved, named

    def test_hardware_left_behind_under_a_permutation(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        moved, named = self._two_routeros_ports_exchanged()
        assert "set [ find default-name=ether2 ] comment=\"wan\"" in moved.rendered
        assert _not_where_the_job_says(mikrotik, mikrotik, _ROUTEROS_PLAIN, moved) == []
        assert "set [ find default-name=ether1 ] name=ether2" in named.rendered
        moved.rendered = named.rendered
        assert _not_where_the_job_says(mikrotik, mikrotik, _ROUTEROS_PLAIN, moved) == [
            "ether1: the job says ether2, the output has it on ether1",
            "ether2: the job says ether1, the output has it on ether2",
        ]
        # The limit of the old-name check, shown rather than asserted
        # in prose: both moved names are also places something ended.
        assert _names_left_behind(mikrotik, mikrotik, _ROUTEROS_PLAIN, moved) == []

    def test_a_pairing_that_never_reached_the_output(self) -> None:
        """Reported as ``core-a -> Ethernet2`` while the config still
        said ``interface core-a``."""
        mikrotik, eos = get_codec("mikrotik_routeros"), get_codec("arista_eos")
        job = run_plan_with_models(
            mikrotik, eos, _ROUTEROS_NAMED_ROUTE,
            _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"),
        )
        job.rendered = job.rendered.replace("interface Ethernet2\n", "interface core-a\n")
        assert _ports_nobody_reported(mikrotik, eos, _ROUTEROS_NAMED_ROUTE, job) == ["core-a"]
        assert _not_where_the_job_says(mikrotik, eos, _ROUTEROS_NAMED_ROUTE, job) == [
            "core-a: the job says Ethernet2, the output has it on core-a",
        ]

    def test_a_port_with_no_address_left_under_its_old_name(self) -> None:
        """On AOS-S no hardware port carries an address, so the
        address check cannot see one.  The port list can."""
        job = run_plan_with_models(
            AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
        )
        assert _ports_nobody_reported(AOSS, AOSS, CAPTURE_2930F, job) == []
        job.rendered = job.rendered.replace("1/A1", "49")
        assert _ports_nobody_reported(AOSS, AOSS, CAPTURE_2930F, job) == ["49"]
        assert _names_left_behind(AOSS, AOSS, CAPTURE_2930F, job) == ["49"]

    def test_two_interfaces_made_one(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PLAIN, _profile(_CRS310), _profile(_CCR2004),
        )
        assert _merged_addresses(mikrotik, mikrotik, _ROUTEROS_PLAIN, job) == {}
        job.rendered = job.rendered.replace("interface=sfp-sfpplus2", "interface=sfp-sfpplus1")
        assert _merged_addresses(mikrotik, mikrotik, _ROUTEROS_PLAIN, job) == {
            "sfp-sfpplus1": ["ether1", "ether2"],
        }

    def test_two_ports_looked_up_by_one_factory_name(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CCR2004),
        )
        assert _shared_hardware(mikrotik, job) == {}
        job.rendered = job.rendered.replace(
            "find default-name=ether1 ]", "find default-name=sfp-sfpplus1 ] name=oob",
        )
        assert _shared_hardware(mikrotik, job) == {"sfp-sfpplus1": ["core-a", "oob"]}

    def test_two_logical_names_made_one(self) -> None:
        """Two Junos VLAN interfaces both end on ``Vlan100``; the
        reference ``lo0.0`` beside ``lo0`` is one interface, not a
        second."""
        junos, eos = get_codec("juniper_junos"), get_codec("arista_eos")
        job = migration_pipeline.run_plan_with_models(
            junos, eos, _JUNOS_TWO_VLAN_INTERFACES,
            _profile("juniper_junos/EX4300-48T"), _profile("arista_eos/DCS-7050SX-64"),
        )
        assert _logical_names_shared(junos, eos, _JUNOS_TWO_VLAN_INTERFACES, job) == {
            "vlan100": ["irb.100", "vlan.100"],
        }
        settled = migration_pipeline.run_plan_with_models(
            junos, eos, _JUNOS_TWO_VLAN_INTERFACES,
            _profile("juniper_junos/EX4300-48T"), _profile("arista_eos/DCS-7050SX-64"),
            port_rename_map={"vlan.100": None},
        )
        assert _logical_names_shared(junos, eos, _JUNOS_TWO_VLAN_INTERFACES, settled) == {}

    def _engine_that(self, monkeypatch: pytest.MonkeyPatch, change) -> None:
        real = migration_pipeline.run_plan_with_models

        def changed(*args, **kwargs) -> MigrationJob:
            job = real(*args, **kwargs)
            change(job)
            return job

        monkeypatch.setattr(migration_pipeline, "run_plan_with_models", changed)

    def test_the_wrapper_refuses_a_fusion_the_job_does_not_list(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._engine_that(monkeypatch, lambda job: job.fused_ports.clear())
        with pytest.raises(AssertionError, match="the job's fused names are not the output's"):
            run_plan_with_models(
                get_codec("juniper_junos"), get_codec("arista_eos"), _JUNOS_TWO_VLAN_INTERFACES,
                _profile("juniper_junos/EX4300-48T"), _profile("arista_eos/DCS-7050SX-64"),
                expect_fused=True,
            )

    def test_the_wrapper_refuses_a_completed_job_that_lists_names(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def says_completed(job: MigrationJob) -> None:
            job.status = MigrationJobStatus.completed

        self._engine_that(monkeypatch, says_completed)
        with pytest.raises(AssertionError, match="the job leaves names open and is completed"):
            run_plan_with_models(
                get_codec("fortigate_cli"), get_codec("juniper_junos"), _FORTIGATE_LAG_NAMED,
                _profile("fortigate/60F"), _profile("juniper_junos/EX4300-48T"),
            )

    def test_the_wrapper_refuses_a_name_in_both_accounts(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def lists_the_plans(job: MigrationJob) -> None:
            job.unresolved_ports.extend(job.port_mapping_plan.unresolved_ports)

        self._engine_that(monkeypatch, lists_the_plans)
        with pytest.raises(AssertionError, match="names in both accounts"):
            run_plan_with_models(
                get_codec("juniper_junos"), get_codec("arista_eos"), _JUNOS_TWO_VLAN_INTERFACES,
                _profile("juniper_junos/EX4300-48T"), _profile("arista_eos/DCS-7050SX-64"),
                expect_fused=True,
            )

    def test_the_wrapper_refuses_a_drop_nobody_decided(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The engine's account emptied, and the job said
        ``completed``, as it did before: the drop is read from the
        plan's fields and the posted entries, and is no one's."""
        def as_before(job: MigrationJob) -> None:
            job.unresolved_ports.clear()
            job.status, job.error = MigrationJobStatus.completed, None

        self._engine_that(monkeypatch, as_before)
        with pytest.raises(AssertionError, match=r"dropped and nobody decided.*Tunnel0"):
            run_plan_with_models(
                get_codec("cisco_iosxe_cli"), AOSS, _IOS_TUNNEL,
                _profile("cisco_iosxe/C9300-48P"), _profile("aruba_aoss/2930F-24G"),
            )

    def test_the_wrapper_itself_refuses_a_fused_job(self) -> None:
        """If the wrapper returned before its checks, every test in
        this module would still pass.  This one would not."""
        with pytest.raises(AssertionError, match="two names on one target name"):
            run_plan_with_models(
                AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G,
                port_rename_map={"52": "1/A1"},
            )

    def test_the_wrapper_refuses_a_job_whose_output_is_not_what_it_reports(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The whole wrapper, on an engine that reports a move and
        does not make it."""
        real = migration_pipeline.run_plan_with_models

        def reports_and_does_not_move(*args, **kwargs) -> MigrationJob:
            job = real(*args, **kwargs)
            job.rendered = job.rendered.replace("interface Ethernet2\n", "interface core-a\n")
            return job

        monkeypatch.setattr(migration_pipeline, "run_plan_with_models", reports_and_does_not_move)
        with pytest.raises(AssertionError, match="not on the port the job reports"):
            run_plan_with_models(
                get_codec("mikrotik_routeros"), get_codec("arista_eos"), _ROUTEROS_NAMED_ROUTE,
                _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"),
            )


# ---------------------------------------------------------------------------
# A port the operator named, in the places a name is read
# ---------------------------------------------------------------------------

_ROUTEROS_NAMED_MGMT = """/interface ethernet
set [ find default-name=ether1 ] name=oob-mgmt comment="oob"
set [ find default-name=sfp-sfpplus1 ] comment="up"
/ip address
add address=192.0.2.10/24 interface=oob-mgmt
"""

_ROUTEROS_NAMED_LIKE_A_LAG = """/interface ethernet
set [ find default-name=ether1 ] comment="wan"
set [ find default-name=ether2 ] name=bond1 comment="was a bond once"
/ip address
add address=192.0.2.2/30 interface=ether1
add address=10.0.0.1/24 interface=bond1
"""


class TestANamedPortWhereANameIsRead:
    def test_a_named_management_port_is_read_by_what_it_is(self) -> None:
        """The CCR2004's management port, called ``oob-mgmt``, onto a
        switch whose model lists no management port.  The form the
        target gives a management port is worked out from the port's
        factory name -- the label says nothing about what the port is
        -- so an override that names that form, in any case, is the
        ``oobm`` block and is not off-target."""
        mikrotik = get_codec("mikrotik_routeros")
        target = _device("standalone", {"model": "JL260A"})
        job = run_plan_with_models(
            mikrotik, AOSS, _ROUTEROS_NAMED_MGMT, _profile(_CCR2004), target,
        )
        plan = job.port_mapping_plan
        assert plan.labelled_ports == {"oob-mgmt": "ether1"}
        assert plan.unresolved_ports == ["oob-mgmt"]
        assert job.status == MigrationJobStatus.partial
        job = run_plan_with_models(
            mikrotik, AOSS, _ROUTEROS_NAMED_MGMT, _profile(_CCR2004), target,
            port_rename_map={"oob-mgmt": "OOBM"},
        )
        assert job.port_renames["oob-mgmt"] == "oobm"
        assert job.port_mapping_plan.off_target == []
        assert job.status == MigrationJobStatus.completed

    def test_a_name_that_reads_like_a_lag_is_still_the_port(self) -> None:
        """``bond1`` reads as a LAG to the RouterOS codec.  The port
        is a port of the declared device whatever it is called, so it
        counts as used and is paired.  What the output then makes of
        that name is ``TestAPortTheOutputDoesNotLookUp``."""
        mikrotik = get_codec("mikrotik_routeros")
        assert mikrotik.classify_port_name("bond1").kind == "lag"
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED_LIKE_A_LAG, _profile(_CRS310), _profile(_CCR2004),
        )
        plan = job.port_mapping_plan
        assert plan.labelled_ports == {"bond1": "ether2"}
        assert ("bond1", "sfp-sfpplus2") in [(p.source, p.target) for p in plan.used_pairings]
        assert plan.off_inventory == []

    def test_a_port_of_the_source_is_not_a_logical_name_on_a_stray_port(self) -> None:
        """A hardware name the config uses that ends on a port-shaped
        name the target lacks is an off-inventory port, reported as
        that.  The landing list is for LOGICAL names only."""
        job = SimpleNamespace(
            port_renames={"p9": "ge-0/0/9", "DMZ": "ge-0/0/8", "agg": "GE-0/0/1"}, port_drops=[],
        )
        # ``agg`` ended on a port the target HAS (in another case, on a
        # platform where that is the same port): that is the other
        # rule's to deal with, not a landing on a port that is absent.
        junos = get_codec("juniper_junos")
        assert migration_pipeline._unlisted_landings(
            ["p9", "DMZ", "agg"], ["p9"], {}, job, junos, junos, ["ge-0/0/1"], True,
        ) == {"DMZ": "ge-0/0/8"}


# ---------------------------------------------------------------------------
# Every port the mapping placed is found by the hardware it is on
# ---------------------------------------------------------------------------

_EOS_TWO_ROUTED_PORTS = """hostname sw
!
interface Ethernet1
   description wan
   no switchport
   ip address 192.0.2.1/24
!
interface Ethernet2
   description lan
   no switchport
   ip address 10.0.0.1/24
!
end
"""

#: A RouterOS config whose SFP ports are named by an address line and
#: by nothing else: the parser records a factory name only for a port
#: with an ``/interface ethernet`` line, or one called ``etherN``.
_ROUTEROS_PORTS_WITH_NO_ETHERNET_LINE = """/interface ethernet
set [ find default-name=ether1 ] comment="oob"
/ip address
add address=192.0.2.9/24 interface=ether1
add address=10.66.0.1/24 interface=sfp-sfpplus1
add address=10.67.0.1/24 interface=sfp-sfpplus2
/ip route
add dst-address=0.0.0.0/0 gateway=sfp-sfpplus1
"""

_ROUTEROS_AN_UNLISTED_PORT = """/interface ethernet
set [ find default-name=ether1 ] comment="wan"
set [ find default-name=ether9 ] comment="not on a CRS310"
/ip address
add address=192.0.2.2/30 interface=ether1
add address=10.9.0.1/24 interface=ether9
"""

_ROUTEROS_A_NAMED_NINTH_CAGE = """/interface ethernet
set [ find default-name=ether1 ] comment="oob"
set [ find default-name=sfp-sfpplus9 ] name=spare9 comment="ninth"
/ip address
add address=192.0.2.9/24 interface=ether1
add address=10.9.0.1/24 interface=spare9
"""


class TestEveryPlacedPortIsFoundByItsHardware:
    """A RouterOS target finds a port by its factory name, and the
    plan knows which port of the target every paired port is on --
    whatever vendor the config came from, and whether or not the
    source config happened to state a factory name for the port.

    The rule was first applied only between two RouterOS configs, and
    only to an interface the parser had recorded a factory name for.
    Anywhere else an entry that NAMES a port rendered
    ``set [ find name=WAN ]``: a lookup by a name no device has, in a
    job that said ``completed``."""

    def test_a_port_from_another_vendor(self) -> None:
        eos, mikrotik = get_codec("arista_eos"), get_codec("mikrotik_routeros")
        devices = (_profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004))
        job = run_plan_with_models(eos, mikrotik, _EOS_TWO_ROUTED_PORTS, *devices)
        assert _find_lines(job) == [
            'set [ find default-name=sfp-sfpplus1 ] comment="wan" disabled=no',
            'set [ find default-name=sfp-sfpplus2 ] comment="lan" disabled=no',
        ]
        assert job.port_mapping_plan.target_hardware == {}

    def test_a_port_from_another_vendor_that_the_operator_names(self) -> None:
        eos, mikrotik = get_codec("arista_eos"), get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            eos, mikrotik, _EOS_TWO_ROUTED_PORTS,
            _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
            port_rename_map={"Ethernet1": "WAN"},
        )
        plan = job.port_mapping_plan
        assert 'set [ find default-name=sfp-sfpplus1 ] name=WAN comment="wan" disabled=no' in job.rendered
        assert "find name=" not in job.rendered
        assert "add address=192.0.2.1/24 interface=WAN" in job.rendered
        assert plan.target_hardware == {"Ethernet1": "sfp-sfpplus1"}
        assert plan.off_target == []
        assert job.status == MigrationJobStatus.completed

    def test_a_port_the_source_config_states_no_factory_name_for(self) -> None:
        """No line states one for the SFP ports.  The parser gives each
        the name its own is -- a port no line renames keeps the name
        the device gave it (``test_a_factory_name_is_the_devices.py``)
        -- and once read only of ``etherN``, which left these two with
        none."""
        mikrotik = get_codec("mikrotik_routeros")
        tree = mikrotik.parse(_ROUTEROS_PORTS_WITH_NO_ETHERNET_LINE)
        assert {iface.name: iface.default_name for iface in tree.interfaces} == {
            "ether1": "ether1", "sfp-sfpplus1": "sfp-sfpplus1", "sfp-sfpplus2": "sfp-sfpplus2",
        }
        same = _profile(_CCR2004)
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PORTS_WITH_NO_ETHERNET_LINE, same, same,
            port_rename_map={"sfp-sfpplus1": "core-uplink"},
        )
        plan = job.port_mapping_plan
        assert sorted(_find_lines(job)) == [
            'set [ find default-name=ether1 ] comment="oob" disabled=no',
            "set [ find default-name=sfp-sfpplus1 ] name=core-uplink disabled=no",
            "set [ find default-name=sfp-sfpplus2 ] disabled=no",
        ]
        assert "add dst-address=0.0.0.0/0 gateway=core-uplink" in job.rendered
        assert plan.target_hardware == {"sfp-sfpplus1": "sfp-sfpplus1"}
        assert "sfp-sfpplus1" not in plan.unused_target
        assert plan.off_target == []

    def test_it_goes_to_its_pairing_and_what_was_there_gives_way(self) -> None:
        """Onto the CRS310 the first cage is paired with ``ether1``.
        Named, it is still on ``ether1`` -- where the CCR2004's own
        management port, which has no place, would have stayed."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PORTS_WITH_NO_ETHERNET_LINE,
            _profile(_CCR2004), _profile(_CRS310),
            port_rename_map={"sfp-sfpplus1": "core-uplink"},
        )
        plan = job.port_mapping_plan
        assert "set [ find default-name=ether1 ] name=core-uplink disabled=no" in job.rendered
        assert plan.target_hardware == {"sfp-sfpplus1": "ether1"}
        assert plan.displaced == ["ether1"] and job.port_drops == ["ether1"]

    def test_a_port_nobody_placed_stays_on_the_hardware_it_had(self) -> None:
        """``ether9`` is not a port of a CRS310, so nothing pairs it.
        It keeps its own factory name -- it is not handed some other
        port's place -- and is reported as off-inventory."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_AN_UNLISTED_PORT, _profile(_CRS310), _profile(_CCR2004),
        )
        plan = job.port_mapping_plan
        assert sorted(_find_lines(job)) == [
            'set [ find default-name=ether9 ] comment="not on a CRS310" disabled=no',
            'set [ find default-name=sfp-sfpplus1 ] comment="wan" disabled=no',
        ]
        assert plan.off_inventory == ["ether9"] and plan.target_hardware == {}
        assert job.status == MigrationJobStatus.partial

    def test_an_unplaced_port_the_operator_only_names_has_no_place(self) -> None:
        """A CRS310 has no ninth cage.  Named and kept, the port is
        still looked up by ``sfp-sfpplus9``; what the plan reports is
        the target the operator typed, as for any vendor."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik,
            _ROUTEROS_PORTS_WITH_NO_ETHERNET_LINE.replace("sfp-sfpplus2", "sfp-sfpplus9"),
            _profile(_CCR2004), _profile(_CRS310),
            port_rename_map={"sfp-sfpplus9": "spare", "ether1": None},
        )
        plan = job.port_mapping_plan
        assert "set [ find default-name=sfp-sfpplus9 ] name=spare disabled=no" in job.rendered
        assert plan.off_target == ["spare"]
        assert "sfp-sfpplus9" not in plan.target_hardware
        assert plan.source_hardware == {"sfp-sfpplus9": "sfp-sfpplus9"}
        assert any(
            "still looked up by the factory name they had on the SOURCE device" in w
            and "(sfp-sfpplus9 by sfp-sfpplus9)" in w for w in job.warnings
        )

    def test_a_named_port_with_no_place_is_dropped_like_any_other(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_NAMED_NINTH_CAGE, _profile(_CCR2004), _profile(_CRS310),
        )
        plan = job.port_mapping_plan
        assert plan.labelled_ports == {"spare9": "sfp-sfpplus9"}
        assert job.port_drops == ["spare9"]
        assert "spare9" in plan.unresolved_ports and "spare9" not in job.rendered
        assert job.status == MigrationJobStatus.partial

    def test_a_name_and_a_move_onto_one_piece_of_hardware_are_fused(self) -> None:
        """``ether1`` is NAMED and stays on its pairing, ``sfp-sfpplus1``;
        ``ether2`` is MOVED there.  They share no name."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_PLAIN, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether1": "WAN", "ether2": "sfp-sfpplus1"}, expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {"sfp-sfpplus1": ["ether1", "ether2"]}
        assert job.status == MigrationJobStatus.partial

    def test_two_ports_sent_to_one_name_are_listed_once_each(self) -> None:
        """The clash is found by name and, where any port has its
        hardware apart from its name, by hardware as well.  One entry,
        each source once."""
        mikrotik = get_codec("mikrotik_routeros")
        same = _profile(_CCR2004)
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, same, same,
            port_rename_map={"ether1": "sfp-sfpplus5", "core-a": "sfp-sfpplus5"},
            expect_fused=True,
        )
        assert job.port_mapping_plan.fused == {"sfp-sfpplus5": ["ether1", "core-a"]}

    def test_a_name_in_another_case_than_a_port_is_a_name(self) -> None:
        """RouterOS keeps names apart by case: a port the config calls
        ``SFP28-1`` is not the CCR2004's ``sfp28-1``, and keeps its name."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED.replace("core-a", "SFP28-1"),
            _profile(_CCR2004), _profile(_CCR2004),
        )
        assert (
            'set [ find default-name=sfp-sfpplus1 ] name=SFP28-1 comment="core A" disabled=no'
            in job.rendered
        )

    def test_an_aoss_port_only_a_list_names(self) -> None:
        """An AOS-S config has no stanza for a port with no setting of
        its own.  Its parser gives the port a record all the same, so
        a LAG member and a port in a VLAN's list are each found by the
        hardware they were paired with -- under the mapping's name, or
        under one an operator gave.  Without the record the LAG member
        was written into ``slaves=`` under a name nothing defined, and
        the VLAN's port was in no line at all."""
        devices = (_device("standalone", {"model": "JL259A"}), _profile(_CCR2004))
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(AOSS, mikrotik, _AOSS_TRUNK_MEMBERS_WITH_NO_STANZA, *devices)
        assert _find_lines(job) == [
            f"set [ find default-name=sfp-sfpplus{n} ] disabled=no" for n in (1, 2, 3, 4)
        ]
        assert "slaves=sfp-sfpplus1,sfp-sfpplus2" in job.rendered
        job = run_plan_with_models(
            AOSS, mikrotik, _AOSS_TRUNK_MEMBERS_WITH_NO_STANZA, *devices,
            port_rename_map={"1": "up-a", "3": "srv"},
        )
        plan = job.port_mapping_plan
        assert _find_lines(job) == [
            "set [ find default-name=sfp-sfpplus1 ] name=up-a disabled=no",
            "set [ find default-name=sfp-sfpplus2 ] disabled=no",
            "set [ find default-name=sfp-sfpplus3 ] name=srv disabled=no",
            "set [ find default-name=sfp-sfpplus4 ] disabled=no",
        ]
        assert "slaves=up-a,sfp-sfpplus2" in job.rendered
        assert plan.unbound_ports == {} and plan.off_target == []
        assert plan.target_hardware == {"1": "sfp-sfpplus1", "3": "sfp-sfpplus3"}

    def test_it_is_done_before_a_callers_own_transforms_run(self) -> None:
        seen: list[tuple[str, str]] = []

        def look(tree):
            seen.extend((iface.name, iface.default_name) for iface in tree.interfaces)
            return tree

        eos, mikrotik = get_codec("arista_eos"), get_codec("mikrotik_routeros")
        run_plan_with_models(
            eos, mikrotik, _EOS_TWO_ROUTED_PORTS,
            _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
            port_rename_map={"Ethernet1": "WAN"}, transforms=[look],
        )
        assert ("WAN", "sfp-sfpplus1") in seen

    def test_a_target_with_one_name_per_port_gets_no_factory_name(self) -> None:
        """Only a codec that says it finds ports by a factory name is
        given one."""
        assert get_codec("mikrotik_routeros").ports_keep_a_factory_name is True
        assert [
            name for name in list_public_codecs()
            if get_codec(name).ports_keep_a_factory_name
        ] == ["mikrotik_routeros"]
        seen: list[str] = []

        def look(tree):
            seen.extend(iface.default_name for iface in tree.interfaces)
            return tree

        run_plan_with_models(
            get_codec("mikrotik_routeros"), get_codec("arista_eos"), _ROUTEROS_PLAIN,
            _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"), transforms=[look],
        )
        # Untouched: what the RouterOS parser recorded, which no other
        # renderer reads.
        assert seen == ["ether1", "ether2"]


class TestOneFactoryNameOnTwoInterfaces:
    def test_no_pairing_is_made(self) -> None:
        """A port that was renamed, beside a line that still uses its
        old name -- not what a device exports, what a hand-merged file
        has.  Which of the two is the port cannot be told.  Paired
        anyway, both were put on the hardware one of them was paired
        with, and once the stray name was acknowledged the job was
        ``completed`` with two lines looking one port up."""
        mikrotik = get_codec("mikrotik_routeros")
        text = (
            "/interface ethernet\n"
            'set [ find default-name=ether5 ] name=lan5 comment="first"\n'
            "/ip address\n"
            "add address=192.0.2.1/24 interface=lan5\n"
            "add address=198.51.100.1/24 interface=ether5\n"
        )
        for entries in (None, {"ether5": "ether5"}):
            # Not through the wrapper: no pairing is made, so it has
            # nothing to check.
            job = migration_pipeline.run_plan_with_models(
                mikrotik, mikrotik, text, _profile(_CRS310), _profile(_CCR2004),
                port_rename_map=entries,
            )
            assert job.port_mapping_plan.applied is False
            assert job.status == MigrationJobStatus.partial
            assert "more than one interface up by one factory name (ether5)" in job.error


class TestAPortNamedLikeALagInAnotherCase:
    def test_it_is_still_a_port_where_case_tells_names_apart(self) -> None:
        """``ether2`` is called ``BOND1`` and there is a bond ``bond1``:
        two names on RouterOS.  Compared without case the port was
        taken for the LAG, left out of the pairing, and folded onto the
        bond by the shape of its name -- two interfaces' addresses on
        one, ``completed``.

        The renderer writes no Ethernet line for a port whose name
        reads as a bond in either case, and the job says so."""
        mikrotik = get_codec("mikrotik_routeros")
        text = (
            "/interface ethernet\n"
            'set [ find default-name=ether2 ] name=BOND1 comment="in capitals"\n'
            'set [ find default-name=ether7 ] comment="s1"\n'
            'set [ find default-name=ether8 ] comment="s2"\n'
            "/interface bonding\n"
            "add mode=802.3ad name=bond1 slaves=ether7,ether8\n"
            "/ip address\n"
            "add address=192.0.2.1/24 interface=BOND1\n"
            "add address=10.70.0.1/24 interface=bond1\n"
        )
        job = run_plan_with_models(
            mikrotik, mikrotik, text, _profile(_CRS310), _profile(_CCR2004),
        )
        plan = job.port_mapping_plan
        assert plan.unbound_ports == {"BOND1": "sfp-sfpplus2"}
        assert job.status == MigrationJobStatus.partial
        assert ("BOND1", "sfp-sfpplus2") in [(p.source, p.target) for p in plan.used_pairings]
        assert "BOND1" not in job.port_renames
        assert "add address=192.0.2.1/24 interface=BOND1" in job.rendered
        assert "add address=10.70.0.1/24 interface=bond1" in job.rendered
        assert _merged_addresses(mikrotik, mikrotik, text, job) == {}
        assert collect_hardware_port_names(
            mikrotik.parse(text), classify=mikrotik.classify_port_name, fold=True,
        ) == ["ether7", "ether8"]


_FORTIGATE_MGMT_VLAN = """config system interface
    edit "port1"
        set ip 10.1.1.1 255.255.255.0
        set type physical
    next
    edit "port2"
        set ip 10.2.2.1 255.255.255.0
        set type physical
    next
    edit "MGMT"
        set ip 10.90.0.1 255.255.255.0
        set interface "internal"
        set vlanid 90
    next
end
"""


class TestAManagementShapedLanding:
    """``MGMT`` is what operators call a management VLAN, and the
    FortiGate codec reads the name as the management PORT.  It was
    written onto ``em1`` of a switch whose management port is ``me0``,
    and into the ``oobm`` block of a switch with no such port, in jobs
    that said ``completed``: the rule for a logical name on a port the
    target lacks counted physical ports only, and asked only the
    target's classifier -- which does not read ``oobm`` back as
    anything.  The config states it as a VLAN interface, and it is one
    now; the check is asked of the run it was made for."""

    @pytest.mark.parametrize(
        ("codec", "profile"),
        [
            ("juniper_junos", "juniper_junos/EX4300-48T"),
            ("arista_eos", "arista_eos/DCS-7050SX-64"),
        ],
    )
    def test_a_vlan_interface_is_no_management_port(self, codec: str, profile: str) -> None:
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec(codec), _FORTIGATE_MGMT_VLAN,
            _profile("fortigate/100E"), _profile(profile), free_text=("MGMT",),
        )
        plan = job.port_mapping_plan
        assert plan.displaced == [] and plan.landed_off_target == {}
        assert "MGMT" not in job.port_renames and "MGMT" not in job.port_drops
        assert job.untranslated_ports == ["MGMT"] and "10.90.0.1" in job.rendered
        assert job.status == MigrationJobStatus.partial

    def test_onto_a_port_the_target_codec_reads_as_management(self) -> None:
        profile = "juniper_junos/EX4300-48T"
        assert "em1" not in _profile(profile).names()
        assert _landings("juniper_junos", profile, "MGMT", "em1") == {"MGMT": "em1"}

    def test_into_a_form_the_target_codec_does_not_read_back(self) -> None:
        """The source codec reads ``MGMT`` as a port; a loopback's name
        in the same place is no landing."""
        assert AOSS.classify_port_name("oobm").kind == "unknown"
        profile = "arista_eos/DCS-7050SX-64"        # any with no ``oobm``
        assert _landings("aruba_aoss", profile, "MGMT", "oobm") == {"MGMT": "oobm"}
        assert _landings("aruba_aoss", profile, "loop-a", "oobm") == {}

    def test_where_the_target_has_that_port_it_is_displaced_instead(self) -> None:
        """An Arista 7050SX has a ``Management1``, which is what the
        config calls its VLAN interface.  A comment line of the output
        says what it held, its VLAN and parent with its address."""
        eos = _profile("arista_eos/DCS-7050SX-64")
        job = run_plan_with_models(
            get_codec("fortigate_cli"), get_codec("arista_eos"),
            _FORTIGATE_MGMT_VLAN.replace("MGMT", "Management1"),
            _profile("fortigate/100E"), eos, free_text=("Management1",),
        )
        plan = job.port_mapping_plan
        assert "Management1" in eos.names()
        assert plan.displaced == ["Management1"] and plan.landed_off_target == {}
        assert job.port_drops == ["Management1"]
        (said,) = [line for line in job.rendered.splitlines() if "10.90.0.1" in line]
        assert said.startswith("! VLAN interface Management1 -- review: left out: ")
        assert "it holds address 10.90.0.1/24; VLAN 90; on internal; " in said

    def test_between_two_fortigates_neither(self) -> None:
        """The name is not read at all, and ``MGMT`` stays the VLAN
        interface it is.  It was read as the management port, given
        the ``mgmt`` of the 100E, and dropped for taking it."""
        fortigate = get_codec("fortigate_cli")
        same = _profile("fortigate/100E")
        job = run_plan_with_models(fortigate, fortigate, _FORTIGATE_MGMT_VLAN, same, same)
        plan = job.port_mapping_plan
        assert plan.displaced == [] and plan.landed_off_target == {}
        assert job.port_drops == [] and 'edit "MGMT"' in job.rendered
        assert _partial_for_its_parent_alone(job, "MGMT"), (job.status, job.warnings)

    def test_each_kind_of_port_counts_and_case_is_the_targets(self) -> None:
        junos, fortigate = get_codec("juniper_junos"), get_codec("fortigate_cli")
        eos = get_codec("arista_eos")
        job = SimpleNamespace(
            port_renames={"a": "ge-0/0/9", "b": "me0", "d": "ae3", "e": "DMZ", "f": "Ethernet49/1"},
            port_drops=[],
        )
        assert migration_pipeline._unlisted_landings(
            ["a", "b", "d"], [], {}, job, junos, junos, ["ge-0/0/1"], True,
        ) == {"a": "ge-0/0/9", "b": "me0"}
        # A lane of a broken-out cage is a port too.
        assert eos.classify_port_name("Ethernet49/1").kind == "breakout"
        assert migration_pipeline._unlisted_landings(
            ["f"], [], {}, job, eos, eos, ["Ethernet1"], True,
        ) == {"f": "Ethernet49/1"}
        # ``DMZ`` beside a port ``dmz``: the same port where case does
        # not count, a port the device lacks where it does.
        for fold, expected in ((True, {}), (False, {"e": "DMZ"})):
            assert migration_pipeline._unlisted_landings(
                ["e"], [], {}, job, fortigate, fortigate, ["dmz"], fold,
            ) == expected


class TestMoreNextHops:
    def test_a_port_the_config_names_only_as_a_next_hop(self) -> None:
        """``ether1`` and ``sfp-sfpplus1`` are ports of the declared
        CRS310 that this config has no interface record for.  A
        ``gateway=`` that is one interface's name is the route's
        interface, which the translator rewrites: each route goes where
        the pairing sent its port.  (Read as a gateway, up to 0.7.7, the
        routes were left on the CRS310's names and held the job.)  Given
        an operator's name, the port is looked up by no line of the
        output, and that holds the job instead."""
        mikrotik = get_codec("mikrotik_routeros")
        text = (
            "/interface ethernet\n"
            'set [ find default-name=ether2 ] comment="lan"\n'
            "/ip address\n"
            "add address=198.51.100.1/24 interface=ether2\n"
            "/ip route\n"
            "add dst-address=0.0.0.0/0 gateway=ether1\n"
            "add dst-address=10.9.0.0/16 gateway=sfp-sfpplus1\n"
            "add dst-address=10.8.0.0/16 gateway=192.0.2.1\n"
        )
        job = run_plan_with_models(
            mikrotik, mikrotik, text, _profile(_CRS310), _profile(_CCR2004),
        )
        assert job.port_mapping_plan.stale_next_hops == []
        assert job.port_renames["ether1"] == "sfp-sfpplus1"
        assert job.port_renames["sfp-sfpplus1"] == "sfp28-1"
        assert "add dst-address=0.0.0.0/0 gateway=sfp-sfpplus1" in job.rendered
        assert "add dst-address=10.9.0.0/16 gateway=sfp28-1" in job.rendered
        assert job.status == MigrationJobStatus.completed
        named = run_plan_with_models(
            mikrotik, mikrotik, text, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether1": "WAN"},
        )
        assert "add dst-address=0.0.0.0/0 gateway=WAN" in named.rendered
        assert named.port_mapping_plan.unbound_ports == {"ether1": "sfp-sfpplus1"}
        assert named.status == MigrationJobStatus.partial
        same = _profile(_CRS310)
        job = run_plan_with_models(mikrotik, mikrotik, text, same, same)
        assert job.port_mapping_plan.stale_next_hops == []
        assert job.status == MigrationJobStatus.completed

    def test_a_list_whose_two_ports_change_places(self) -> None:
        """Each route goes with its own port: the two change places
        and the destination keeps both."""
        mikrotik = get_codec("mikrotik_routeros")
        same = _profile(_CRS310)
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_HOP_FORMS, same, same,
            port_rename_map={"ether1": "ether2", "ether2": "ether1"},
        )
        routes = [line for line in job.rendered.splitlines() if "dst-address=0.0.0.0/0" in line]
        assert routes == [
            "add dst-address=0.0.0.0/0 gateway=ether2",
            "add dst-address=0.0.0.0/0 gateway=ether1",
        ]
        assert job.port_mapping_plan.stale_next_hops == []
        assert job.status == MigrationJobStatus.completed

    def test_units_in_a_list(self) -> None:
        tree = _tree(
            interfaces=[{"name": "a"}, {"name": "b"}],
            static_routes=[{"destination": "10.0.0.0/8", "gateway": "a.0,b.0"}],
        )
        job = SimpleNamespace(port_renames={"a": "c"}, port_drops=[])
        assert migration_pipeline._stale_next_hops(tree, job, True, {}) == ["10.0.0.0/8"]
        job = SimpleNamespace(port_renames={}, port_drops=[])
        assert migration_pipeline._stale_next_hops(tree, job, True, {}) == []

    def test_they_are_read_from_the_run_that_was_kept(self) -> None:
        """From the CCR2004 side its management ``ether1`` is displaced
        by the cage paired onto ``ether1``, so there are two runs.  In
        the first ``ether1`` keeps its name; in the second it is
        dropped, and the route of the list through it goes with it.
        The route through the cage follows it, and nothing is stale."""
        mikrotik = get_codec("mikrotik_routeros")
        text = _ROUTEROS.replace(
            "/ip address",
            "/ip address\nadd address=10.2.0.1/30 interface=sfp-sfpplus2",
        ) + "/ip route\nadd dst-address=0.0.0.0/0 gateway=ether1,sfp-sfpplus2\n"
        job = run_plan_with_models(
            mikrotik, mikrotik, text, _profile(_CCR2004), _profile(_CRS310),
        )
        plan = job.port_mapping_plan
        assert plan.displaced == ["ether1"]
        assert plan.lost_routes == ["0.0.0.0/0"]
        assert plan.stale_next_hops == []
        routes = [line for line in job.rendered.splitlines() if "dst-address=" in line]
        assert routes == ["add dst-address=0.0.0.0/0 gateway=ether2"]
        assert "need a decision" in job.error

    def test_a_followed_unit_hop_is_not_stale(self) -> None:
        junos = get_codec("juniper_junos")
        job = run_plan_with_models(
            junos, junos, _JUNOS_NEXT_HOP.replace("et-0/0/24", "xe-0/0/3"),
            _profile("juniper_junos/QFX5120-48Y"), _profile("juniper_junos/QFX5120-48Y"),
            port_rename_map={"xe-0/0/3": "xe-0/0/7"},
        )
        assert "next-hop xe-0/0/7.0" in job.rendered
        assert job.port_mapping_plan.stale_next_hops == []
        assert job.status == MigrationJobStatus.completed


class TestALandingAfterADisplacement:
    def test_it_is_read_from_the_run_that_was_kept(self, monkeypatch) -> None:
        """A loopback called ``ge-0/0/9``, a port of the target: it is
        displaced, which costs a second run.

        The list is empty from either run, so which one was read is
        told from what the reader was handed -- once, and the job
        whose drops name the loopback."""
        handed: list[list[str]] = []
        real = migration_pipeline._unlisted_landings

        def spy(every, used, merged, job, *rest):
            handed.append(list(job.port_drops))
            return real(every, used, merged, job, *rest)

        monkeypatch.setattr(migration_pipeline, "_unlisted_landings", spy)
        fortigate = get_codec("fortigate_cli")
        text = _FORTIGATE_MGMT_VLAN.replace(
            "end\n",
            '    edit "ge-0/0/9"\n        set ip 10.255.1.1 255.255.255.0\n'
            "        set type loopback\n    next\nend\n",
        )
        target = _profile("juniper_junos/EX4300-48T")
        job = run_plan_with_models(
            fortigate, get_codec("juniper_junos"), text, _profile("fortigate/100E"), target,
            free_text=("MGMT", "ge-0/0/9"),
        )
        plan = job.port_mapping_plan
        assert "ge-0/0/9" in target.names()
        assert plan.displaced == ["ge-0/0/9"] and plan.landed_off_target == {}
        assert "ge-0/0/9" in job.port_drops and handed == [job.port_drops]


class TestWhoKeepsANameNobodyDecided:
    def test_a_port_of_the_declared_source_under_the_configs_name(self) -> None:
        """The keeper of a clash nobody decided is a port of the
        declared source -- which the config may know by a name of its
        own."""
        job = SimpleNamespace(port_renames={"stray": "x1", "core-a": "x1"}, port_drops=[])
        arguments = (["stray", "core-a"], ["stray", "core-a"], {}, job, ["t1"])
        assert migration_pipeline._undecided_clashes(*arguments, source_names=["core-a"]) == ["stray"]
        assert migration_pipeline._undecided_clashes(*arguments, source_names=["ether2"]) == ["core-a"]


# ---------------------------------------------------------------------------
# The wrapper applies every one of its checks
# ---------------------------------------------------------------------------


_EOS_A_LAG_AND_A_THIRTEENTH_PORT = """hostname sw
!
interface Port-Channel1
   no switchport
   ip address 10.50.0.1/24
!
interface Ethernet1
   no switchport
   ip address 192.0.2.1/24
!
interface Ethernet13
   no switchport
   ip address 10.0.13.1/24
!
end
"""

_ROUTEROS_A_NAMED_NINTH_PORT = """/interface ethernet
set [ find default-name=sfp-sfpplus1 ] comment="wan"
set [ find default-name=sfp-sfpplus9 ] name=core-z comment="far"
/ip address
add address=192.0.2.2/30 interface=sfp-sfpplus1
add address=10.0.0.1/24 interface=core-z
"""

_ROUTEROS_A_PORT_NAMED_LIKE_ANOTHERS_FACTORY_NAME = """/interface ethernet
set [ find default-name=ether1 ] name=core-a
set [ find default-name=ether2 ] name=ether1
/ip address
add address=10.0.1.1/24 interface=core-a
add address=10.0.2.1/24 interface=ether1
"""


class TestWhatTheBinderLeavesAlone:
    """The binder sets a factory name on a port the mapping can
    account for, and on nothing else."""

    def test_a_port_from_another_vendor_that_nobody_placed(self) -> None:
        """The thirteenth port of an Arista switch has no place on a
        twelve-port router, and the operator keeps it under a name.
        It had no hardware this target knows: the name it had on the
        source device is not given to it as one, and the entry is
        reported as a name the target does not list."""
        job = run_plan_with_models(
            get_codec("arista_eos"), get_codec("mikrotik_routeros"),
            _EOS_A_LAG_AND_A_THIRTEENTH_PORT,
            _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
            port_rename_map={"Ethernet13": "spare"},
        )
        plan = job.port_mapping_plan
        assert "default-name=Ethernet13" not in job.rendered
        assert "set [ find name=spare ]" in job.rendered
        assert (plan.target_hardware, plan.source_hardware) == ({}, {})
        assert plan.off_target == ["spare"]
        # The operator's own decision about a port with no place:
        # reported in a line, and not a reason to hold the job.
        assert plan.unbound_ports == {}
        assert job.status == MigrationJobStatus.completed
        (line,) = [w for w in plan.warnings if "were kept under a name" in w]
        assert "(Ethernet13 as spare)" in line

    def test_a_named_port_nobody_placed_stays_on_the_hardware_it_had(self) -> None:
        """Between two RouterOS configs, a port the config calls
        ``core-z`` is the ninth SFP+ port, and the target has eight
        access ports.  Kept under a name, it is still looked up by its
        own factory name -- not by the name the config gave it -- and
        the plan says the target has no such port."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_NAMED_NINTH_PORT,
            _profile(_CCR2004), _profile(_CRS310),
            port_rename_map={"core-z": "far-end"},
        )
        plan = job.port_mapping_plan
        assert plan.labelled_ports == {"core-z": "sfp-sfpplus9"}
        assert 'set [ find default-name=sfp-sfpplus9 ] name=far-end comment="far"' in job.rendered
        assert plan.source_hardware == {"core-z": "sfp-sfpplus9"}
        assert plan.target_hardware == {}
        assert plan.off_target == ["far-end"]
        # Said once, as a port still on its source hardware -- not a
        # second time as a port looked up by a name.
        assert not [w for w in plan.warnings if "were kept under a name" in w]

    def test_a_logical_interface_an_operator_puts_on_a_port_is_not_a_port(self) -> None:
        """A LAG's address sent onto ``sfp-sfpplus5`` is an address on
        that port, which the device has.  The LAG is no port of the
        declared source, so the binder gives it no hardware -- and the
        read-back does not then report it as a port no line finds."""
        job = run_plan_with_models(
            get_codec("arista_eos"), get_codec("mikrotik_routeros"),
            _EOS_A_LAG_AND_A_THIRTEENTH_PORT,
            _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
            port_rename_map={"Port-Channel1": "sfp-sfpplus5", "Ethernet13": None},
        )
        plan = job.port_mapping_plan
        assert "add address=10.50.0.1/24 interface=sfp-sfpplus5" in job.rendered
        assert plan.unbound_ports == {}
        assert plan.is_clean and job.status == MigrationJobStatus.completed

    def test_an_entry_keyed_by_a_name_the_config_uses_is_for_that_port(self) -> None:
        """The config calls one port ``ether1`` -- and ``ether1`` is
        also the FACTORY name of another port, which the config calls
        ``core-a``.  An entry keyed ``ether1`` is for the port the
        config calls that; it is not re-keyed to the other."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_PORT_NAMED_LIKE_ANOTHERS_FACTORY_NAME,
            _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether1": None},
        )
        assert job.port_mapping_plan.labelled_ports == {"core-a": "ether1", "ether1": "ether2"}
        assert job.port_drops == ["ether1"]
        assert "10.0.2.1" not in job.rendered
        assert "10.0.1.1" in job.rendered


class TestTheBinderRecordsOneRun:
    def test_what_a_run_recorded_does_not_outlive_it(self) -> None:
        """The translation can run twice (a displaced name is dropped
        and the run repeated).  What the binder recorded for the run
        that was thrown away says nothing about the one that is kept:
        a port that is gone from the second tree is gone from the
        record."""
        source = _profile(_CRS310)
        target = _profile(_CCR2004)
        plan = plan_port_mapping(source, target, ["ether1", "ether2"])
        hardware: dict[str, str] = {}
        sent: dict[str, str | None] = {"ether1": "WAN", "ether2": "LAN"}
        bind = migration_pipeline._hardware_binder(
            plan, {}, source.names(), sent, target.names(), False, False, hardware,
        )
        bind(CanonicalIntent.model_validate({"interfaces": [{"name": "WAN"}, {"name": "LAN"}]}))
        assert hardware == {"ether1": "sfp-sfpplus1", "ether2": "sfp-sfpplus2"}
        sent["ether2"] = None
        bind(CanonicalIntent.model_validate({"interfaces": [{"name": "WAN"}]}))
        assert hardware == {"ether1": "sfp-sfpplus1"}


class TestAPortTheOutputDoesNotLookUp:
    """The RouterOS renderer goes by the shape of an interface's name
    as well as by its type: one that reads as a VLAN, a bridge or a
    LAG gets no Ethernet line, whatever factory name it carries --
    with or without devices declared.  The mapping does not re-derive
    that rule.  It reads the finished output back with the target's
    own parser and says which ports it did not find by their
    hardware; the job is ``partial`` until each has another name."""

    def test_a_port_the_config_names_like_a_lag(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED_LIKE_A_LAG, _profile(_CRS310), _profile(_CCR2004),
        )
        plan = job.port_mapping_plan
        assert "sfp-sfpplus2" not in job.rendered
        assert plan.unbound_ports == {"bond1": "sfp-sfpplus2"}
        assert plan.target_hardware == {} and plan.source_hardware == {}
        assert "sfp-sfpplus2" in plan.unused_target
        assert not plan.is_clean and job.status == MigrationJobStatus.partial
        assert job.error == (
            "Port mapping is incomplete: 1 port(s) are not looked up by their "
            "hardware in the output; give each a port of the target, or - where the "
            "config has an interface for it - another name."
        )
        (line,) = [w for w in plan.warnings if "not looked up by their hardware" in w]
        assert "(bond1 on sfp-sfpplus2)" in line

    def test_another_name_puts_it_on_its_hardware(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED_LIKE_A_LAG, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"bond1": "uplink-a"},
        )
        plan = job.port_mapping_plan
        assert "set [ find default-name=sfp-sfpplus2 ] name=uplink-a" in job.rendered
        assert plan.unbound_ports == {}
        assert plan.target_hardware == {"bond1": "sfp-sfpplus2"}
        assert plan.is_clean and job.status == MigrationJobStatus.completed

    @pytest.mark.parametrize("name", ["bridge-uplink", "vlan-trunk", "po1"])
    def test_a_name_an_operator_gives_a_port_from_another_vendor(self, name: str) -> None:
        """The entry is taken as a NAME (it is no port of the target),
        and the name is one the renderer writes no Ethernet line for.
        Nothing then says the port is on its paired hardware."""
        job = run_plan_with_models(
            get_codec("arista_eos"), get_codec("mikrotik_routeros"), _EOS_TWO_ROUTED_PORTS,
            _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
            port_rename_map={"Ethernet1": name},
        )
        plan = job.port_mapping_plan
        assert "sfp-sfpplus1" not in job.rendered
        assert plan.unbound_ports == {"Ethernet1": "sfp-sfpplus1"}
        assert plan.target_hardware == {}
        # Said once, in the line for a port no line finds -- not a
        # second time as a target the model does not list.
        assert plan.off_target == []
        assert not [w for w in plan.warnings if "taken as NAMES" in w]
        assert job.status == MigrationJobStatus.partial

    def test_output_that_cannot_be_read_back_confirms_no_port(self) -> None:
        class Unreadable:
            def parse(self, _text: str) -> None:
                raise ValueError("not a config")

        job = SimpleNamespace(rendered="x", port_renames={}, port_drops=[])
        assert migration_pipeline._unbound_hardware(
            Unreadable(), job, {"a": "ether1", "b": "ether2"}, {"c": "ether3"}, ["a", "b", "c"],
        ) == (["a", "b", "c"], False)

    def test_a_job_whose_output_cannot_be_read_back_says_so(self, monkeypatch) -> None:
        """Every placed port is then unconfirmed, the job is not a
        success, and a line of its own says why -- "give the port
        another name" would be the wrong advice."""
        eos, mikrotik = get_codec("arista_eos"), get_codec("mikrotik_routeros")

        def unreadable(_text: str) -> None:
            raise ValueError("not a config")

        monkeypatch.setattr(mikrotik, "parse", unreadable)
        # Not through the wrapper: it reads the output back with the
        # same parser.
        job = migration_pipeline.run_plan_with_models(
            eos, mikrotik, _EOS_TWO_ROUTED_PORTS,
            _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
        )
        assert job.port_mapping_plan.unbound_ports == {
            "Ethernet1": "sfp-sfpplus1", "Ethernet2": "sfp-sfpplus2",
        }
        assert job.status == MigrationJobStatus.partial
        said = [w for w in job.warnings if "could not be read back" in w]
        (line,) = [w for w in said if w.startswith("port mapping: ")]
        assert line.endswith("every port is listed for that reason, whatever its name")
        # On the plan too, for a client that reads only the plan.
        assert line in job.port_mapping_plan.warnings
        # The look for two interfaces on one name read nothing either,
        # and says so on a line of its own: what it did not look at.
        (names,) = [w for w in said if w != line]
        assert names.startswith("port names: ")
        assert names.endswith("for the addresses of two interfaces")

    def test_with_no_port_to_confirm_nothing_is_read(self) -> None:
        assert migration_pipeline._unbound_hardware(None, None, {}, {}, []) == ([], True)

    def test_a_port_is_confirmed_by_its_own_line_and_by_nothing_else(self) -> None:
        """``a`` has a line under its name.  ``b`` has none.  ``c`` is
        named in an address and looked up by nothing.  ``d`` and ``e``
        were both meant for one port: the only line that looks it up is
        under the name ``e`` ended on, so it is ``e``'s line and says
        nothing for ``d``."""
        mikrotik = get_codec("mikrotik_routeros")
        job = SimpleNamespace(
            rendered=_OUTPUT_WITH_TWO_LINES_AND_TWO_LOOSE_ADDRESSES,
            port_renames={"a": "WAN", "c": "LAN", "d": "bridge-a", "e": "sfp-sfpplus3"},
            port_drops=[],
        )
        hardware = {
            "a": "sfp-sfpplus1", "b": "sfp-sfpplus2", "c": "LAN",
            "d": "sfp-sfpplus3", "e": "sfp-sfpplus3",
        }
        assert migration_pipeline._unbound_hardware(
            mikrotik, job, hardware, {}, list(hardware),
        ) == (["b", "c", "d"], True)

    def test_a_line_under_the_ports_name_must_look_up_the_ports_hardware(self) -> None:
        """``f`` was meant for ``sfp-sfpplus4`` and is called ``OTHER``.
        There is a line under ``OTHER`` -- and it looks up another
        piece of hardware.  That is not this port's line."""
        job = SimpleNamespace(
            rendered=_OUTPUT_WITH_A_LINE_FOR_OTHER_HARDWARE,
            port_renames={"f": "OTHER", "g": "SAME"}, port_drops=[],
        )
        hardware = {"f": "sfp-sfpplus4", "g": "sfp-sfpplus5"}
        assert migration_pipeline._unbound_hardware(
            get_codec("mikrotik_routeros"), job, hardware, {}, list(hardware),
        ) == (["f"], True)

    def test_a_factory_name_the_parser_made_up_is_not_a_line(self) -> None:
        """Two ports sent to one name share its line -- if there is
        one.  The RouterOS parser gives an interface it first meets in
        an address, under a name like ``ether1.10``, that NAME as its
        factory name; no Ethernet line was read.  Neither port is
        found by its hardware, and both are said."""
        job = SimpleNamespace(
            rendered=_OUTPUT_WITH_TWO_ADDRESSES_ON_ONE_NAME,
            port_renames={"a": "ether1.10", "b": "ether1.10"}, port_drops=[],
        )
        hardware = {"a": "sfp-sfpplus1", "b": "sfp-sfpplus2"}
        assert migration_pipeline._unbound_hardware(
            get_codec("mikrotik_routeros"), job, hardware, {}, list(hardware),
        ) == (["a", "b"], True)

    def test_a_name_the_parser_does_not_give_back_whole_is_still_a_use(self) -> None:
        """The parser cuts a member list at a comma, and a next hop
        at ``@`` and ``%`` as well; a list is a string where a name in
        it holds white space, and is read whole.  A port with no
        interface under such a name is judged by the parts that are
        read.  ``up@link`` is a gateway ``up`` resolved in the routing
        table ``link``, a route the parser leaves out: no part of the
        name is read back, and it is not caught -- a limit the
        documents state, which the oracle of these tests looks past."""
        job = SimpleNamespace(rendered=_OUTPUT_THAT_REFERS_TO_ODD_NAMES, port_drops=[], port_renames={
            "1": "my port", "3": "a,b", "5": "up@link", "7": "to core", "9": "a%b", "11": "not used",
            "13": ",x",
        })
        expected = {name: f"sfp-sfpplus{name}" for name in ("1", "3", "5", "7", "9", "11", "13")}
        # ``,x`` is cut to nothing and ``x``, neither of which the
        # output uses.  The route with no next hop puts an empty name
        # among those it uses, and that is not a use of this one.
        assert migration_pipeline._unbound_hardware(
            get_codec("mikrotik_routeros"), job, {}, expected, list(expected),
        ) == (["1", "3", "7", "9"], True)

    def test_a_logical_name_on_the_ports_hardware_does_not_vouch_either(self) -> None:
        """The name that ended on the port's hardware need not be a
        port: a VLAN interface an operator called ``ether3`` is read
        back as looked up by ``ether3`` all the same."""
        mikrotik = get_codec("mikrotik_routeros")
        job = SimpleNamespace(
            rendered=_OUTPUT_WITH_AN_ADDRESS_ON_ETHER3,
            port_renames={"p": "vlan-trunk", "Vlan10": "ether3"}, port_drops=[],
        )
        assert migration_pipeline._unbound_hardware(
            mikrotik, job, {"p": "ether3"}, {}, ["p", "Vlan10"],
        ) == (["p"], True)

    def test_two_names_on_one_name_share_its_line(self) -> None:
        """The parser keeps one interface per name, and so one of the
        two lines.  A line under the shared name counts for each: the
        job is not a success either way (two names on one), and saying
        the second port has no line would be false."""
        mikrotik = get_codec("mikrotik_routeros")
        job = SimpleNamespace(
            rendered=_OUTPUT_WITH_TWO_PORTS_UNDER_ONE_NAME,
            port_renames={"a": "WAN", "b": "WAN"}, port_drops=[],
        )
        assert migration_pipeline._unbound_hardware(
            mikrotik, job, {"a": "sfp-sfpplus1", "b": "sfp-sfpplus2"}, {}, ["a", "b"],
        ) == ([], True)

    def test_a_line_under_a_name_the_parser_reads_otherwise_still_counts(self) -> None:
        """A name with a line break in it reads back as something
        else.  The line is there, and no other name of the job ended
        on what it reads as."""
        mikrotik = get_codec("mikrotik_routeros")
        job = SimpleNamespace(
            rendered=_OUTPUT_WITH_TWO_LINES_AND_TWO_LOOSE_ADDRESSES,
            port_renames={"a": "W" + chr(10) + "AN"}, port_drops=[],
        )
        assert migration_pipeline._unbound_hardware(
            mikrotik, job, {"a": "sfp-sfpplus1"}, {}, ["a"],
        ) == ([], True)

    def test_a_port_with_no_interface_counts_where_the_output_uses_its_name(self) -> None:
        """A LAG member, a next hop, a next hop after an address -- and
        a name the output never uses, which is harmless."""
        mikrotik = get_codec("mikrotik_routeros")
        job = SimpleNamespace(
            rendered=_OUTPUT_THAT_REFERS_TO_THREE_NAMES,
            port_renames={"1": "up-a", "3": "wan-b", "5": "wan-c", "7": "srv"}, port_drops=[],
        )
        expected = {
            "1": "sfp-sfpplus1", "3": "sfp-sfpplus3", "5": "sfp-sfpplus5", "7": "sfp-sfpplus7",
        }
        assert migration_pipeline._unbound_hardware(
            mikrotik, job, {}, expected, list(expected),
        ) == (["1", "3", "5"], True)


_OUTPUT_WITH_TWO_LINES_AND_TWO_LOOSE_ADDRESSES = """/interface ethernet
set [ find default-name=sfp-sfpplus1 ] name=WAN
set [ find default-name=sfp-sfpplus3 ] comment="e"
/ip address
add address=10.0.0.1/24 interface=LAN
add address=10.0.1.1/24 interface=bridge-a
"""

_OUTPUT_WITH_AN_ADDRESS_ON_ETHER3 = """/ip address
add address=10.10.0.1/24 interface=ether3
add address=192.0.2.1/24 interface=vlan-trunk
"""

_OUTPUT_WITH_TWO_PORTS_UNDER_ONE_NAME = """/interface ethernet
set [ find default-name=sfp-sfpplus1 ] name=WAN comment="wan"
set [ find default-name=sfp-sfpplus2 ] name=WAN comment="lan"
/ip address
add address=192.0.2.2/30 interface=WAN
add address=10.0.0.1/24 interface=WAN
"""

_OUTPUT_THAT_REFERS_TO_THREE_NAMES = """/interface bonding
add mode=802.3ad name=bond1 slaves=up-a,sfp-sfpplus2
/ip route
add dst-address=10.9.0.0/16 gateway=wan-b
add dst-address=10.5.0.0/16 gateway=10.0.5.2%wan-c
"""

_ROUTEROS_TWO_PORTS = """/interface ethernet
set [ find default-name=ether1 ] comment="wan"
set [ find default-name=ether2 ] comment="lan"
/ip address
add address=192.0.2.2/30 interface=ether1
add address=10.0.0.1/24 interface=ether2
"""

#: Two VLAN interfaces on ports: ``gn-mgmt``, a name of the
#: operator's, and ``ether1.55``, named after its port.
_ROUTEROS_SUB_INTERFACES = """/interface ethernet
set [ find default-name=ether1 ] comment="up"
set [ find default-name=ether3 ] comment="mgmt port"
/interface vlan
add interface=ether3 name=gn-mgmt vlan-id=84
add interface=ether1 name=ether1.55 vlan-id=55
/ip address
add address=10.1.0.1/24 interface=ether1
add address=10.99.99.1/24 interface=gn-mgmt
add address=10.55.0.1/24 interface=ether1.55
"""

_EOS_TWO_PORTS_AND_AN_SVI = """hostname sw
!
vlan 10
!
interface Vlan10
   ip address 10.10.0.1/24
!
interface Ethernet3
   no switchport
   ip address 192.0.2.1/24
!
interface Ethernet4
   no switchport
   ip address 10.0.4.1/24
!
end
"""

#: An AOS-S config with no ``interface`` stanza: two ports are
#: members of a LAG, two are in a VLAN's list.  The parser gives each
#: of the four a record.
_AOSS_TRUNK_MEMBERS_WITH_NO_STANZA = """; JL259A Configuration Editor; Created on release #WC.16.11.0003
hostname "sw"
trunk 1-2 trk1 lacp
vlan 1
   name "DEFAULT_VLAN"
   untagged 3-4
   ip address 10.0.0.2 255.255.255.0
   exit
"""

#: An OPNsense lagg.  Its members are NICs assigned to nothing: the
#: config has an interface for ``lagg0`` and none for ``igb0`` or
#: ``igb1``, and the parser makes no record for them.
_OPNSENSE_LAGG = """<?xml version="1.0"?>
<opnsense>
  <system>
    <hostname>fw</hostname>
  </system>
  <interfaces>
    <lan>
      <if>lagg0</if>
      <enable>1</enable>
      <ipaddr>10.0.0.2</ipaddr>
      <subnet>24</subnet>
    </lan>
  </interfaces>
  <laggs>
    <lagg>
      <members>igb0,igb1</members>
      <laggif>lagg0</laggif>
      <proto>lacp</proto>
    </lagg>
  </laggs>
</opnsense>
"""

_PROTECTLI = "opnsense/Protectli-FW4B-IGB"


class _NoRecordForALaggMember(type(get_codec("opnsense"))):
    """The OPNsense parser as it was until a lagg's member was given
    a record: no interface for a member, which OPNsense assigns to no
    zone.  No parser of the product leaves a member a LAG lists with
    no record now (``test_vlan_members_reach_the_output.py``); what a
    job says of one stays checked, with this."""

    def parse(self, text, *args, **kwargs):
        tree = super().parse(text, *args, **kwargs)
        tree.interfaces = [i for i in tree.interfaces if i.lag_member_of is None]
        return tree


#: :data:`_OPNSENSE_LAGG`'s members with no record.
_LAGG_AS_IT_WAS = _NoRecordForALaggMember()

#: A VRRP group that tracks a port the config has no stanza for.
_IOS_TRACKS_A_PORT_WITH_NO_STANZA = """hostname sw
!
track 1 interface GigabitEthernet1/0/3 line-protocol
!
interface GigabitEthernet1/0/1
 no switchport
 ip address 10.10.0.2 255.255.255.0
 vrrp 20 ip 10.10.0.1
 vrrp 20 track 1 decrement 20
!
end
"""

_IOS_ROUTES_BY_PORTS_WITH_NO_STANZA = """hostname r1
!
interface GigabitEthernet1/0/1
 no switchport
 ip address 192.0.2.1 255.255.255.0
!
ip route 10.9.0.0 255.255.0.0 GigabitEthernet1/0/3
ip route 10.5.0.0 255.255.0.0 GigabitEthernet1/0/5 10.0.5.2
!
end
"""

_UNBOUND_SENTENCE = (
    "port(s) are not looked up by their hardware in the output; give each a "
    "port of the target, or - where the config has an interface for it - another name."
)

_OUTPUT_WITH_A_LINE_FOR_OTHER_HARDWARE = """/interface ethernet
set [ find default-name=sfp-sfpplus9 ] name=OTHER
set [ find default-name=sfp-sfpplus5 ] name=SAME
"""

_OUTPUT_WITH_TWO_ADDRESSES_ON_ONE_NAME = """/ip address
add address=192.0.2.2/30 interface=ether1.10
add address=10.0.0.1/24 interface=ether1.10
"""

_OUTPUT_THAT_REFERS_TO_ODD_NAMES = """/interface bonding
add slaves="my port,sfp-sfpplus2" mode=802.3ad name=bond1
add slaves=a,b,sfp-sfpplus4 mode=802.3ad name=bond2
/ip route
add dst-address=10.9.0.0/16 gateway="up@link"
add dst-address=10.5.0.0/16 gateway="10.0.5.2%to core"
add dst-address=10.6.0.0/16 gateway=a%b
add dst-address=10.7.0.0/16 type=blackhole
"""

_ROUTEROS_A_NINTH_PORT = """/interface ethernet
set [ find default-name=sfp-sfpplus9 ] comment="spare"
set [ find default-name=sfp-sfpplus1 ] comment="up"
/ip address
add address=10.9.0.1/24 interface=sfp-sfpplus9
add address=10.1.0.1/24 interface=sfp-sfpplus1
"""

_ROUTEROS_A_PORT_THE_SOURCE_LACKS = """/interface ethernet
set [ find default-name=ether1 ] comment="a"
set [ find default-name=sfp-sfpplus7 ] name=core-b
/ip address
add address=192.0.2.2/30 interface=ether1
add address=10.7.0.1/24 interface=core-b
"""


class TestAPortIsJudgedByItsOwnLine:
    """The read-back asks whether THIS port has a line that looks it
    up by its hardware.  It first asked whether any line looks that
    hardware up -- so a port with no line was said to be on a piece of
    hardware because another interface was, and the plan reported two
    ports merged there when the output merged nothing."""

    @pytest.mark.parametrize("other", [{"Ethernet4": "ether3"}, {"Vlan10": "ether3"}])
    def test_another_interface_on_the_same_hardware_does_not_vouch_for_it(
        self, other: dict[str, str],
    ) -> None:
        """``Ethernet3`` is paired with ``ether3`` and given a name
        RouterOS writes no Ethernet line for.  Another port, or a VLAN
        interface, is sent to ``ether3``."""
        job = run_plan_with_models(
            get_codec("arista_eos"), get_codec("mikrotik_routeros"), _EOS_TWO_PORTS_AND_AN_SVI,
            _profile("arista_eos/DCS-7050SX-64"), _profile(_CRS310),
            port_rename_map={"Ethernet3": "vlan-trunk", **other},
        )
        plan = job.port_mapping_plan
        assert "add address=192.0.2.1/24 interface=vlan-trunk" in job.rendered
        assert plan.unbound_ports == {"Ethernet3": "ether3"}
        assert plan.target_hardware == {} and plan.fused == {}
        assert job.status == MigrationJobStatus.partial

    def test_a_name_and_a_move_onto_one_port(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_TWO_PORTS, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether1": "bridge-a", "ether2": "sfp-sfpplus1"},
        )
        plan = job.port_mapping_plan
        assert _find_lines(job) == ['set [ find default-name=sfp-sfpplus1 ] comment="lan" disabled=no']
        assert plan.unbound_ports == {"ether1": "sfp-sfpplus1"}
        assert plan.target_hardware == {} and plan.fused == {}

    def test_two_ports_given_one_name_are_both_looked_up(self) -> None:
        """Both lines are in the output; the parser gives back one.
        The second port is not reported as having none."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_TWO_PORTS, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether1": "WAN", "ether2": "WAN"}, expect_fused=True,
        )
        plan = job.port_mapping_plan
        assert len(_find_lines(job)) == 2
        assert plan.unbound_ports == {}
        assert plan.target_hardware == {"ether1": "sfp-sfpplus1", "ether2": "sfp-sfpplus2"}
        assert plan.fused == {"WAN": ["ether1", "ether2"]}
        assert "sfp-sfpplus2" not in plan.unused_target

    def test_two_ports_of_another_vendor_given_one_name(self) -> None:
        """From another vendor a port is found by the name the map
        sent it to, so both interfaces called ``WAN`` are given the
        FIRST port's hardware.  The second is on no line of its own:
        it is listed, and the line says that this is how."""
        job = run_plan_with_models(
            get_codec("arista_eos"), get_codec("mikrotik_routeros"), _EOS_TWO_ROUTED_PORTS,
            _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
            port_rename_map={"Ethernet1": "WAN", "Ethernet2": "WAN"}, expect_fused=True,
        )
        plan = job.port_mapping_plan
        assert job.rendered.count("set [ find default-name=sfp-sfpplus1 ] name=WAN") == 2
        assert "default-name=sfp-sfpplus2" not in job.rendered
        assert plan.target_hardware == {"Ethernet1": "sfp-sfpplus1"}
        assert plan.unbound_ports == {"Ethernet2": "sfp-sfpplus2"}
        (line,) = [w for w in plan.warnings if "not looked up by their hardware" in w]
        assert "and of two ports given one name it finds the first" in line
        assert line.endswith("with a name of its own that does not read that way")

    def test_a_port_on_the_hardware_it_already_had(self) -> None:
        """Between two devices of one model a port's hardware is its
        own source name.  Named so that no line is written, it is
        reported like any other."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_TWO_PORTS, _profile(_CRS310), _profile(_CRS310),
            port_rename_map={"ether2": "bond1"},
        )
        assert job.port_mapping_plan.unbound_ports == {"ether2": "ether2"}
        assert job.status == MigrationJobStatus.partial

    def test_a_job_with_two_names_on_one_and_no_line_for_either_says_both(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_TWO_PORTS, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether1": "bond1", "ether2": "bond1"}, expect_fused=True,
        )
        plan = job.port_mapping_plan
        assert plan.unbound_ports == {"ether1": "sfp-sfpplus1", "ether2": "sfp-sfpplus2"}
        assert "1 target port(s) received more than one source port." in job.error
        assert "2 " + _UNBOUND_SENTENCE in job.error

    def test_a_name_with_a_line_break_in_it_is_still_found(self) -> None:
        mikrotik = get_codec("mikrotik_routeros")
        # Not through the wrapper: its own checks compare names with
        # what a parser reads back, and this name does not read back.
        job = migration_pipeline.run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_TWO_PORTS, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether1": "line" + chr(10) + "break"},
        )
        plan = job.port_mapping_plan
        assert plan.unbound_ports == {}
        assert plan.target_hardware == {"ether1": "sfp-sfpplus1"}
        assert job.status == MigrationJobStatus.completed


class TestALaggMemberHasARecord:
    """OPNsense assigns no member of a lagg to a zone, and the parser
    gives each member a record of its own: so the member is looked up
    by the hardware it was paired with, under the name an entry gives
    it, as any port with an interface is."""

    @pytest.fixture(scope="class")
    @classmethod
    def devices(cls):
        return _profile(_PROTECTLI), _profile(_CCR2004)

    def test_each_member_has_a_record(self) -> None:
        parsed = get_codec("opnsense").parse(_OPNSENSE_LAGG)
        assert [(i.name, i.lag_member_of) for i in parsed.interfaces] == [
            ("lagg0", None), ("igb0", "lagg0"), ("igb1", "lagg0"),
        ]

    @pytest.mark.parametrize("name", ["up-a", "SFP-SFPPLUS1"])
    def test_named_by_an_entry_it_is_looked_up_by_its_hardware(self, devices, name: str) -> None:
        """``SFP-SFPPLUS1`` is a name on RouterOS, not the port
        ``sfp-sfpplus1``; a line of its own defines it."""
        job = run_plan_with_models(
            get_codec("opnsense"), get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
            port_rename_map={"igb0": name},
        )
        plan = job.port_mapping_plan
        assert f"set [ find default-name=sfp-sfpplus1 ] name={name} disabled=no" in job.rendered
        assert f"slaves={name},sfp-sfpplus2" in job.rendered
        assert plan.unbound_ports == {}
        assert plan.target_hardware == {"igb0": "sfp-sfpplus1"}
        assert job.status == MigrationJobStatus.completed

    @pytest.mark.parametrize(("name", "written"), [
        ("my port", 'slaves="my port,sfp-sfpplus2"'),
        ("sfp-sfpplus2@x", 'slaves="sfp-sfpplus2@x,sfp-sfpplus2"'),
    ])
    def test_a_name_the_list_gives_back_whole_is_found(
        self, devices, name: str, written: str,
    ) -> None:
        """White space puts the member list in a string, which is read
        back whole; and a member list is not cut at ``@`` (a next hop
        is: ``sfp-sfpplus2`` ahead of it is the other member, not a
        piece of this name)."""
        job = run_plan_with_models(
            get_codec("opnsense"), get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
            port_rename_map={"igb0": name},
        )
        plan = job.port_mapping_plan
        assert f'set [ find default-name=sfp-sfpplus1 ] name="{name}" disabled=no' in job.rendered
        assert written in job.rendered
        assert plan.unbound_ports == {}
        assert plan.target_hardware == {"igb0": "sfp-sfpplus1"}
        assert job.status == MigrationJobStatus.completed

    @pytest.mark.parametrize(("name", "written"), [
        ("a,b", "slaves=a,b,sfp-sfpplus2"),
        ("a b,c", 'slaves="a b,c,sfp-sfpplus2"'),
        (",a", "slaves=,a,sfp-sfpplus2"),
        ("a%b,c", "slaves=a%b,c,sfp-sfpplus2"),
    ])
    def test_a_name_a_list_cuts_is_reported_though_its_own_line_finds_it(
        self, devices, name: str, written: str,
    ) -> None:
        """A comma parts two members, written bare or in a string: the
        LAG has a member ``a`` (or ``c``), which nothing defines.  That a
        line of its own finds the port's hardware does not make the
        list right, and the port is reported.  It is judged by every
        piece of the name: by the part before the first comma, ``@``
        or ``%``, the last two were not."""
        # Not through the wrapper: such a name breaks the member list
        # itself, and the wrapper rightly finds a port in it that the
        # job does not report.
        job = migration_pipeline.run_plan_with_models(
            get_codec("opnsense"), get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
            port_rename_map={"igb0": name},
        )
        plan = job.port_mapping_plan
        assert "set [ find default-name=sfp-sfpplus1 ] name=" in job.rendered
        assert written in job.rendered
        assert plan.unbound_ports == {"igb0": "sfp-sfpplus1"}
        assert plan.off_target == [] and plan.target_hardware == {}
        assert job.status == MigrationJobStatus.partial


class TestAPortTheConfigHasNoInterfaceFor:
    """The pairing is over every port the config USES: an interface
    stanza, a VLAN's membership, a LAG's member list, a route.  The
    binder walks interfaces.  A port a parser made no record for has
    none -- the members of an OPNsense lagg, which are NICs assigned
    to nothing; a port an IOS route or a VRRP group names and no
    stanza configures -- so there is nothing to write a factory name
    on and no line for the renderer to write.  (No parser makes such a
    LAG member now; the lagg tests here hand the pipeline the OPNsense
    parser as it was, :data:`_LAGG_AS_IT_WAS`, and
    ``TestALaggMemberHasARecord`` has what the OPNsense parser does
    now.)  Under the name of the
    target port it was paired with it needs none.  Under a name an
    operator gave it, it is looked up by nothing -- and the job once
    said ``completed`` with that name in ``slaves=`` or ``gateway=``.

    (An AOS-S port that only a VLAN's list or a ``trunk`` line names
    was such a port until its parser gave it a record:
    ``TestEveryPlacedPortIsFoundByItsHardware`` has what it is now.)"""

    @pytest.fixture(scope="class")
    @classmethod
    def devices(cls):
        return _profile(_PROTECTLI), _profile(_CCR2004)

    def test_under_the_mappings_name_it_needs_no_line(self, devices) -> None:
        opnsense = _LAGG_AS_IT_WAS
        job = run_plan_with_models(
            opnsense, get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
        )
        # The config's one interface is the lagg: no member has one.
        parsed = opnsense.parse(_OPNSENSE_LAGG)
        assert [iface.name for iface in parsed.interfaces] == ["lagg0"]
        assert [(lag.name, lag.members) for lag in parsed.lags] == [("lagg0", ["igb0", "igb1"])]
        assert "slaves=sfp-sfpplus1,sfp-sfpplus2" in job.rendered
        assert job.port_mapping_plan.unbound_ports == {}
        assert job.status == MigrationJobStatus.completed

    def test_named_by_an_entry_it_is_reported(self, devices) -> None:
        job = run_plan_with_models(
            _LAGG_AS_IT_WAS, get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
            port_rename_map={"igb0": "up-a"},
        )
        plan = job.port_mapping_plan
        assert "slaves=up-a,sfp-sfpplus2" in job.rendered
        assert "default-name=sfp-sfpplus1" not in job.rendered
        assert plan.unbound_ports == {"igb0": "sfp-sfpplus1"}
        assert plan.target_hardware == {} and plan.off_target == []
        assert job.status == MigrationJobStatus.partial
        assert "1 " + _UNBOUND_SENTENCE in job.error
        (line,) = [w for w in plan.warnings if "not looked up by their hardware" in w]
        assert "(igb0 on sfp-sfpplus1)" in line
        assert "or for a port the config has no interface for" in line

    def test_a_name_the_parser_does_not_give_back_whole_is_reported_too(self, devices) -> None:
        """A comma parts two members, written bare or in a string, so
        the output cannot be read back to this name.  The port is
        reported all the same, and its name is not listed as an
        override target as well."""
        # Not through the wrapper: such a name breaks the member list
        # itself, and the wrapper rightly finds a port in it (``a``)
        # that the job does not report.
        job = migration_pipeline.run_plan_with_models(
            _LAGG_AS_IT_WAS, get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
            port_rename_map={"igb0": "a,b"},
        )
        plan = job.port_mapping_plan
        assert "slaves=a,b,sfp-sfpplus2" in job.rendered
        assert plan.unbound_ports == {"igb0": "sfp-sfpplus1"}
        assert plan.off_target == [] and plan.target_hardware == {}
        assert job.status == MigrationJobStatus.partial

    def test_a_name_with_white_space_is_given_back_whole_and_reported(self, devices) -> None:
        """The member list is one string where a member holds white
        space, and is read back whole: the port is reported by its own
        name.  (Written bare, ``my port`` was two words, and the
        parser read a member ``my``.)"""
        job = run_plan_with_models(
            _LAGG_AS_IT_WAS, get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
            port_rename_map={"igb0": "my port"},
        )
        plan = job.port_mapping_plan
        assert 'slaves="my port,sfp-sfpplus2"' in job.rendered
        lags = get_codec("mikrotik_routeros").parse(job.rendered).lags
        assert [lag.members for lag in lags] == [["my port", "sfp-sfpplus2"]]
        assert plan.unbound_ports == {"igb0": "sfp-sfpplus1"}
        assert plan.off_target == [] and plan.target_hardware == {}
        assert job.status == MigrationJobStatus.partial

    def test_a_name_in_another_case_than_a_port_of_the_target_is_a_name(self, devices) -> None:
        """On RouterOS ``SFP-SFPPLUS1`` is not ``sfp-sfpplus1``: it is
        a name, defined by nothing."""
        job = run_plan_with_models(
            _LAGG_AS_IT_WAS, get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
            port_rename_map={"igb0": "SFP-SFPPLUS1"},
        )
        assert "slaves=SFP-SFPPLUS1,sfp-sfpplus2" in job.rendered
        assert job.port_mapping_plan.unbound_ports == {"igb0": "sfp-sfpplus1"}
        assert job.status == MigrationJobStatus.partial

    @pytest.mark.parametrize(
        ("port", "name", "line"),
        [
            ("GigabitEthernet1/0/3", "my port", 'gateway="my port"'),
            ("GigabitEthernet1/0/3", "up@main", 'gateway="up@main"'),
            ("GigabitEthernet1/0/3", "a%b", "gateway=a%b"),
            ("GigabitEthernet1/0/5", "to core", 'gateway="10.0.5.2%to core"'),
            # Judged by every piece: nothing is ahead of the first.
            ("GigabitEthernet1/0/3", ",a", "gateway=,a"),
            ("GigabitEthernet1/0/3", "%a", "gateway=%a"),
        ],
    )
    def test_a_route_by_such_a_name(self, port: str, name: str, line: str) -> None:
        job = run_plan_with_models(
            get_codec("cisco_iosxe_cli"), get_codec("mikrotik_routeros"),
            _IOS_ROUTES_BY_PORTS_WITH_NO_STANZA,
            _profile("cisco_iosxe/C9300-24P"), _profile(_CCR2004),
            port_rename_map={port: name},
        )
        assert line in job.rendered
        assert job.port_mapping_plan.unbound_ports == {port: "sfp-sfpplus" + port[-1]}
        assert job.status == MigrationJobStatus.partial

    def test_given_a_port_of_the_target_it_is_that_port(self, devices) -> None:
        job = run_plan_with_models(
            _LAGG_AS_IT_WAS, get_codec("mikrotik_routeros"), _OPNSENSE_LAGG, *devices,
            port_rename_map={"igb0": "sfp-sfpplus9"},
        )
        assert "slaves=sfp-sfpplus9,sfp-sfpplus2" in job.rendered
        assert job.port_mapping_plan.unbound_ports == {}

    def test_a_name_the_output_never_uses_is_not_reported(self) -> None:
        """Port ``GigabitEthernet1/0/3`` is known only from a VRRP
        group that tracks it, which RouterOS output does not carry.
        The name reaches no line, and the plan says only that it is no
        port of the target -- without the warning about another
        spelling of a port, which on this target a name cannot be."""
        ios = get_codec("cisco_iosxe_cli")
        assert [iface.name for iface in ios.parse(_IOS_TRACKS_A_PORT_WITH_NO_STANZA).interfaces] == [
            "GigabitEthernet1/0/1",
        ]
        job = run_plan_with_models(
            ios, get_codec("mikrotik_routeros"), _IOS_TRACKS_A_PORT_WITH_NO_STANZA,
            _profile("cisco_iosxe/C9300-24P"), _profile(_CCR2004),
            port_rename_map={"GigabitEthernet1/0/3": "srv"},
        )
        plan = job.port_mapping_plan
        assert job.port_renames["GigabitEthernet1/0/3"] == "srv"
        assert "srv" not in job.rendered
        assert plan.unbound_ports == {} and plan.off_target == ["srv"]
        (line,) = [w for w in plan.warnings if "override target(s) are not names" in w]
        assert line.endswith("lists for its ports: srv")

    def test_a_route_by_a_port_with_no_stanza(self) -> None:
        """Alone as the next hop, and after an address."""
        job = run_plan_with_models(
            get_codec("cisco_iosxe_cli"), get_codec("mikrotik_routeros"),
            _IOS_ROUTES_BY_PORTS_WITH_NO_STANZA,
            _profile("cisco_iosxe/C9300-24P"), _profile(_CCR2004),
            port_rename_map={"GigabitEthernet1/0/3": "wan-b", "GigabitEthernet1/0/5": "wan-c"},
        )
        plan = job.port_mapping_plan
        assert "gateway=wan-b" in job.rendered and "gateway=10.0.5.2%wan-c" in job.rendered
        assert plan.unbound_ports == {
            "GigabitEthernet1/0/3": "sfp-sfpplus3", "GigabitEthernet1/0/5": "sfp-sfpplus5",
        }
        assert job.status == MigrationJobStatus.partial
        assert "2 " + _UNBOUND_SENTENCE in job.error

    def test_the_same_route_under_the_mappings_names_is_right(self) -> None:
        job = run_plan_with_models(
            get_codec("cisco_iosxe_cli"), get_codec("mikrotik_routeros"),
            _IOS_ROUTES_BY_PORTS_WITH_NO_STANZA,
            _profile("cisco_iosxe/C9300-24P"), _profile(_CCR2004),
        )
        assert "gateway=sfp-sfpplus3" in job.rendered
        assert "gateway=10.0.5.2%sfp-sfpplus5" in job.rendered
        assert job.port_mapping_plan.unbound_ports == {}


class TestSmallerRulesOfTheFactoryNameHandling:
    """Rules of the mapping onto a target that finds a port by a
    factory name, each small enough to have gone unpinned once."""

    def test_no_pairing_leaves_the_ordinary_output(self) -> None:
        """Where no pairing is made nothing of the factory-name
        handling runs: the output is the ordinary translation's, byte
        for byte."""
        mikrotik = get_codec("mikrotik_routeros")
        text = _ROUTEROS_ONE_FACTORY_NAME_TWICE
        entries = {"sfp-sfpplus1": "core"}
        # Not through the wrapper: no pairing is made, so it has
        # nothing to check.
        job = migration_pipeline.run_plan_with_models(
            mikrotik, mikrotik, text, _profile(_CRS310), _profile(_CCR2004),
            port_rename_map=entries,
        )
        assert job.port_mapping_plan.applied is False
        plain = run_plan_with_overrides(mikrotik, mikrotik, text, port_rename_map=entries)
        assert job.rendered == plain.rendered

    def test_an_entry_keyed_by_a_logical_name_the_config_uses_is_for_it(self) -> None:
        """A VLAN interface CALLED ``ether5``, on a port whose factory
        name is ``ether5`` and which the config calls ``lan5``.  The
        key ``ether5`` is a name the config uses, so the entry is for
        the VLAN interface -- not re-keyed to the port.

        (The VLAN itself stays, and the renderer keeps its name as a
        comment: free text, not a port.)"""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_VLAN_NAMED_LIKE_A_FACTORY_NAME,
            _profile(_CRS310), _profile(_CCR2004),
            port_rename_map={"ether5": None}, free_text=("ether5",),
        )
        assert job.port_mapping_plan.labelled_ports == {"lan5": "ether5"}
        assert job.port_drops == ["ether5"]
        assert "198.51.100.1" not in job.rendered
        assert "add address=192.0.2.1/24 interface=lan5" in job.rendered

    def test_a_blank_entry_keyed_by_a_factory_name_is_still_reported(self) -> None:
        """A blank target decides nothing and is set aside.  Keyed by
        the factory name of a port the config calls ``core-a``, it is
        listed for that port -- it used to vanish without a word."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CCR2004),
            port_rename_map={"sfp-sfpplus1": "  "},
        )
        plan = job.port_mapping_plan
        assert plan.labelled_ports == {"core-a": "sfp-sfpplus1"}
        assert plan.ignored_overrides == ["core-a"]
        (line,) = [w for w in plan.warnings if "had no usable target" in w]
        assert line.endswith("stands for: core-a")

    def test_a_blank_entry_is_re_keyed_only_where_it_reads_one_way(self) -> None:
        """Keyed by a name the config itself uses, a blank entry is
        that name's.  Beside a real entry for the port it is nobody's,
        and nothing is said to have been ignored for the port."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_VLAN_NAMED_LIKE_A_FACTORY_NAME,
            _profile(_CRS310), _profile(_CCR2004), port_rename_map={"ether5": " "},
        )
        assert job.port_mapping_plan.labelled_ports == {"lan5": "ether5"}
        assert job.port_mapping_plan.ignored_overrides == ["ether5"]

        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CCR2004),
            port_rename_map={"sfp-sfpplus1": " ", "core-a": "sfp-sfpplus9"},
        )
        assert job.port_mapping_plan.ignored_overrides == []
        assert job.port_renames == {"core-a": "sfp-sfpplus9"}

    def test_two_blank_entries_for_one_port_are_one_entry(self) -> None:
        """One under the port's factory name and one under its own."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, _profile(_CCR2004), _profile(_CCR2004),
            port_rename_map={"sfp-sfpplus1": "  ", "core-a": ""},
        )
        plan = job.port_mapping_plan
        assert plan.ignored_overrides == ["core-a"]
        (line,) = [w for w in plan.warnings if "had no usable target" in w]
        assert line.startswith("port mapping: 1 override(s)") and line.endswith("stands for: core-a")

    @pytest.mark.parametrize("blank", ["", "  "])
    def test_a_real_entry_beside_a_blank_one_for_the_port_is_applied(self, blank: str) -> None:
        """A blank entry decides nothing, under either name.  A real
        one keyed by the port's factory name beside a blank one under
        the port's own name is applied -- a requested drop is made --
        and nothing is said to have been ignored for the port."""
        mikrotik = get_codec("mikrotik_routeros")
        devices = _profile(_CCR2004), _profile(_CCR2004)
        named = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, *devices,
            port_rename_map={"sfp-sfpplus1": "X1", "core-a": blank},
        )
        assert named.port_renames == {"core-a": "X1"}
        assert named.port_mapping_plan.ignored_overrides == []
        assert not [w for w in named.warnings if "entry ignored" in w or "no usable target" in w]

        dropped = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_NAMED, *devices,
            port_rename_map={"sfp-sfpplus1": None, "core-a": blank},
        )
        assert dropped.port_drops == ["core-a"] and "10.0.0.1" not in dropped.rendered
        assert dropped.port_mapping_plan.ignored_overrides == []

    def test_a_port_nobody_placed_under_a_name_that_reads_as_another_kind(self) -> None:
        """``sfp-sfpplus9`` has no place on the CRS310.  Kept under an
        ordinary name it is the operator's decision, and the job is
        complete.  Kept under a name RouterOS writes no Ethernet line
        for, it has no line at all -- so it is listed like a placed
        port, with the factory name it had, and holds the job."""
        mikrotik = get_codec("mikrotik_routeros")
        devices = _profile(_CCR2004), _profile(_CRS310)
        kept = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_NINTH_PORT, *devices,
            port_rename_map={"sfp-sfpplus9": "spare"},
        )
        assert "set [ find default-name=sfp-sfpplus9 ] name=spare" in kept.rendered
        assert kept.port_mapping_plan.source_hardware == {"sfp-sfpplus9": "sfp-sfpplus9"}
        assert kept.port_mapping_plan.unbound_ports == {}
        assert kept.status == MigrationJobStatus.completed

        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_NINTH_PORT, *devices,
            port_rename_map={"sfp-sfpplus9": "bridge-x"},
        )
        plan = job.port_mapping_plan
        assert "sfp-sfpplus9" not in job.rendered
        assert "add address=10.9.0.1/24 interface=bridge-x" in job.rendered
        assert plan.unbound_ports == {"sfp-sfpplus9": "sfp-sfpplus9"}
        assert plan.source_hardware == {} and plan.off_target == []
        assert job.status == MigrationJobStatus.partial

    def test_a_name_that_is_no_port_of_the_declared_source_stays_where_it_was(self) -> None:
        """``core-b`` is on ``sfp-sfpplus7``, which the declared CRS310
        does not have.  Nobody placed it: named by an entry, the plan
        says it STAYS on that hardware -- not that it is on it, as it
        says of a port the mapping put somewhere."""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_PORT_THE_SOURCE_LACKS,
            _profile(_CRS310), _profile(_CCR2004), port_rename_map={"core-b": "uplink-b"},
        )
        plan = job.port_mapping_plan
        assert plan.off_inventory == ["core-b"]
        assert plan.target_hardware == {"core-b": "sfp-sfpplus7"}
        (line,) = [w for w in plan.warnings if "taken as NAMES" in w]
        assert "(core-b stays on sfp-sfpplus7, which the mapping did not choose for it)" in line

    def test_a_route_out_an_unplaced_port_with_no_interface_goes_with_it(self) -> None:
        """``sfp-sfpplus9`` has no place on the CRS310 and no interface
        in the config.  ``gateway=sfp-sfpplus9`` is the route's
        interface, so the route is removed with the dropped port and
        the job says so.  (Read as a gateway, up to 0.7.7, the route
        was left as written, naming a port that is gone.)"""
        mikrotik = get_codec("mikrotik_routeros")
        job = run_plan_with_models(
            mikrotik, mikrotik, _ROUTEROS_A_HOP_BY_A_NINTH_PORT,
            _profile(_CCR2004), _profile(_CRS310),
            port_rename_map={"ether1": None},
        )
        plan = job.port_mapping_plan
        assert plan.stale_next_hops == [] and plan.lost_routes == ["10.9.0.0/16"]
        assert "10.9.0.0/16" not in job.rendered and "sfp-sfpplus9" not in job.rendered
        assert job.status == MigrationJobStatus.partial

    def test_a_lag_known_only_from_its_members_is_compared_the_same_way(self) -> None:
        """The LAG's name is the one in capitals: where case tells
        names apart it must NOT be folded onto the port ``lacp1``."""
        tree = CanonicalIntent.model_validate({"interfaces": [
            {"name": "port1", "lag_member_of": "LACP1"}, {"name": "lacp1"},
        ]})
        assert collect_hardware_port_names(tree, fold=False) == ["port1", "lacp1"]
        assert collect_hardware_port_names(tree, fold=True) == ["port1"]

    def test_the_ordinary_path_compares_a_lags_name_as_the_platform_does(self) -> None:
        """Shared code: with no devices declared ``source_ports`` is
        read the same way.  On FortiOS a port ``LACP1`` beside an
        aggregate ``lacp1`` is a port."""
        fortigate = get_codec("fortigate_cli")
        job = run_plan_with_overrides(
            fortigate, fortigate, _FORTIGATE_A_PORT_NAMED_LIKE_AN_AGGREGATE, port_rename_map={},
        )
        assert job.source_ports == ["port1", "LACP1"]


_ROUTEROS_ONE_FACTORY_NAME_TWICE = """/interface ethernet
set [ find default-name=ether5 ] name=lan5 comment="first"
/ip address
add address=192.0.2.1/24 interface=lan5
add address=198.51.100.1/24 interface=ether5
add address=10.3.0.1/24 interface=sfp-sfpplus1
"""

_ROUTEROS_A_VLAN_NAMED_LIKE_A_FACTORY_NAME = """/interface ethernet
set [ find default-name=ether5 ] name=lan5
/interface vlan
add interface=lan5 name=ether5 vlan-id=10
/ip address
add address=192.0.2.1/24 interface=lan5
add address=198.51.100.1/24 interface=ether5
"""

_ROUTEROS_A_HOP_BY_A_NINTH_PORT = """/interface ethernet
set [ find default-name=ether1 ] comment="oob"
/ip address
add address=192.0.2.9/24 interface=ether1
add address=10.66.0.1/24 interface=sfp-sfpplus1
/ip route
add dst-address=10.9.0.0/16 gateway=sfp-sfpplus9
add dst-address=10.8.0.0/16 gateway=sfp-sfpplus1
"""

_FORTIGATE_A_PORT_NAMED_LIKE_AN_AGGREGATE = """config system interface
    edit "port1"
        set ip 10.1.1.1 255.255.255.0
        set type physical
    next
    edit "LACP1"
        set ip 10.7.0.1 255.255.255.0
        set type physical
    next
    edit "lacp1"
        set ip 10.8.0.1 255.255.255.0
        set type aggregate
        set member "port1"
    next
end
"""


class TestTheWrapperAppliesEveryCheck:
    """``TestTheChecksOnEveryJobCanFail`` shows that each check can
    fail.  This shows that the wrapper CALLS each: the engine is made
    to return a job with one defect, and the wrapper has to refuse it
    in that check's own words.  A check that could be taken out of the
    wrapper with every test still passing guards nothing."""

    @staticmethod
    def _engine_that(spoils, monkeypatch: pytest.MonkeyPatch) -> None:
        real = migration_pipeline.run_plan_with_models

        def spoiled(*args, **kwargs) -> MigrationJob:
            job = real(*args, **kwargs)
            spoils(job)
            return job

        monkeypatch.setattr(migration_pipeline, "run_plan_with_models", spoiled)

    def test_the_config_is_on_the_port_the_job_reports(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.rendered = job.rendered.replace("interface Ethernet2\n", "interface Ethernet9\n")

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="not on the port the job reports"):
            run_plan_with_models(
                get_codec("mikrotik_routeros"), get_codec("arista_eos"), _ROUTEROS_NAMED_ROUTE,
                _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"),
            )

    def test_a_port_looked_up_by_a_name_no_port_has(self, monkeypatch) -> None:
        """The defect of this class's subject, as the engine once
        produced it: the output looks the port up by the operator's
        name, and the job's own report agrees with the output."""
        def spoils(job: MigrationJob) -> None:
            job.rendered = job.rendered.replace(
                "find default-name=sfp-sfpplus1 ] name=WAN", "find name=WAN ]",
            )
            job.port_mapping_plan.target_hardware = {}

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="not on the port the job reports"):
            run_plan_with_models(
                get_codec("arista_eos"), get_codec("mikrotik_routeros"), _EOS_TWO_ROUTED_PORTS,
                _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
                port_rename_map={"Ethernet1": "WAN"},
            )

    def test_a_port_no_line_finds_that_the_job_does_not_say(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.unbound_ports = {}

        self._engine_that(spoils, monkeypatch)
        mikrotik = get_codec("mikrotik_routeros")
        with pytest.raises(AssertionError, match="which no port of the target has"):
            run_plan_with_models(
                mikrotik, mikrotik, _ROUTEROS_NAMED_LIKE_A_LAG,
                _profile(_CRS310), _profile(_CCR2004),
            )

    def test_a_port_the_job_says_no_line_finds_and_one_does(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.unbound_ports = {"Ethernet1": "sfp-sfpplus1"}

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="the job says no line finds it by its hardware"):
            run_plan_with_models(
                get_codec("arista_eos"), get_codec("mikrotik_routeros"), _EOS_TWO_ROUTED_PORTS,
                _profile("arista_eos/DCS-7050SX-64"), _profile(_CCR2004),
                port_rename_map={"Ethernet1": "WAN"},
            )

    def test_the_output_names_no_port_the_job_does_not_report(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.rendered = job.rendered.replace("1/A1", "1/A9")

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="ports in the output that the job does not report"):
            run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G)

    def test_no_name_that_moved_is_left(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.rendered = job.rendered.replace("description wan", "description ether1")

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="names that moved are still in the output"):
            run_plan_with_models(
                get_codec("mikrotik_routeros"), get_codec("arista_eos"), _ROUTEROS_NAMED_ROUTE,
                _profile(_CRS310), _profile("arista_eos/DCS-7050SX-64"),
            )

    def test_no_interface_carries_two(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.rendered = job.rendered.replace("interface=sfp-sfpplus2", "interface=sfp-sfpplus1")

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="two source interfaces in one output interface"):
            run_plan_with_models(
                get_codec("mikrotik_routeros"), get_codec("mikrotik_routeros"), _ROUTEROS_PLAIN,
                _profile(_CRS310), _profile(_CCR2004),
            )

    def test_no_two_ports_are_looked_up_by_one_factory_name(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.rendered = job.rendered.replace(
                "find default-name=ether1 ]", "find default-name=sfp-sfpplus1 ] name=oob",
            )

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="two names on one target name"):
            run_plan_with_models(
                get_codec("mikrotik_routeros"), get_codec("mikrotik_routeros"), _ROUTEROS_NAMED,
                _profile(_CCR2004), _profile(_CCR2004),
            )

    def test_a_port_that_needs_a_decision_is_not_a_clean_success(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.status = MigrationJobStatus.completed

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="leaves something open and the job is completed"):
            run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_24G)

    def test_nor_is_a_port_no_line_of_the_output_finds(self, monkeypatch) -> None:
        """A job that is open for that reason alone: nothing
        unresolved, nothing fused."""
        def spoils(job: MigrationJob) -> None:
            assert not job.port_mapping_plan.unresolved_ports and not job.port_mapping_plan.fused
            job.status = MigrationJobStatus.completed

        self._engine_that(spoils, monkeypatch)
        mikrotik = get_codec("mikrotik_routeros")
        with pytest.raises(AssertionError, match="leaves something open and the job is completed"):
            run_plan_with_models(
                mikrotik, mikrotik, _ROUTEROS_NAMED_LIKE_A_LAG,
                _profile(_CRS310), _profile(_CCR2004),
            )

    def test_nor_are_two_names_on_one_target(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            plan = job.port_mapping_plan
            assert not plan.unresolved_ports and not plan.unbound_ports
            job.status = MigrationJobStatus.completed

        self._engine_that(spoils, monkeypatch)
        mikrotik = get_codec("mikrotik_routeros")
        with pytest.raises(AssertionError, match="leaves something open and the job is completed"):
            run_plan_with_models(
                mikrotik, mikrotik, _ROUTEROS_TWO_PORTS, _profile(_CRS310), _profile(_CCR2004),
                port_rename_map={"ether1": "WAN", "ether2": "WAN"}, expect_fused=True,
            )

    def test_a_fusion_the_plan_reports_and_the_output_does_not_have(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.fused = {"1/1": ["1", "2"]}

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="reports a fusion the output does not have"):
            run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G)

    def test_a_fusion_the_plan_reports_on_another_target(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.fused = {"LAN": ["ether1", "ether2"]}

        self._engine_that(spoils, monkeypatch)
        mikrotik = get_codec("mikrotik_routeros")
        with pytest.raises(AssertionError, match="fused targets are not the output's"):
            run_plan_with_models(
                mikrotik, mikrotik, _ROUTEROS_TWO_PORTS, _profile(_CRS310), _profile(_CCR2004),
                port_rename_map={"ether1": "WAN", "ether2": "WAN"}, expect_fused=True,
            )

    def test_a_unit_on_a_port_the_plan_does_not_say_is_shared(self, monkeypatch) -> None:
        """A port the config has no line for is on the port of its
        unit's new name: the wrapper counts it there, though no name
        of the config is the port's own."""
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.fused = {}

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="fused targets are not the output's"):
            run_plan_with_models(
                get_codec("cisco_iosxr"), get_codec("arista_eos"), _IOSXR_UNIT_OF_PORT_1,
                _standalone("cisco_iosxr", _NCS540), _profile("arista_eos/DCS-7050SX-64"),
                port_rename_map={"TenGigE0/0/0/0": "Ethernet2"}, expect_fused=True,
            )

    def test_a_port_with_no_line_the_plan_says_was_kept(self, monkeypatch) -> None:
        """The job dropped every unit of a port the config has no line
        for: a plan that says the port was kept is not what the job
        did, though the port's own name is in no drop list."""
        def spoils(job: MigrationJob) -> None:
            (port,) = [
                p for p in job.port_mapping_plan.unplaced if p.source == "TenGigE0/0/0/1"
            ]
            port.dropped, port.landed = False, port.source

        self._engine_that(spoils, monkeypatch)
        xr = get_codec("cisco_iosxr")
        with pytest.raises(AssertionError, match="dropped is not what the job did"):
            run_plan_with_models(
                xr, xr, _IOSXR_UNIT_OF_PORT_1,
                _standalone("cisco_iosxr", _NCS540), _standalone("cisco_iosxr", "8201-SYS"),
            )

    def test_a_fusion_a_test_expects_and_the_job_does_not_have(self) -> None:
        with pytest.raises(AssertionError, match="expected two names on one target"):
            run_plan_with_models(
                AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_48G, expect_fused=True,
            )

    def test_an_unplaced_port_the_plan_says_was_kept_and_the_job_dropped(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.unplaced[0].dropped = False

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="dropped is not what the job did"):
            run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_24G)

    def test_an_unplaced_port_the_plan_says_was_dropped_and_landed(self, monkeypatch) -> None:
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.unplaced[0].landed = "1/1"

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="landed does not agree with dropped"):
            run_plan_with_models(AOSS, AOSS, CAPTURE_2930F, SOURCE_2930F_48G, TARGET_2930M_24G)

    def test_a_name_the_output_uses_and_nothing_defines(self, monkeypatch) -> None:
        """A LAG member carries no address, so the address check
        cannot see it.  The engine once wrote an operator's name for
        such a port into ``slaves=`` and said nothing."""
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.unbound_ports = {}

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="uses a name for a paired port that nothing defines"):
            run_plan_with_models(
                _LAGG_AS_IT_WAS, get_codec("mikrotik_routeros"), _OPNSENSE_LAGG,
                _profile(_PROTECTLI), _profile(_CCR2004),
                port_rename_map={"igb0": "up-a"},
            )

    @pytest.mark.parametrize(
        "entry",
        [
            {"GigabitEthernet1/0/3": "wan-b"},      # read back as a next hop
            {"GigabitEthernet1/0/5": "wan-c"},      # read back as the route's interface
            {"GigabitEthernet1/0/3": "up@link"},    # not read back whole
        ],
    )
    def test_nor_a_name_a_route_goes_by(self, monkeypatch, entry: dict[str, str]) -> None:
        """The engine did so for a next hop too -- and, for a name a
        parser does not give back whole, once more after that."""
        def spoils(job: MigrationJob) -> None:
            job.port_mapping_plan.unbound_ports = {}

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="uses a name for a paired port that nothing defines"):
            run_plan_with_models(
                get_codec("cisco_iosxe_cli"), get_codec("mikrotik_routeros"),
                _IOS_ROUTES_BY_PORTS_WITH_NO_STANZA,
                _profile("cisco_iosxe/C9300-24P"), _profile(_CCR2004), port_rename_map=entry,
            )

    @pytest.mark.parametrize("name", ["@q", "up@link"])
    def test_the_oracle_looks_past_the_engines_own_rule(self, name: str) -> None:
        """A next hop that holds an ``@`` is read back as a route in
        the routing table after it (``q``, ``link``), which the parser
        leaves out.  The engine judges
        a name by the pieces the parser gives back of it; this one has
        none that is a name, and is not reported -- a limit the
        documents state.  The oracle looks in the text, whatever is odd
        about a name, so it refuses the job with nothing spoiled.  (A
        name in double quotes was this test's name while the renderer
        wrote its lists bare, and then one that begins with a comma
        while the engine judged a name by the part before its first
        comma, ``@`` or ``%``: each is reported now.)"""
        with pytest.raises(AssertionError, match="uses a name for a paired port that nothing defines"):
            run_plan_with_models(
                get_codec("cisco_iosxe_cli"), get_codec("mikrotik_routeros"),
                _IOS_ROUTES_BY_PORTS_WITH_NO_STANZA,
                _profile("cisco_iosxe/C9300-24P"), _profile(_CCR2004),
                port_rename_map={"GigabitEthernet1/0/3": name},
            )

    def test_a_name_in_double_quotes_is_reported(self) -> None:
        """What the test above once handed the oracle: written as a
        string now, it is read back whole, and the engine reports it."""
        job = run_plan_with_models(
            get_codec("cisco_iosxe_cli"), get_codec("mikrotik_routeros"),
            _IOS_ROUTES_BY_PORTS_WITH_NO_STANZA,
            _profile("cisco_iosxe/C9300-24P"), _profile(_CCR2004),
            port_rename_map={"GigabitEthernet1/0/3": '"q"'},
        )
        assert 'gateway="\\"q\\""' in job.rendered
        assert job.port_mapping_plan.unbound_ports == {"GigabitEthernet1/0/3": "sfp-sfpplus3"}
        assert job.status == MigrationJobStatus.partial

    def test_one_stack_members_lists_under_the_others_names(self, monkeypatch) -> None:
        """Between two stacks the names of one member are names of the
        other, and an AOS-S port carries no address: with the two
        member numbers exchanged throughout the output, every other
        check on this list passes."""
        def spoils(job: MigrationJob) -> None:
            job.rendered = (
                job.rendered.replace("1/", "@/").replace("2/", "1/").replace("@/", "2/")
            )

        self._engine_that(spoils, monkeypatch)
        with pytest.raises(AssertionError, match="lists are not the source's, moved as the job says"):
            run_plan_with_models(AOSS, AOSS, _VSF_FABRIC, VSF_PAIR, STACK_PAIR)
