"""
Adapter contract: :class:`CodecBase` + :class:`CapabilityMatrix`.

Every vendor adapter subclasses :class:`CodecBase` and ships:

    * ``name`` — unique, used as the adapter key in requests and URLs.
    * ``capabilities`` — a :class:`CapabilityMatrix` describing what
      paths the adapter can round-trip.
    * ``parse(raw)`` — convert a raw config string into an
      adapter-internal (Phase 0) or canonical-YANG-tree (Phase 0.5+)
      representation.
    * ``render(tree)`` — emit a raw config string from the tree.
    * ``render_warnings(tree)`` — optional: a warning for each thing
      ``render`` leaves out for a reason of the target's own, which
      the pipeline adds to the job (default: one for each local user
      with no password or with a password the target does not take,
      each SNMPv3 user and each RADIUS secret it cannot carry, for a
      codec that sets ``local_user_target_label``).
    * ``takes_password(hashed)``, ``refuses_snmpv3_user(user,
      source_vendor)``, ``refuses_radius_secret(server, source_vendor)``
      -- the questions ``render`` asks of a credential, which the
      default ``render_warnings`` asks of the same tree.
    * ``writes_disabled_user(user, source_vendor)`` -- optional: whether
      ``render`` writes an account the source holds disabled, and
      writes it disabled (default: no, and ``render`` is never handed
      one).
    * ``aggregate_written_for(lag_name)`` -- optional: whether
      ``render`` writes a LAG's members into an aggregate, which
      the default ``render_warnings`` asks before it says an
      active-backup LAG is written as a static aggregate (default:
      every LAG is).

The contract's key invariant is the round-trip::

    adapter.parse(adapter.render(tree)) == tree

for every tree in the adapter's supported subset.  Adapters must test
this explicitly; see ``tests/unit/migration/test_mock_adapter.py`` for
the reference pattern.

Thread-safety: adapters are instantiated fresh per call by the
registry; instances are stateless unless documented otherwise.
"""

from __future__ import annotations

import functools
from abc import ABC, abstractmethod
from collections.abc import Collection, Iterable
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from pydantic import ValidationError

from ...models.migration import CapabilityMatrix
from .._bonds import active_backup_warnings
from .._disabled_accounts import without_disabled_accounts
from .._global_table import without_the_name_of_the_global_table
from .._logins import login_hosts_warnings, remote_login_warnings
from .._long_numbers import first_long_run, first_long_run_line, parse_refused, render_refused
from .._one_line import first_control_character, first_line_break
from .._primary_address import primary_address_first
from .._radius_secrets import radius_secret_is_migratable, refused_secret_warning
from .._roles import (
    below_admin,
    below_admin_warnings,
    with_admins_only_where_the_role_is_one,
)
from .._route_distances import fill_unstated_distances
from .._routing_instances import one_record_per_name, with_one_record_per_name
from .._said import with_what_was_left_out
from .._snmp_clients import without_restricted_communities
from .._stated_twice import each_entry_once_said
from .._user_secrets import (
    empty_hash_warnings,
    holds_no_secret,
    is_migratable,
    unmigratable_hash_warnings,
)
from .._usm_keys import usm_warning
from ..limits import census, metered

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ..canonical.intent import CanonicalInterface
    from ..canonical.port_names import LoopbackToPlace, PortIdentity


class CodecError(Exception):
    """Base class for adapter-layer errors.

    Subclasses separate *parsing* failures (malformed input) from
    *rendering* failures (tree states the adapter cannot emit).  The
    pipeline stage layer translates these into ``MigrationJob``
    terminal-failure states.
    """


class ParseError(CodecError):
    """Raised by ``CodecBase.parse`` when the input cannot be understood.

    Attributes:
        path: Adapter-scoped location of the failure (e.g. line number,
            YAML xpath).  ``None`` when the adapter cannot pinpoint.
        snippet: Up to ~120 characters of the offending input, for
            display in the UI.
    """

    def __init__(
        self,
        message: str,
        *,
        path: str | None = None,
        snippet: str | None = None,
    ) -> None:
        super().__init__(message)
        self.path = path
        self.snippet = snippet


class RenderError(CodecError):
    """Raised by ``CodecBase.render`` when a tree cannot be emitted.

    Attributes:
        yang_path: xpath of the offending tree node; ``None`` when the
            adapter cannot pinpoint.
    """

    def __init__(
        self, message: str, *, yang_path: str | None = None
    ) -> None:
        super().__init__(message)
        self.yang_path = yang_path


def _validation_error_as_parse_error(
    codec_name: str, exc: ValidationError
) -> ParseError:
    """Convert a pydantic :class:`ValidationError` into a :class:`ParseError`.

    A codec's ``parse`` builds :class:`CanonicalIntent` models from the
    input.  When a *parsed* value violates a canonical field constraint —
    an HSRP group-id above ``group_id``'s ``le``, a VLAN id above 4094, an
    IPv4 prefix length above 32, a VRRP priority above 254, … — pydantic
    raises a raw ``ValidationError``.  That is unrepresentable-as-canonical
    INPUT, not a server fault, so every codec boundary surfaces it as the
    documented ``ParseError`` (see :meth:`CodecBase.parse`).  This keeps the
    contract uniform: HTTP routes return 400 instead of leaking a 500, the
    CLI reports a clean message instead of a pydantic traceback, and the
    sanitize / migrate services need no per-call ``ValidationError`` handling
    (the fix generalised from #229's single sanitize-boundary conversion).
    """
    errs = exc.errors()
    loc = ".".join(str(x) for x in errs[0]["loc"]) if errs else None
    detail = f"{loc}: {errs[0]['msg']}" if errs else str(exc)
    return ParseError(
        f"{codec_name}: input could not be represented as a valid "
        f"canonical config ({detail})",
        path=loc,
    )


