"""
Source-device detection — propose a deployment from the config itself.

Positional port mapping needs to be told which device a config came
from (:mod:`netcanon.migration.device_models`).  Often the config
already says: a ``show running-config`` carries its chassis part
number, the modules it is provisioned for and whether it is stacked.
This module
turns those lines into a **proposal** an operator can confirm — the
same :class:`~netcanon.models.port_inventory.DeploymentSpec` a plan
request carries as ``source_deployment`` — instead of making them
type it.

Two halves, kept apart on purpose:

* a **detector** per vendor, beside that vendor's codec, reads the
  lines that state the hardware and returns what they state: part
  numbers (upper-cased), member numbers, bays
  (:class:`~netcanon.models.port_inventory.DetectedDeployment`).  It
  has no table of models;
* :func:`propose_deployment` resolves what was read against the model
  registry, compiles the result, and **checks it against the config**:
  every port name the config uses should be a port of the proposed
  device.  A name that is not is reported, because the hardware
  lines cannot show everything: a module the config does not state,
  or text from more than one device.  The names are read as a
  translation with that device declared reads them: where a port
  keeps a factory name beside the one the config gives it
  (RouterOS), the device's port is the config's name for it, and
  where the names do not say which port is which, nothing is checked
  and a note says why -- the reason the plan gives for pairing no
  port by position.  A device the operator declared is checked the
  same way, when the request names one (``declared``): a device
  chosen by hand is checked before Apply, as one read from the config
  is.

What a proposal carries is capped, whatever the text holds: a config
that states more devices than a declaration may list is answered with
a note; the evidence and the list of missing ports are capped
(``MAX_EVIDENCE_LINES``, ``MAX_MISSING_PORTS``); and so are a
detector's notes, in number and in length (``MAX_NOTES``,
``MAX_NOTE_LENGTH``), whatever the detector does.  A list that was
cut says so: ``missing_port_count`` has the whole number, and a note
counts the evidence lines or the notes that are not shown.

When there is no deployment the FIRST note says why.  A detector that
reads no member puts its reason first; one that gives none gets a
reason here.

A proposal is never applied by itself.  What a config says is what the
device is PROVISIONED for, which is not always what is fitted, and
only some of a config may have been pasted.  The proposal carries the
lines it was read from so that whoever confirms it can see why.

Pure functions — no I/O, no global state beyond the detector table.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from pydantic import ValidationError

from ..models.port_inventory import (
    MAX_DEPLOYMENT_MEMBERS,
    DeclaredDeviceCheck,
    Deployment,
    DeploymentProposal,
    DeploymentSpec,
    DetectedDeployment,
    DetectedMember,
    Inventory,
    MemberSpec,
)
from .device_models import (
    DeploymentError,
    DeviceModelRegistry,
    FamilyDef,
    compile_deployment,
)
from .limits import LimitExceeded

if TYPE_CHECKING:
    from .codecs.base import CodecBase

__all__ = [
    "MAX_EVIDENCE_LINES", "MAX_MISSING_PORTS", "MAX_NOTES", "MAX_NOTE_LENGTH",
    "MAX_PORT_NAME_SHOWN", "NO_MODEL_STATED",
    "detection_vendors", "propose_deployment", "unread_proposal",
]

#: The most evidence lines a proposal carries.  A stack of the largest
#: declarable size, with a module line per member and a banner, fits;
#: a note says so when a longer list was cut.
MAX_EVIDENCE_LINES = 2 * MAX_DEPLOYMENT_MEMBERS + 8

#: The most port names ``missing_ports`` carries.  A few short lines of
#: port ranges expand to hundreds of thousands of names;
#: ``missing_port_count`` has the whole number.
MAX_MISSING_PORTS = 256

#: The most notes a detector's answer carries, and the longest one may
#: be.  A detector is asked to keep its notes short; this holds the
#: answer to that whether or not it does.
MAX_NOTES = 24
MAX_NOTE_LENGTH = 600
#: A port name repeated in the answer -- in ``missing_ports`` -- is
#: cut to this many characters.  A real one is a tenth of it.
MAX_PORT_NAME_SHOWN = 128


def _clipped(name: str, limit: int = MAX_PORT_NAME_SHOWN) -> str:
    """*name*, or its first *limit* characters and a mark that it
    was cut."""
    return name if len(name) <= limit else name[: limit - 1] + "\u2026"


def _port_of(name: str) -> str:
    """The port *name* rides on, if it is a sub-interface
    (``Ethernet1.2``); otherwise *name*."""
    from .canonical.port_names import split_unit

    unit = split_unit(name)
    return unit[0] if unit else name

logger = logging.getLogger(__name__)


def _aoss(raw_text: str) -> DetectedDeployment | None:
    from .codecs.aruba_aoss.deployment_detect import detect_deployment

    return detect_deployment(raw_text)


def _aoscx(raw_text: str) -> DetectedDeployment | None:
    from .codecs.aruba_aoscx.deployment_detect import detect_deployment

    return detect_deployment(raw_text)


def _cisco_iosxe(raw_text: str) -> DetectedDeployment | None:
    # One vendor id, two codecs: the CLI text is read, and the XML of
    # the NETCONF codec is answered with a note.
    from .codecs.cisco_iosxe_cli.deployment_detect import detect_deployment

    return detect_deployment(raw_text)


def _arista_eos(raw_text: str) -> DetectedDeployment | None:
    from .codecs.arista_eos.deployment_detect import detect_deployment

    return detect_deployment(raw_text)


def _mikrotik_routeros(raw_text: str) -> DetectedDeployment | None:
    from .codecs.mikrotik_routeros.deployment_detect import detect_deployment

    return detect_deployment(raw_text)


def _fortigate(raw_text: str) -> DetectedDeployment | None:
    from .codecs.fortigate_cli.deployment_detect import detect_deployment

    return detect_deployment(raw_text)


def _detectors() -> dict[str, Callable[[str], DetectedDeployment | None]]:
    """Vendor id to detector.

    Detector bodies import their codec module lazily so this module
    stays importable without the codec packages.  A detector reads
    what a config STATES; it must not infer a model from the shape or
    number of the port names — that is the guess this feature exists
    to replace.
    """
    return {
        "aruba_aoss": _aoss, "aruba_aoscx": _aoscx, "cisco_iosxe": _cisco_iosxe,
        "arista_eos": _arista_eos, "mikrotik_routeros": _mikrotik_routeros,
        "fortigate": _fortigate,
    }


def detection_vendors() -> list[str]:
    """Vendor ids a detector exists for, sorted."""
    return sorted(_detectors())


#: Vendors whose configurations do not state the model of their
#: device, so that no detector has a line to read.  Measured on every
#: committed input of each: no line names a model or a part number of
#: a family of the vendor.  A detector must not read a hostname or a
#: comment that happens to hold one, and must not infer a model from
#: the port names.  For these the proposal's note says that the config
#: does not state the device, not that a detector is still to come.
#: A vendor leaves this set when a form of its configuration that
#: states the hardware is found, and a detector for it is written.
NO_MODEL_STATED: frozenset[str] = frozenset({
    "cisco_iosxr", "cisco_nxos", "dell_os10", "juniper_junos",
})


def _mode_for(family: FamilyDef, fabric: str) -> tuple[str | None, str]:
    """The family mode a config in *fabric* is in, and a note.

    The note is the reason when no mode is returned; with a mode, it
    is empty, or says that the family's one stacking mode does not go
    by the stanza's word (in its name or its label).

    A config that is in a stacking mode names its ports with a member
    id, so its mode is the family's mode that carries member ids; one
    that is not is the mode that carries none.  Where a family has more
    than one mode of the kind wanted, the config's own word for the
    fabric decides if a mode is named after it, and otherwise no mode
    is proposed.
    """
    wanted = [
        name for name, mode in family.modes.items()
        if (mode.member_ids is not None) == bool(fabric)
    ]
    if len(wanted) == 1:
        (only,) = wanted
        label = family.modes[only].label
        if fabric and fabric.casefold() not in f"{only} {label}".casefold():
            # The family's one such mode does not go by the stanza's
            # word, in its name or in its label: a `stacking` stanza
            # that names a switch whose mode is `vsf`.  No device
            # prints that; the mode is still the only one there is, so
            # it is proposed and the mismatch is said.
            return only, (
                f"The config has a `{fabric}` stanza, and "
                f"{family.display()}'s one mode with stack members is "
                f"`{only}` ({label}), which is not called that.  The "
                f"proposal is in that mode; check that the text is from "
                f"one device."
            )
        return only, ""
    if fabric in wanted:
        return fabric, ""
    state = f"in `{fabric}` mode" if fabric else "not in a stacking mode"
    if not wanted:
        return None, (
            f"The config is {state}, and {family.display()} has no "
            f"deployment mode of that kind (modes: {', '.join(family.modes)})."
        )
    return None, (
        f"The config is {state}; {family.display()} has more than one such "
        f"mode ({', '.join(wanted)}) and the config does not say which."
    )


def unread_proposal(
    codec: CodecBase, refusal: LimitExceeded, declared: bool = False,
) -> DeploymentProposal:
    """The answer to a request that was refused before any of the
    config was read: the server was busy, and the request's time ran
    out while it waited its turn.

    It proposes nothing, and its one note is the refusal -- why, and
    that the same request can be sent again.  Like every answer of
    this module it is an answer and not an error.

    Args:
        codec: The source codec the request named.
        refusal: What was raised where the request's scope was
            opened.
        declared: The request declared a device to check.  Its check
            is answered too, with nothing checked and the same reason,
            so that no client reads a missing check as one that was
            not asked for.
    """
    proposal = DeploymentProposal(
        vendor=codec.capabilities.vendor_id,
        notes=[f"Nothing was proposed: {refusal}"],
    )
    if declared:
        proposal.declared = DeclaredDeviceCheck(
            notes=[f"The declared device was not checked: {refusal}"],
        )
    return proposal


def propose_deployment(
    codec: CodecBase, raw_text: str, registry: DeviceModelRegistry,
    declared: Inventory | None = None,
) -> DeploymentProposal:
    """Propose the deployment *raw_text* came from.

    Args:
        codec: The source codec.  Its vendor selects the detector and
            the families a part number is looked up in.
        raw_text: The source configuration.
        registry: The loaded model families.
        declared: A device the operator declared for the source, as
            compiled.  It is checked against the port names the
            config uses as a proposal is, whatever was proposed, and
            the answer is :attr:`DeploymentProposal.declared` (the
            config is parsed once for both).  ``None``: nothing
            declared, and ``declared`` is ``None``.

    Returns:
        A proposal.  ``deployment`` is set — and can be sent as a plan
        request's ``source_deployment`` — only when every member the
        config names is a model some family describes, they share one
        family, the mode is not in doubt and the result compiles.
        Otherwise it is ``None`` and the FIRST of ``notes`` says what
        stood in the way; what the detector had to say about the lines
        it read comes after.  ``missing_ports`` lists port names the config uses that
        the proposed device does not have -- a sub-interface where it
        lacks the port the unit rides on (capped;
        ``missing_port_count`` is the whole number); ``consistent`` is
        ``True`` when there are none, and ``None`` when there was
        nothing to check: nothing was proposed, the config could not
        be parsed, it asks for more than the limits in force allow, or
        it names no port.  Never raises on any text: a detector that
        does is answered with a note, and so is a parser that refuses
        the text -- a refusal for size or time with a note that says
        what was large and the limit
        (:mod:`netcanon.migration.limits`).
    """
    reading = _Reading(codec, raw_text)
    proposal = _propose(codec, raw_text, registry, reading)
    if declared is not None:
        check = DeclaredDeviceCheck()
        _check_the_ports(check, reading, declared, _DECLARED)
        proposal.declared = check
    return proposal


def _propose(
    codec: CodecBase, raw_text: str, registry: DeviceModelRegistry,
    reading: _Reading,
) -> DeploymentProposal:
    """:func:`propose_deployment` without the declared device's check."""
    vendor = codec.capabilities.vendor_id
    proposal = DeploymentProposal(vendor=vendor)
    detector = _detectors().get(vendor)
    if detector is None:
        proposal.notes.append(
            f"A {vendor} configuration does not state the model of its "
            f"device, so no device is read from it; declare the device "
            f"yourself."
            if vendor in NO_MODEL_STATED else
            f"No detector reads the hardware lines of {vendor} "
            f"configurations yet; declare the device yourself."
        )
        return proposal
    try:
        detected = detector(raw_text)
    except LimitExceeded as exc:
        # Out of time is not "could not be read".
        proposal.notes.append(
            f"The hardware lines were not read: {exc}  Declare the device "
            f"yourself."
        )
        return proposal
    except Exception as exc:
        # The text is whatever was pasted.  A detector that cannot read
        # it has read nothing; that is an answer, not a server error.
        # The type only: the message can quote the config.
        logger.warning("deployment detector for %s raised %s", vendor, type(exc).__name__)
        proposal.notes.append(
            "The lines that state the hardware could not be read; declare "
            "the device yourself."
        )
        return proposal
    if detected is None:
        proposal.notes.append(
            "The config does not say which device it came from; declare "
            "the device yourself."
        )
        return proposal

    proposal.fabric = detected.fabric
    evidence = list(dict.fromkeys(detected.evidence))
    proposal.evidence = evidence[:MAX_EVIDENCE_LINES]
    kept = detected.notes[:MAX_NOTES]
    proposal.notes = [
        note if len(note) <= MAX_NOTE_LENGTH else note[: MAX_NOTE_LENGTH - 2] + " …"
        for note in kept
    ]
    proposal.stated = bool(detected.members)
    if not detected.members and not proposal.notes:
        # The detector's first note is why: a stanza that names no
        # member, a stack banner with no stanza.  A detector that says
        # nothing still gets a reason.
        proposal.notes.append(
            "The lines that state the hardware name no device's model; "
            "declare the device yourself."
        )
    # A list that was cut says so.
    if len(detected.notes) > len(kept):
        proposal.notes.append(
            f"{len(detected.notes) - len(kept)} more remark(s) about the "
            f"hardware lines are not shown."
        )
    if len(evidence) > MAX_EVIDENCE_LINES:
        proposal.notes.append(
            f"The config has {len(evidence)} hardware lines; the first "
            f"{MAX_EVIDENCE_LINES} are listed."
        )
    if not detected.members:
        return proposal
    if len(detected.members) > MAX_DEPLOYMENT_MEMBERS:
        # More devices than any declaration may list: not resolved one
        # by one, and not echoed back one by one.
        proposal.notes.insert(
            0,
            f"The config states {len(detected.members)} devices; a "
            f"deployment lists at most {MAX_DEPLOYMENT_MEMBERS}, so none can "
            f"be proposed.",
        )
        return proposal

    families: dict[str, FamilyDef] = {}
    members: list[DetectedMember] = []
    for member in detected.members:
        hit = registry.resolve(vendor, member.part)
        if hit is None:
            if member.part not in proposal.unknown_parts:
                proposal.unknown_parts.append(member.part)
            members.append(member)
            continue
        family, model = hit
        families[family.key] = family
        members.append(member.model_copy(update={"model": model.model}))
    proposal.members = members
    if proposal.unknown_parts:
        unknown = ", ".join(proposal.unknown_parts)
        proposal.notes.insert(
            0,
            f"No model family describes {unknown}, so no deployment can be "
            f"proposed.  A target profile for that device can be declared "
            f"instead, if one exists.",
        )
        return proposal
    if len(families) > 1:
        proposal.notes.insert(
            0,
            f"The members belong to different model families "
            f"({', '.join(families)}); no deployment can be proposed.",
        )
        return proposal

    (family,) = families.values()
    proposal.family = family.key
    mode_name, said = _mode_for(family, detected.fabric)
    if mode_name is None:
        proposal.notes.insert(0, said)
        return proposal
    if said:
        proposal.notes.append(said)
    proposal.mode = mode_name
    carries_ids = family.modes[mode_name].member_ids is not None
    try:
        spec = DeploymentSpec(
            mode=mode_name,
            members=[
                MemberSpec(
                    model=member.model,
                    id=member.id if carries_ids else None,
                    modules=dict(member.modules),
                )
                for member in members
            ],
        )
        inventory = compile_deployment(
            Deployment(vendor=vendor, **spec.model_dump()), registry,
        )
    except ValidationError as exc:
        # More members, or a longer name, than any declaration may
        # carry.  Pydantic's ``msg`` for each error and not its whole
        # text, which quotes the input.
        reasons = sorted({error["msg"] for error in exc.errors()})
        proposal.notes.insert(
            0,
            f"What the config states cannot be a deployment of "
            f"{family.display()}: {len(members)} member(s) stated; "
            f"{'; '.join(reasons)}.",
        )
        return proposal
    except DeploymentError as exc:
        proposal.notes.insert(
            0,
            f"What the config states does not compile as a deployment "
            f"of {family.display()}: {exc}",
        )
        return proposal
    proposal.deployment = spec
    proposal.inventory = inventory.summary()
    _check_the_ports(proposal, reading, inventory, _PROPOSED)
    return proposal