#: Canonical catalogue of adapter input formats.  Short strings so they
#: can be used as HTML ``data-*`` attribute values; the UI maps them to
#: human-readable descriptions.  Add new values sparingly.
INPUT_FORMATS = frozenset({
    "xml-netconf",      # OpenConfig NETCONF <get-config> payload (Cisco IOS-XE)
    "xml-opnsense",     # OPNsense config.xml
    "xml-panos",        # Palo Alto PAN-OS XML (reserved — no adapter yet)
    "cli-ios",          # `show running-config` text — Cisco IOS-XE
    "cli-arista",       # Arista EOS `show running-config` text
    "cli-aruba-aoss",   # ArubaOS-Switch `show running-config` text
    "cli-fortigate",    # FortiGate CLI `config` blocks
    "cli-mikrotik",     # MikroTik `/export` text
    "cli-junos-set",    # Junos `show configuration | display set` text
    "cli-nxos",         # Cisco NX-OS `show running-config` text
    "cli-iosxr",        # Cisco IOS-XR `show running-config` text
    "cli-aoscx",        # Aruba AOS-CX `show running-config` text
    "cli-vyos",         # VyOS config.boot / `show configuration` curly-brace text
    "cli-dellos10",     # Dell SmartFabric OS10 `show running-configuration` text
    "json-flat",        # flat {"xpath": "value"} JSON — the mock adapter
    "unknown",          # experimental adapter with no declared format
})


class CodecBase(ABC):
    """Abstract base class all vendor adapters subclass.

    Minimal contract — subclasses may add helper methods freely.  The
    registry invokes the zero-arg constructor so adapters that need
    configuration should read it from their module-level globals or
    accept ``**kwargs`` with defaults.

    Attributes:
        name: Class-level registration key.  Must be unique across the
            registry and stable across releases.
        version_hint: Optional vendor OS version this adapter targets
            (e.g. ``"17.x"`` for Cisco IOS-XE 17.x).  DISPLAY-ONLY — surfaced
            in the /migrate codec catalogue; nothing reads it to gate parse
            or render.  Where a codec does vary output by OS version it reads
            the parsed ``CanonicalIntent.source_version`` at render time (see
            the MikroTik RouterOS-6 NTP dialect), not this hint.  There is no
            version-scoped ``CapabilityMatrix``.
        input_format: Short catalogue tag describing what ``parse()``
            expects.  Used by the UI to (a) show a human-readable hint
            on the /migrate page, (b) provide a matching placeholder,
            and (c) filter the stored-config dropdown to files the
            source adapter can actually parse.  Must be one of
            :data:`INPUT_FORMATS`; default is ``"unknown"`` so adapters
            under development don't break the UI.
    """

    #: Unique registry key.  Subclasses MUST override.
    name: ClassVar[str]

    #: Optional human-readable OS version hint for UI display.
    version_hint: ClassVar[str | None] = None

    #: Catalogue tag for the input format ``parse()`` accepts.
    input_format: ClassVar[str] = "unknown"

    #: Direction capability.  ``"bidirectional"`` (default) means the
    #: codec can both parse AND render.  ``"parse_only"`` means render()
    #: raises NotImplementedError — the UI should only offer the codec as
    #: a SOURCE, never as a TARGET.  ``"render_only"`` is the reverse.
    direction: ClassVar[Literal["bidirectional", "parse_only", "render_only"]] = (
        "bidirectional"
    )

    #: Certainty tier (see translator-plans.txt "Certainty Model").
    #:   ``"certified"``     — round-trip tested against ≥3 real captures.
    #:   ``"best_effort"``   — tested against synthetic samples only.
    #:   ``"experimental"``  — parse-only or incomplete; human review needed.
    certainty: ClassVar[Literal["experimental", "best_effort", "certified"]] = (
        "experimental"
    )

    #: Which canonical intent model this codec's tree shape targets.
    #: Default ``"openconfig-lite"`` covers the L2/L3 subset we support;
    #: a firewall canonical model (``"netcanon-firewall-ext"`` etc.) would
    #: extend this Literal when those codecs land.
    canonical_model: ClassVar[Literal["openconfig-lite"]] = "openconfig-lite"

    #: Whether this codec is INTERNAL (test/reference) and must not be
    #: offered on user-facing surfaces — the target dropdown, the sanitize
    #: source list, or source auto-detection.  The ``mock`` reference
    #: adapter sets this ``True``; every shipped vendor codec leaves it
    #: ``False``.  Filtered by
    #: :func:`netcanon.migration.codecs.registry.list_public_codecs`.
    hidden: ClassVar[bool] = False

    #: The target's name in the review line written in place of a local
    #: user, for a codec that renders local users (``None`` for one
    #: that renders none).  Every such renderer writes a review line,
    #: never the account, for a user that holds no password
    #: (:func:`netcanon.migration._user_secrets.holds_no_secret`) or a
    #: password it does not take (:meth:`takes_password`); the default
    #: :meth:`render_warnings` says so under this name, and of each
    #: SNMPv3 user and RADIUS secret it cannot carry.
    local_user_target_label: ClassVar[str | None] = None

    #: Whether :meth:`render` writes, in place of an account whose login
    #: a remote server checks, the account's own lines as comments
    #: (FortiOS, whose own statements they are).  Every renderer of local
    #: users writes a review line for such an account and never the
    #: account (:mod:`netcanon.migration._logins`); the default
    #: :meth:`render_warnings` says which of the two is in the output.
    gives_remote_login_lines: ClassVar[bool] = False

    #: How many networks an account may log in from
    #: (``CanonicalLocalUser.allowed_from``) :meth:`render` writes;
    #: ``None`` for no such bound.  A codec that writes some leaves an
    #: account of more out, under a review line
    #: (:func:`netcanon.migration._logins.format_login_hosts_comment`).
    #: One that writes none (0) writes the account without its limit, so
    #: it is let in from anywhere.  The default :meth:`render_warnings`
    #: says each account whose limit is not in the output
    #: (:meth:`keeps_login_hosts`).
    login_hosts_held: ClassVar[int | None] = 0

    #: Whether :meth:`render` writes RADIUS servers, each with its
    #: shared secret where
    #: :func:`netcanon.migration._radius_secrets.radius_secret_is_migratable`
    #: says the target can use it, and with a review line in its place
    #: where not (the server is kept).  :meth:`refuses_radius_secret`
    #: asks the same question.
    writes_radius_servers: ClassVar[bool] = False

    def writes_snmp_clients_of(self, clients: list[str]) -> bool:
        """Whether :meth:`render` writes *clients*, the networks a
        community's queries are answered from
        (``CanonicalSNMPCommunity.clients``).

        No list, unless a codec says otherwise: FortiOS writes a list of
        IPv4 networks, RouterOS a list of one IPv4 network, VyOS any list
        that is not empty.  A community whose list is
        not written is left out of the tree :meth:`render` is handed,
        never written open to every host, and the codec declares
        unsupported each path of a list it does not write
        (:mod:`netcanon.migration._snmp_clients`).

        Args:
            clients: A community's list; never ``None`` (a community any
                host may query has no list to write).

        Returns:
            ``True`` where the output states the list.
        """
        del clients
        return False

    def writes_disabled_user(self, user: Any, source_vendor: str) -> bool:
        """Whether :meth:`render` writes *user*, an account the source
        holds disabled (``CanonicalLocalUser.disabled``), and writes it
        disabled.

        None, unless a codec says otherwise: RouterOS, OPNsense and VyOS
        write an account of their own platform.  An account that is not
        written so is left out of the tree :meth:`render` is handed,
        never written open, and a row counts it
        (:mod:`netcanon.migration._disabled_accounts`).

        Args:
            user: The account; its ``disabled`` is set.
            source_vendor: The tree's ``source_vendor``.

        Returns:
            ``True`` where the output has the account, disabled.
        """
        del user, source_vendor
        return False

    #: What :meth:`render` writes for a LAG the tree holds as an
    #: ``active-backup`` bond (:mod:`netcanon.migration._bonds`):
    #: ``"itself"`` where the platform has such a bond, ``"static"``
    #: where it writes a static aggregate in its place, with a review
    #: line beside it and a warning in the job (the default
    #: :meth:`render_warnings`), and ``"nothing"`` where it writes no
    #: LAG at all.  ``tests/unit/migration/test_a_bond_needs_of_its_peer.py``
    #: renders such a LAG onto every public codec and reads it back.
    active_backup_written_as: ClassVar[Literal["itself", "static", "nothing"]] = "static"

    #: Human-readable description of what :meth:`parse` expects.  Shown
    #: in the /migrate UI's format-hint banner.  One short paragraph,
    #: no line breaks — the UI wraps as needed.  Empty string means
    #: "fall back to generic help text".
    description: ClassVar[str] = ""

    #: Minimal working sample of this codec's input format.  Used by
    #: the /migrate UI's "Load sample" button to populate the textarea.
    #: Empty string means "no sample available" (button becomes inert).
    #: Keep samples small and sanitised — no real IPs, credentials,
    #: or identifiable device serials.
    sample_input: ClassVar[str] = ""

    #: File extension (without the dot) to offer when the UI downloads
    #: this codec's rendered output.  Empty string defaults to ``"cfg"``
    #: at the UI layer.  Examples: ``"xml"``, ``"rsc"``, ``"json"``.
    output_extension: ClassVar[str] = ""

    #: Whether this codec renders VLAN SVIs by absorbing L3 state
    #: (IP address, description) **into the VLAN stanza itself** rather
    #: than as a distinct ``interface Vlan<N>`` port.  Aruba AOS-S does
    #: this (``vlan 11 / ip address X Y / exit``); other codecs (Cisco,
    #: MikroTik, OPNsense, FortiGate) keep VLAN interfaces as
    #: standalone named entities.
    #:
    #: Consumed by the cross-vendor port-name translator in
    #: :mod:`netcanon.migration.canonical.port_names`: when the target
    #: codec absorbs SVIs, the orchestrator suppresses the "no native
    #: representation" warning for ``kind="svi"`` identities.  The
    #: L3 data still reaches the target via the VLAN stanza render
    #: path — there's just no port-name to rename.
    absorbs_svi_into_vlan: ClassVar[bool] = False

    #: Canonical categories this codec does NOT round-trip.  Populates
    #: the rename-modal's per-pane compatibility banner so operators
    #: see up-front that a given override pane will have no effect on
    #: the target.  Names must match the per-pane rail categories
    #: (currently: ``"ports"``, ``"vlans"``, ``"local_users"``;
    #: extends with SNMP + RADIUS as those panes ship).
    #:
    #: Empty default means "codec round-trips every category that
    #: reaches the canonical tree".  Codecs whose parse() never
    #: populates ``intent.local_users`` (and therefore whose render()
    #: can't emit user stanzas) list ``"local_users"`` here; the UI
    #: uses that to surface an amber warning on the affected pane.
    #:
    #: This is a DECLARATIVE hint, not a gate — the pipeline still
    #: runs the override transform; the rename map still populates
    #: the job response.  What's missing is the render: the rewritten
    #: users vanish from output because the codec has no emit path.
    #: Option A (wiring the parse + render paths for these categories)
    #: is tracked as follow-up work and will clear the declarations
    #: from the affected codec classes when shipped.
    unsupported_rename_categories: ClassVar[frozenset[str]] = frozenset()

    #: Whether a name that differs from an interface's only in letter
    #: case can be ANOTHER interface on this platform.
    #:
    #: ``True`` where an operator chooses interface names as free text
    #: and the platform keeps them apart by case: FortiOS (``DMZ``
    #: beside a port ``dmz``), RouterOS.
    #:
    #: ``False`` where the device reads two spellings as one interface
    #: (IOS, EOS, AOS-S: ``1/a1`` is the port ``1/A1``) — and also
    #: where every interface name is chosen by the system and is
    #: lower-case (Junos, VyOS, OPNsense).  Names there are
    #: case-sensitive, and that is the wrong question: ``GE-0/0/2`` is
    #: never a second interface, it is ``ge-0/0/2`` misspelt, and has
    #: to be seen as the same port.
    #:
    #: Read by model-to-model port mapping, which compares the name
    #: every interface ended on, and by the port translator itself
    #: (``translate_port_names``) on every translation: the source's
    #: flag to tell two source ports on one target from one source
    #: name written in two cases, and to take a rename-map key in
    #: another letter case for the name the config uses; the target's
    #: to decide whether two final names are one place.  There is no
    #: safe default.  ``False`` on a platform where
    #: case tells two interfaces apart merges an operator's own
    #: interface into a port, in a job that reports success -- and takes
    #: a true "multiple source ports" line off an ordinary translation;
    #: ``True`` on one where it does not lets an override pass beside
    #: the port it misspells.  So every codec states its own
    #: (``test_the_codecs_say_which_they_are`` fails for one that
    #: leaves it to the value below).
    port_names_case_sensitive: ClassVar[bool] = False

    #: This platform finds a port by a FACTORY name that is not the
    #: name an operator may give it, and its renderer writes that
    #: lookup from ``CanonicalInterface.default_name`` (RouterOS:
    #: ``set [ find default-name=ether1 ] name=WAN``).
    #:
    #: Read by model-to-model port mapping.  For such a target every
    #: port the mapping placed that the config has an interface for
    #: has its factory name set to the port of the declared target it
    #: is on, whatever vendor the config came from — otherwise a port
    #: an operator names is looked up by that name, which no device
    #: has.  The rendered output is then parsed again with this
    #: codec, so its parser must return ``default_name`` for the
    #: lookup its renderer writes.  ``False`` where a port has one
    #: name, which is every other platform that ships.
    ports_keep_a_factory_name: ClassVar[bool] = False

    #: This platform's sub-interface is NAMED by its 802.1Q tag: the
    #: number after the dot is the VLAN the device carries on it, and
    #: there is no tag apart from it (VyOS ``vif 200`` is ``eth1.200``
    #: and carries VLAN 200).
    #:
    #: Read by the port translator
    #: (:func:`~netcanon.migration.canonical.port_names.translate_port_names`).
    #: Across vendors a sub-interface goes where its port goes; onto
    #: such a target one with a tag goes as ``<port>.<tag>``, not
    #: ``<port>.<unit>`` -- written with its unit number, a Junos
    #: ``unit 100 vlan-id 200`` carried VLAN 100.  And by the VLAN pass
    #: (:func:`~netcanon.migration.canonical.vlan_names.translate_vlan_ids`),
    #: which renames such a sub-interface when a VLAN map moves its tag.
    #: ``False`` where the
    #: number in a sub-interface's name is free and the tag is a line
    #: of its own (``encapsulation dot1Q``, ``vlan-id``, ``set
    #: vlanid``), which is every other platform that ships;
    #: ``test_a_sub_interface_onto_vyos.py`` holds the codecs that say
    #: ``True`` to a set typed by hand.
    units_are_named_by_their_tag: ClassVar[bool] = False

    #: The highest number a sub-interface of this platform carries after
    #: its dot, where the vendor's own reference states one; ``None``
    #: where no bound is established here.
    #:
    #: Read by the port translator
    #: (:func:`~netcanon.migration.canonical.port_names.goes_by_its_tag`).
    #: Across vendors a sub-interface numbered above it goes where its
    #: port goes named by its 802.1Q tag, which is at most 4094 (of two
    #: tags, its inner tag: ``port_names.unit_tags``); one with
    #: no tag is not sent after its port, and holds the job as a name
    #: the translator did not place.  Sent with its own number, an IOS-XE
    #: ``GigabitEthernet0/0/1.20000`` was a Junos ``unit 20000``, a
    #: number Junos does not give a unit, in a job that said
    #: ``completed``.  ``test_a_unit_the_target_cannot_number.py`` holds
    #: the codecs that state one to a table typed by hand.
    largest_unit: ClassVar[int | None] = None

    #: This platform's VLAN is called by its name, which is the label an
    #: operator reads: the renderer writes ``CanonicalVlan.name`` and,
    #: save on Junos, nothing of ``.description`` (IOS-XE, NX-OS, EOS
    #: and AOS-S ``name``, Junos ``set vlans <name>`` with its
    #: ``description`` beside it, the one ``description`` of an OS10
    #: ``interface vlan``).  Where a VLAN's name is only the name of an
    #: interface of the config, or empty, and it has a description, the
    #: description is written as its name
    #: (:mod:`netcanon.migration._vlan_labels`): applied by
    #: ``run_plan`` after the transforms, judged by the interfaces of
    #: the tree as it was parsed, and by the render boundary below.
    #: ``False`` where the VLAN has a label of its own (OPNsense,
    #: AOS-CX), where its name is an interface name other
    #: lines refer to (FortiOS, RouterOS), or where no VLAN name is
    #: written; ``test_a_vlan_label_is_its_name.py`` names each codec
    #: that leaves it ``False`` and why.
    vlans_have_only_a_name: ClassVar[bool] = False

    #: This platform writes a VLAN interface on the interface it rides
    #: on (``CanonicalInterface.vlan_parent``): RouterOS ``interface=``
    #: under ``/interface vlan``, FortiOS ``set interface``, OPNsense a
    #: ``<vlan>``'s ``<if>``.  Where ``False``, a VLAN interface on a
    #: bridge, a zone or another VLAN interface is written on no parent,
    #: and where no port of the tree carries its VLAN either, the job
    #: says so and is ``partial``
    #: (:mod:`netcanon.migration._vlan_parents`).
    #: ``test_a_vlan_parent_lost_is_said.py`` holds the flag to what
    #: each renderer's output gives back to its own parser.
    writes_vlan_parent: ClassVar[bool] = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Wrap each subclass's ``parse`` at the class boundary so a pydantic
        ``ValidationError`` raised while building a canonical model surfaces
        as the documented :class:`ParseError` — never leaking to callers.

        This is the SINGLE uniform boundary that enforces ``parse``'s
        ``Raises: ParseError`` contract across every codec and every caller
        (the migrate pipeline, the cross-vendor mesh, sanitize, the CLI,
        tests) without each codec repeating a ``try/except ValidationError``.
        See :func:`_validation_error_as_parse_error` for the rationale.

        The same boundary is where what a config may make is counted
        (:mod:`netcanon.migration.limits`): each ``parse`` and each
        ``render`` runs inside a meter of its own, so a codec charges
        what it is about to make without being handed anything, the
        finished tree is counted whoever made it, and the length of
        every output is held to the limit.  A caller that opened no
        scope is counted against the standard limits.  A target that
        does not write the hosts a community's queries are answered
        from (``writes_snmp_clients_of``) is handed the tree without such
        a community (:mod:`netcanon.migration._snmp_clients`), and one
        that does not write an account the source holds disabled as
        disabled (``writes_disabled_user``) without such an account
        (:mod:`netcanon.migration._disabled_accounts`).  A text that
        holds a run of more digits than a number is read from is
        refused before any parser reads it, and a tree that holds one
        before any renderer does (:mod:`netcanon.migration._long_numbers`):
        every parser and renderer reads numbers from runs of digits,
        and Python reads none past its limit.  And on a
        target whose VLAN has only a name, the tree a ``render`` is
        handed has its VLAN labels as names first
        (``vlans_have_only_a_name``), whoever calls it.

        Applied only to a subclass that DEFINES ``parse`` (or ``render``)
        in its own body (inherited implementations are already wrapped on
        the class that defined them), and idempotent — re-decorating a
        class (e.g. under an ``importlib`` reload) never double-wraps.
        """
        super().__init_subclass__(**kwargs)
        cls._wrap_parse()
        cls._wrap_render()

    @classmethod
    def _wrap_parse(cls) -> None:
        raw_parse = cls.__dict__.get("parse")
        if raw_parse is None or getattr(raw_parse, "_nc_parse_wrapped", False):
            return

        @functools.wraps(raw_parse)
        def _wrapped_parse(self: CodecBase, raw: str) -> Any:
            codec_name = getattr(self, "name", None) or cls.__name__
            try:
                with metered("parse", codec_name):
                    # A number is read from a run of digits only up to
                    # Python's limit; past it a parser failed as a fault
                    # (`_long_numbers`).  Said in words, by line.
                    if isinstance(raw, str):
                        line = first_long_run_line(raw)
                        if line is not None:
                            raise ParseError(
                                parse_refused(codec_name, line),
                                path=f"line {line}", snippet="",
                            )
                    tree = raw_parse(self, raw)
                    # A trap host whose community is the first names
                    # none: one form for one statement, whichever
                    # grammar the host was read from.
                    snmp = getattr(tree, "snmp", None)
                    if snmp is not None and hasattr(snmp, "settle_trap_hosts"):
                        snmp.settle_trap_hosts()
                    # A VRF by whose name the platform calls its global
                    # table is that table, for a port as for a route
                    # (`_global_table`): ahead of every step that
                    # compares what one table holds.
                    without_the_name_of_the_global_table(tree, codec_name)
                    # A next hop that states no distance, beside one of
                    # its destination that states one, has its own
                    # platform's default: the backup stays the backup
                    # on every target (`_route_distances`).
                    fill_unstated_distances(tree, codec_name)
                    # A VRF stated in two stanzas is one VRF, as on
                    # the device: one record of each name
                    # (`_routing_instances`).
                    instances = getattr(tree, "routing_instances", None)
                    merged = one_record_per_name(instances) if instances else None
                    if merged is not None:
                        tree.routing_instances = merged
                    # What the tree holds, counted whoever made it: an
                    # expander that counts nothing is still held to
                    # the limits here, after the fact.
                    census(tree)
                    # An entry stated twice is one entry, as on the
                    # device: a route, an address, a server, a stanza
                    # entered again -- and a row says where
                    # (`_stated_twice`).  After the count, which is of
                    # what the parser made.
                    each_entry_once_said(tree)
                    # Which of a port's addresses is the primary one is
                    # said one way: it is the first, and the others are
                    # marked (`_primary_address`).  After an address
                    # stated twice is one: marked first, its second
                    # entry was no longer the same as its first.
                    primary_address_first(tree, codec_name)
                    return tree
            except ValidationError as exc:
                raise _validation_error_as_parse_error(codec_name, exc) from exc

        _wrapped_parse._nc_parse_wrapped = True  # type: ignore[attr-defined]
        cls.parse = _wrapped_parse  # type: ignore[assignment]

    @classmethod
    def _wrap_render(cls) -> None:
        raw_render = cls.__dict__.get("render")
        if raw_render is None or getattr(raw_render, "_nc_render_wrapped", False):
            return

        @functools.wraps(raw_render)
        def _wrapped_render(self: CodecBase, tree: Any) -> str:
            codec_name = getattr(self, "name", None) or cls.__name__
            with metered("render", codec_name) as meter:
                # No value is written on more than one line: a renderer
                # puts a value into its line as it stands, and the text
                # after a break is a command of its own (`_one_line`).
                # The pipeline wrote every value on one line already;
                # this is for a caller that did not.
                where = first_line_break(tree)
                if where is not None:
                    raise RenderError(
                        f"{codec_name}: a value of the tree ({where}) holds a "
                        "line break, and no value is written on more than "
                        "one line"
                    )
                # Nor with a control character, which a terminal acts on.
                where = first_control_character(tree)
                if where is not None:
                    raise RenderError(
                        f"{codec_name}: a value of the tree ({where}) holds a "
                        "control character, and no value is written with one"
                    )
                # Nor with a run of more digits than a number is read
                # from: renderers read numbers from names (`_long_numbers`).
                where = first_long_run(tree)
                if where is not None:
                    raise RenderError(render_refused(codec_name, where))
                # A community only the hosts it lists may query is left
                # out where the target has no form for the list: written
                # without it, it would answer every host (`_snmp_clients`).
                tree = without_restricted_communities(
                    tree, self.writes_snmp_clients_of,
                )
                # And an account the source holds disabled where the
                # target does not write it disabled: written without the
                # flag, it would be open (`_disabled_accounts`).
                tree = without_disabled_accounts(
                    tree, self.writes_disabled_user,
                )
                # Nor is an account its role limits written as another
                # platform's administrator (`_roles`).
                tree = with_admins_only_where_the_role_is_one(tree, self)
                if self.vlans_have_only_a_name:
                    from .._vlan_labels import vlan_labels_as_names

                    tree = vlan_labels_as_names(tree)
                # One record of each VRF's name, whoever made the
                # tree: a renderer that writes what belongs to a VRF
                # under each record of its name wrote it once a
                # record (`_routing_instances`).
                tree = with_one_record_per_name(tree)
                rendered = raw_render(self, tree)
                # An interface the port translator left out, for a name
                # another has in the output, is said there (`_said`).
                left_out = getattr(tree, "_left_out", None)
                if left_out and isinstance(rendered, str):
                    rendered = self.comments_placed(
                        with_what_was_left_out(rendered, left_out, codec_name),
                    )
                if isinstance(rendered, str):
                    meter.settle("text", len(rendered))
                return rendered

        _wrapped_render._nc_render_wrapped = True  # type: ignore[attr-defined]
        cls.render = _wrapped_render  # type: ignore[assignment]

    @property
    @abstractmethod
    def capabilities(self) -> CapabilityMatrix:
        """Return the adapter's :class:`CapabilityMatrix`.

        May be constructed fresh on each call (for adapters whose
        capabilities depend on discovered device state) or cached at
        class level.
        """

    @abstractmethod
    def parse(self, raw: str) -> Any:
        """Parse *raw* config text into a tree.

        Phase 0 treats the tree as adapter-internal.  Phase 0.5+
        migrates to a canonical libyang-validated tree.

        Raises:
            ParseError: When *raw* cannot be parsed.
            LimitExceeded: When *raw* asks for more than the limits in
                force allow, or the request's time ran out while it
                was read (:mod:`netcanon.migration.limits`).  Raised
                by the boundary and by the places that count, not
                by a codec's own code.
        """

    @abstractmethod
    def render(self, tree: Any) -> str:
        """Render *tree* back into raw config text.

        The inverse of :meth:`parse`.  The round-trip invariant
        ``parse(render(tree)) == tree`` MUST hold for every tree in
        the adapter's supported subset.

        Raises:
            RenderError: When *tree* contains a construct the adapter
                cannot render into valid config.  Note most
                target-unsupported paths are NOT raised here — they are
                omitted from the output and surfaced as a ``block`` in
                the :class:`ValidationReport` (a ``partial`` job).
                ``RenderError`` is reserved for a tree the adapter
                genuinely cannot serialise.  Also raised, for every
                codec and before its own code runs, when a value of
                *tree* holds a line break or a control character: no
                value is written on more than one line, nor with a
                character a terminal acts on
                (:mod:`netcanon.migration._one_line`).
            LimitExceeded: When the output is longer than the limit in
                force (:mod:`netcanon.migration.limits`).
        """

    def comments_placed(self, rendered: str) -> str:
        """*rendered*, whose last lines are comments, with each comment
        where the target reads one: at the end, unless a codec knows
        better (VyOS takes none after its last node)."""
        return rendered

    def render_warnings(self, tree: Any) -> list[str]:
        """The job's warnings for what :meth:`render` will leave out of
        *tree*, or write otherwise than it stands, for a reason of the
        target's own.

        Read from the same tree the renderer is given, by the same
        code that decides, so that the two agree: the renderer has no
        channel of its own for a warning, and what it writes in place
        of a record (a ``review:`` comment) is in the output only.
        The pipeline calls it just before :meth:`render`.  One
        channel there is: a review line the renderer makes through
        :func:`netcanon.migration._said.review` is said by the
        pipeline as the renderer makes it
        (:func:`netcanon.migration._said.said_while_rendering`), and
        is not repeated here.

        Returns:
            One sentence a record, naming it and never a secret of it.
            The default, where :attr:`local_user_target_label` is set:
            one for each account whose login a remote server checks
            (:func:`netcanon.migration._logins.remote_login_warnings`),
            which none of the next three speaks of again; one for each
            account that may log in from some hosts only and is not in
            the output with that limit (:meth:`keeps_login_hosts`,
            :func:`netcanon.migration._logins.login_hosts_warnings`);
            one for each local user that holds no password
            (:func:`netcanon.migration._user_secrets.empty_hash_warnings`),
            and one for each account a target with no role below an
            administrator leaves out
            (:func:`netcanon.migration._roles.below_admin_warnings`);
            then one for each active-backup LAG, where
            :attr:`active_backup_written_as` is ``"static"`` and
            :meth:`aggregate_written_for` says the LAG is written
            (:func:`netcanon.migration._bonds.active_backup_warnings`).
            Between the two, where the label is set: one for each user
            whose password :meth:`takes_password` refuses
            (:func:`netcanon.migration._user_secrets.unmigratable_hash_warnings`),
            and :meth:`credential_warnings`.
        """
        warnings: list[str] = []
        label = self.local_user_target_label
        if label:
            every = getattr(tree, "local_users", None) or []
            users = [u for u in every if u.remote_login is None]
            warnings += (
                remote_login_warnings(
                    every, label, lines_given=self.gives_remote_login_lines,
                )
                + login_hosts_warnings(
                    (
                        user for user in every
                        if not self.keeps_login_hosts(
                            user, getattr(tree, "source_vendor", ""),
                        )
                    ),
                    label, held=self.login_hosts_held,
                )
                + empty_hash_warnings(users, label)
                + unmigratable_hash_warnings(users, label, self.takes_password)
                + below_admin_warnings(
                    users, getattr(tree, "source_vendor", ""), self.name, label,
                )
                + self.credential_warnings(tree, label)
            )
        if self.active_backup_written_as == "static":
            warnings += active_backup_warnings(
                lag for lag in getattr(tree, "lags", None) or []
                if self.aggregate_written_for(getattr(lag, "name", ""))
            )
        return warnings

    def notices(self, tree: Any) -> list[str]:
        """What the operator is told of an output that has lost nothing:
        the job's warnings that do not hold it ``partial``.

        Read from the tree the renderer was given, after
        :meth:`render`.  What the output leaves out or writes otherwise
        belongs in :meth:`render_warnings` or in a review line.

        Returns:
            One sentence each.  The default has none.
        """
        return []

    def statements_of_the_groups(self, tree: Any) -> Collection[tuple[str, ...]]:
        """The statements of the source's applied configuration groups that
        the output has as the source states them, each its words, or whose
        loss the output says.  The pipeline asks it where a parser noted
        something that is lost unless such a statement is written
        (:mod:`._lost_statements`).

        Returns:
            The default has none: the target writes no group.
        """
        return ()

    #: Whether :meth:`render` takes a VLAN out of service that the source
    #: has out of service, or says in a review line that it does not.
    #: Where it does neither the pipeline makes a row of each
    #: (:mod:`._vlan_service`).
    writes_vlans_out_of_service: ClassVar[bool] = False

    def clients_left_out(self, iface: CanonicalInterface) -> Collection[str]:
        """The families (``"ipv4"``, ``"ipv6"``) in which *iface* may take
        its address from the network, by a DHCP client or from a router's
        advertisements, and :meth:`render` neither writes a client nor says
        that it does not.  The pipeline makes a row of each interface that
        loses one (:mod:`._lost_clients`).

        Args:
            iface: An interface of the tree to render.

        Returns:
            The default has none: the target writes both, or names in a
            comment line the one it does not write.
        """
        return ()

    def keeps_login_hosts(self, user: Any, source_vendor: str) -> bool:
        """Whether the networks *user* may log in from are in what
        :meth:`render` writes: the target has room for them
        (:attr:`login_hosts_held`), and the account is written, or its
        own lines are, as comments (:attr:`gives_remote_login_lines`).

        An account left out under a review line is one somebody adds on
        the device by hand, and nothing in that line says the source had
        a limit.

        Args:
            user: A local user of the tree.
            source_vendor: The tree's ``source_vendor``.
        """
        if self.login_hosts_held is not None and (
            len(user.allowed_from) > self.login_hosts_held
        ):
            return False
        if user.remote_login is not None:
            return self.gives_remote_login_lines
        return (
            not holds_no_secret(user.hashed_password)
            and self.takes_password(user.hashed_password)
            and not below_admin(user, source_vendor, self.name)
        )

    def takes_password(self, hashed: str) -> bool:
        """Whether :meth:`render` writes a local user's password as the
        tree holds it (one that holds a password at all).

        The default is the shared policy,
        :func:`netcanon.migration._user_secrets.is_migratable` for this
        codec's name, which every renderer of local users asks; a
        renderer that asks otherwise says so here (Junos).  Where it
        returns ``False`` the renderer writes a review line in place of
        the account, and the default :meth:`render_warnings` a warning.
        """
        return is_migratable(hashed, self.name)

    def refuses_snmpv3_user(self, user: Any, source_vendor: str) -> bool:
        """Whether :meth:`render` writes a review line in place of an
        SNMPv3 user, because a key of it cannot be carried to this
        target (:mod:`netcanon.migration._usm_keys`).

        ``False`` by default: a codec whose renderer writes SNMPv3
        users answers with the function its renderer asks.
        """
        return False

    def refuses_radius_secret(self, server: Any, source_vendor: str) -> bool:
        """Whether :meth:`render` writes a RADIUS server without its
        shared secret, with a review line in its place
        (:mod:`netcanon.migration._radius_secrets`): where
        :attr:`writes_radius_servers` is set and the target cannot use
        the secret.
        """
        return (
            self.writes_radius_servers
            and bool(server.key)
            and not radius_secret_is_migratable(server.key, source_vendor, self.name)
        )

    def credential_warnings(self, tree: Any, target_label: str) -> list[str]:
        """One warning for each SNMPv3 user :meth:`refuses_snmpv3_user`
        refuses and each RADIUS secret :meth:`refuses_radius_secret`
        refuses, under *target_label*: each is a review line of the
        output and nothing else.  Names the record, never a secret."""
        source_vendor = getattr(tree, "source_vendor", "") or ""
        snmp = getattr(tree, "snmp", None)
        said = [
            usm_warning(user, source_vendor, target_label)
            for user in (getattr(snmp, "v3_users", None) or [])
            if self.refuses_snmpv3_user(user, source_vendor)
        ]
        said += [
            refused_secret_warning(server.host, server.key, target_label)
            for server in getattr(tree, "radius_servers", None) or []
            if self.refuses_radius_secret(server, source_vendor)
        ]
        return said

    def keeps_apart(self, port_name: str) -> bool:
        """Whether the platform keeps the port named *port_name* apart from
        the ports it forwards between by itself, with no VRF stated for it.

        The validation then does not count a VRF that holds that one port
        and nothing else as lost
        (:func:`netcanon.migration._routing_instances.without_vrfs_kept_apart`).
        The default is False.

        Args:
            port_name: A port's name on this platform.

        Returns:
            True for the management port of such a platform.
        """
        return False

    def aggregate_written_for(self, lag_name: str) -> bool:
        """Whether :meth:`render` writes the member ports of the LAG
        named *lag_name* into an aggregate.

        The warning for an active-backup LAG says it is written as a
        static aggregate (:meth:`render_warnings`), which is true only
        of a LAG the renderer writes.  The default is True: the
        renderer writes every LAG of the tree.  A renderer that writes
        a member's aggregate line only for a LAG whose name it reads
        (EOS, OS10), or only for one whose name ends in the number of
        its aggregate (IOS-XE CLI, NX-OS, IOS XR, AOS-CX), answers
        from the same rule it renders by, and
        a LAG it writes no aggregate for -- a name no entry has given
        the target's form, which the job lists -- is warned of by
        nothing that says it was written.

        Args:
            lag_name: The LAG's name in the tree that is rendered.

        Returns:
            True where the LAG's members are written into an
            aggregate.
        """
        return True

    def iter_xpaths(self, tree: Any) -> Iterable[str]:
        """Yield canonical xpaths for every leaf in *tree*.

        Used by the validate service to classify a tree against the
        target's :class:`CapabilityMatrix`.  Yielded xpaths are the
        *schema paths* — no list-key predicates — so they match the
        strings declared in ``CapabilityMatrix.supported /
        .lossy / .unsupported``.

        Handles the two shapes every codec actually produces: the flat
        ``dict[str, str]`` of the reference mock adapter, and a
        :class:`CanonicalIntent`, walked by the shared
        ``canonical.xpath_walker._walk_canonical`` — the walker's real
        home (a NON-vendor package).  Before review #64 each codec
        copy-pasted an override that reached the walker THROUGH the
        ``cisco_iosxe_cli`` package; inheriting this default removes that
        cross-vendor edge.  A codec with a genuinely different tree shape
        (e.g. the NETCONF ``cisco_iosxe`` codec's nested XML dict) still
        overrides.  Imports are deferred so ``base`` carries no
        canonical-layer import at module load.
        """
        if isinstance(tree, dict):
            for key in tree:
                if isinstance(key, str):
                    yield key
            return
        from ..canonical.intent import CanonicalIntent
        from ..canonical.xpath_walker import _walk_canonical

        if isinstance(tree, CanonicalIntent):
            yield from _walk_canonical(tree)

    # ------------------------------------------------------------------
    # Cross-vendor port-name translation — vendor-agnostic bridge
    # ------------------------------------------------------------------
    #
    # Each codec implements two symmetric methods so the canonical
    # orchestrator in ``netcanon.migration.canonical.port_names`` can
    # rewrite interface names across any (source, target) pair without
    # ever hard-coding a vendor combination.  Codecs know only their
    # OWN vendor's naming convention; the :class:`PortIdentity` shape
    # is the vendor-agnostic meeting point.
    #
    # Codecs that haven't implemented these yet inherit the default
    # no-op behaviour: classify_port_name returns kind="unknown" (so
    # the orchestrator leaves names verbatim and emits a warning),
    # format_port_identity returns None (same verbatim-plus-warning
    # fallback).  This means adding the hooks is incremental — existing
    # codecs keep working while new ones land.
    # ------------------------------------------------------------------

    def classify_port_name(self, name: str) -> PortIdentity:
        """Parse a vendor-native port name into a :class:`PortIdentity`.

        Subclasses override to recognise THIS vendor's naming
        conventions (Cisco's ``GigabitEthernet1/0/24``, Aruba's
        ``1/24``, MikroTik's ``ether1``, etc.).  The returned identity
        is consumed by the peer codec's :meth:`format_port_identity`
        on the target side of a translation.

        Default implementation returns ``kind="unknown"`` — safe for
        codecs that haven't been wired into port-name translation yet.
        Callers treat unknown identities as "leave the name verbatim"
        and surface a warning.

        Contract:
            * Must be pure (no I/O, no mutation of ``self``).
            * Must populate ``.original = name`` so downstream
              fallbacks have the source name.
            * Must NOT reference any other vendor's naming — this
              method is strictly about recognising MY vendor's names.
        """
        from ..canonical.port_names import PortIdentity
        return PortIdentity(kind="unknown", original=name)

    def is_factory_port_name(self, name: str) -> bool:
        """Whether *name* is one a device of this platform gives a port
        as it ships, so that the device has a port under it before any
        line names one.

        Asked only of a codec whose ``ports_keep_a_factory_name`` is
        set: there an output that refers to a port by such a name (a
        VLAN's parent, a LAG's member) with no line of its own for the
        port still finds the hardware.  ``False`` here; RouterOS says
        which names are (``etherN``, ``sfp-sfpplusN``, the QSFP lanes).
        """
        return False

    def format_port_identity(self, identity: PortIdentity) -> str | None:
        """Format a :class:`PortIdentity` as THIS vendor's port name.

        Inverse of :meth:`classify_port_name`.  The identity was
        produced by some OTHER vendor's classifier, and this method
        renders it in MY vendor's native conventions.

        Returns ``None`` when this vendor has no native representation
        for the given identity's ``kind`` (e.g. Aruba AOS-S has no
        loopback concept; ``format_port_identity(PortIdentity(kind="loopback", ...))``
        returns ``None``).

        ⚠️ Returning ``None`` DROPS the port.  ``translate_port_names``
        takes ``strip_unmappable=True`` by default and no caller in the
        tree overrides it, so the name — and the interface carrying it —
        is deleted from the canonical tree, with a warning.  This
        docstring previously said the orchestrator "leaves the original
        name verbatim"; that describes the ``strip_unmappable=False``
        branch, which nothing selects, and believing it is what let
        ``cisco_iosxe`` ship as a target that deleted 96% of the
        interfaces handed to it (#482).

        The default implementation therefore returns ``None`` for
        EVERY kind, which means a codec that does not override this is
        not "not yet participating in port-name translation" — it is a
        codec that discards every port it is given.  That is acceptable
        only for a codec which is never offered as a migration target.
        Override it before adding one to the target registry.

        Contract:
            * Must be pure.
            * Must NOT consult ``identity.original`` except as a
              last-resort fallback — the whole point of going through
              :class:`PortIdentity` is that we DON'T leak vendor-
              specific source names into the target render.
        """
        return None

    def place_loopbacks(
        self,
        loopbacks: Sequence[LoopbackToPlace],
        taken: frozenset[str],
    ) -> tuple[dict[str, str], dict[str, str]] | None:
        """Name a config's loopbacks as a set, or ``None``.

        For a target whose name for a loopback depends on the config's
        OTHER loopbacks, which :meth:`format_port_identity` -- given
        one name at a time -- cannot know.  Junos has one loopback
        interface, ``lo0``, whose unit 0 is the global table's
        loopback and of which each routing instance takes one unit of
        its own; formatted one at a time, ``Loopback1`` was ``lo1``.

        Args:
            loopbacks: Every loopback the translator is to name: an
                interface record of the source config that the source
                classifier reads as a loopback, that no entry of the
                rename map decides, between configs of two codecs.
            taken: The names the entries of the rename map give, which
                a loopback placed here would share.

        Returns:
            ``(placed, refused)``: the name of each loopback placed,
            and for each that has no place, the reason, which the job
            reports after the loopback's name (the loopback is dropped
            and listed as a name no entry decided).  A loopback in
            neither is formatted by :meth:`format_port_identity`.
            ``None`` (the default): every loopback is formatted one at
            a time.
        """
        return None

    @classmethod
    def probe(cls, raw_prefix: str) -> tuple[int, str] | None:
        """Inspect *raw_prefix* and return a confidence score if the
        codec's :meth:`parse` is likely to succeed on the full input.

        This is the auto-detection hook (R5).  Each codec overrides
        this to emit a confidence score in ``[0, 100]`` along with a
        short human-readable reason explaining the match.  Returning
        ``None`` means "I have no opinion" — the codec does not
        participate in detection ranking.

        Args:
            raw_prefix: First ~500 bytes of the input config.  The
                detection service truncates for speed; codecs should
                NOT assume the full input.

        Returns:
            ``(confidence, reason)`` where confidence is 0-100, or
            ``None`` if the prefix does not match this codec's
            expected format.

        Scoring convention:
            * 95-100 — unique unambiguous marker (e.g. ``<opnsense>``
              root, ``/system identity`` MikroTik section header)
            * 75-94  — format-specific features (e.g. NETCONF XML
              namespace, FortiGate ``#config-version=`` banner)
            * 40-74  — structural shape only (e.g. leading ``<``,
              ``{``, ``!``) when no stronger signal is available
            * 0-39   — reserved for negative-signal fallbacks

        The default implementation returns ``None`` — it is safe for
        codecs that haven't been wired into auto-detection yet.
        """
        return None