class _Reading:
    """The config, parsed when a check first needs it and not again:
    the proposal and the declared device are checked against the same
    text."""

    def __init__(self, codec: CodecBase, raw_text: str) -> None:
        self.codec = codec
        self.raw_text = raw_text
        self.refusal: LimitExceeded | None = None
        self._done = False
        self._tree = None

    def tree(self):
        """The parsed config, or ``None`` -- with :attr:`refusal` set
        when the text was refused for size or time."""
        from .canonical.intent import CanonicalIntent

        if not self._done:
            self._done = True
            try:
                tree = self.codec.parse(self.raw_text)
            except LimitExceeded as exc:
                self.refusal = exc
                tree = None
            except Exception:
                tree = None
            self._tree = tree if isinstance(tree, CanonicalIntent) else None
        return self._tree


class _Words:
    """How a check's notes name what was checked, and the causes they
    offer for a port name the device does not have."""

    def __init__(self, checked: str, device: str, causes: str) -> None:
        self.checked = checked
        self.device = device
        self.causes = causes


_PROPOSED = _Words(
    "the proposal", "the proposed device",
    "a module is fitted that the config does not state; the text is from "
    "more than one device; a name that is not a port of the hardware",
)
_DECLARED = _Words(
    "the declared device", "the declared device",
    "the config is from another device; a module is fitted that the "
    "declaration does not state; the text is from more than one device; "
    "a name that is not a port of the hardware",
)


def _check_the_ports(
    result: DeploymentProposal | DeclaredDeviceCheck, reading: _Reading,
    inventory: Inventory, words: _Words,
) -> None:
    """Check *inventory* against the port names the config in
    *reading* uses, as a translation with *inventory* declared for the
    source reads them: sets ``used_port_count``, ``missing_ports``,
    ``missing_port_count`` and ``consistent`` on *result*, or says in
    a note of *result* why it could not, in *words*."""
    # The check that makes a proposal worth more than a regex: the
    # ports the config actually uses should all be ports of the device
    # the config says it is.
    from .canonical.port_names import collect_hardware_port_names, factory_names
    from .port_mapping import why_the_names_do_not_say_which_port

    codec = reading.codec
    checked = words.checked[0].upper() + words.checked[1:]
    tree = reading.tree()
    if reading.refusal is not None:
        # Too large is not unreadable: say which, and the limit.
        result.notes.append(
            f"{checked} was not checked against the port names the "
            f"config uses: {reading.refusal}"
        )
        return
    if tree is None:
        result.notes.append(
            f"The config could not be parsed, so {words.checked} was not "
            f"checked against the port names it uses."
        )
        return
    # The names a translation with this device declared reads, read
    # the same way: a port the config gives a name of its own
    # (RouterOS: ``set [ find default-name=ether1 ] name=WAN``) is
    # found on the device by its factory name and known by the
    # config's.  Then the same collection, with the same folding.
    factory = factory_names(tree)
    own_names = [factory.known_as.get(name, name) for name in inventory.names()]
    names = set(own_names)
    named = collect_hardware_port_names(
        tree,
        classify=getattr(codec, "classify_port_name", None),
        always=own_names,
        fold=not getattr(codec, "port_names_case_sensitive", False),
    )
    # A sub-interface (``Ethernet1.2``) is a unit of a port, not a
    # port: the device has it where it has the port it rides on, as a
    # plan with devices declared reads it, and it is not counted as a
    # port of its own.  One the device lacks is listed by the name the
    # config uses, as the plan's ``off_inventory`` lists it.
    used = {_port_of(name) for name in named}
    result.used_port_count = len(used)
    if not used:
        # Nothing to check against is not a check that passed.
        result.notes.append(
            f"The config names no port, so {words.checked} could not be "
            f"checked against the port names it uses."
        )
        return
    why = why_the_names_do_not_say_which_port(
        inventory, factory.known_as, factory.looked_up_twice,
    )
    if why is not None:
        # A translation with this device declared pairs no port for
        # this reason, and no name can be said to be missing either.
        # The reason names what the config calls its ports, which has
        # no length of its own: the note is cut as a detector's are.
        note = (
            f"{checked} was not checked against the port names the "
            f"config uses: {why}.  A translation with this device "
            f"declared pairs no port by position either."
        )
        result.notes.append(
            note if len(note) <= MAX_NOTE_LENGTH else note[: MAX_NOTE_LENGTH - 2] + " …"
        )
        return
    missing = [name for name in named if _port_of(name) not in names]
    result.missing_port_count = len(missing)
    # A port name is the config's own text and has no length of its
    # own: each is cut to a length a list can be read at.
    result.missing_ports = [_clipped(name) for name in missing[:MAX_MISSING_PORTS]]
    result.consistent = not missing
    if missing:
        # This note is written here, after the detector's own were
        # capped: the names in it are cut short, so that it stays
        # within the same bound whatever the config calls a port.
        shown = ", ".join(_clipped(name, 32) for name in missing[:8])
        if len(missing) > 8:
            shown += f" and {len(missing) - 8} more"
        result.notes.append(
            f"The config uses {len(missing)} port name(s) "
            f"{words.device} does not have ({shown}).  Possible causes: "
            f"{words.causes}.  Check before relying on this."
        )
