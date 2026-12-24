# Glossary

A central reference for project-specific jargon used across Netcanon.
New contributors (human or AI-assisted) should skim this before
diving into `ARCHITECTURE.md` or codec-level READMEs. Terms are grouped
by concern and listed alphabetically within each section.

## Architecture & data flow

- **CanonicalIntent** — the root model of the 4-layer intermediate
  representation. Every codec parses into, and renders from, this
  vendor-neutral tree. Reference `netcanon/migration/canonical/intent.py`.
- **Capture-first transform** — load-bearing pattern in
  `run_plan_with_overrides` that populates `source_vlans`,
  `source_local_users`, `source_snmp_community`, `source_snmpv3_users`,
  `source_ports`, `source_other_names` and `source_hostname` BEFORE any rename engages, so UI panes can
  enumerate source entities even when the user has not yet supplied a
  rename map.
- **Frozen pipeline signatures** — Hard Rule. The parameter shapes of
  `run_plan`, `run_plan_with_rename`, and `run_plan_with_overrides` are
  immutable; new override categories are added onto
  `run_plan_with_overrides` rather than by changing existing signatures.
  Reference `netcanon/services/migration_pipeline.py`.
- **Sentinel semantics** — convention for per-pane override maps.
  `None` = don't engage the rename rail; `{}` = auto-heuristic;
  `{src: tgt}` = explicit rename; `{src: None}` = drop the entity.
- **dropped_tier3_sections** — `list[str]` field on `CanonicalIntent`
  populated by parsers when they detect Tier-3 surfaces (firewall,
  NAT, VPN, QoS, routing protocols, PKI) and deliberately don't
  attempt cross-vendor translation. Surfaces to the migrate page's
  Tier-3 banner so operators see what was deliberately skipped.
  See [`CAPABILITIES.md`](CAPABILITIES.md) "Tier 3 — opaque carry".
- **roles_defined** — `list[str]` field on `CanonicalIntent`: the
  names, and only the names, of the roles the source config defines
  for itself (a Junos login class, an EOS or NX-OS role, an AOS-CX
  user group, an OS10 userrole, an IOS XR user group, a FortiOS
  admin profile other than the factory ones).  A role's definition
  stays a `dropped_tier3_sections` row; the names let a renderer
  onto the source's own platform write a `review:` line above an
  account in such a role, since no output defines it.  Empty for a
  tree stored before the field existed.
- **remote_login** — `CanonicalRemoteLogin | None` on
  `CanonicalLocalUser`: what the source states of an account whose
  login a remote server checks (a FortiOS admin with `set remote-auth
  enable`): the user group, whether the entry is any member of it, and
  the kind of server where the config settles it.  The password on such
  an account is a backup.  No target is written the account: a
  `review:` line stands in its place and the job is `partial`.  `None`
  for a local account, and for a tree stored before the field existed.
- **allowed_from** — `list[str]` field on `CanonicalLocalUser`: the
  networks the account may log in from (a FortiOS admin's
  `trusthost<N>` lines, a RouterOS user's `address=`), empty for any
  host.  A FortiGate is given all of them and RouterOS a list of one
  (an account with more is a `review:` line there);
  the job says for each account whose limit is not in the output that
  it is not.
- **disabled** (of an account) — `bool` field on `CanonicalLocalUser`:
  the source holds the account and lets no one log in with it (RouterOS
  `disabled=yes`, VyOS `disable`, OPNsense `<disabled>`).  A target is
  handed such an account only where its codec says that it writes it
  disabled, which is on the account's own platform; everywhere else it
  is left out and a row counts it.  `False` for every other account,
  and for a tree stored before the field existed.
- **Ship-before-wire** — design pattern in which the canonical schema
  gains a field before any codec parses or renders it. Lets UI and
  pipeline plumbing advance independently of vendor-support breadth.
  The cross-codec invariant is enforced by `_WIRED_UP_BY_CODEC` maps
  in the matching schema-test guard files.
- **Tier 1 / Tier 2 / Tier 3** — canonical-field categorisation.
  Tier 1 = cross-vendor stable, auto-translatable (hostname,
  interfaces, vlans, static_routes, DNS/NTP; plus `timezone` and
  `syslog_servers`, which are Tier-1 by data shape but wired on only a
  subset of codecs — see `docs/CAPABILITIES.md`).  Tier 2 =
  translatable with caveats (SNMP, local_users, lags, dhcp,
  radius, vxlan_vnis, evpn_type5_routes, routing_instances,
  apply_groups).  Tier 3 = detected-but-deliberately-not-translated;
  surfaced via `CanonicalIntent.dropped_tier3_sections`
  (notification-only — never auto-rendered).  See
  [`CAPABILITIES.md`](CAPABILITIES.md) for the full list.

## Codec layer

- **Bidirectional codec** — codec that implements both `parse()` and
  `render()`, allowing it to act as either source or target.
- **Capability matrix** — per-codec `CapabilityMatrix` ClassVar listing
  three triads: `supported` (xpaths that round-trip cleanly),
  `lossy` (with per-entry `LossyPath(reason, severity)`),
  `unsupported` (with per-entry `UnsupportedPath(reason)`).
  No silent unsupported — every gap is declared with rationale.
  Drives the migrate-page Validation panel + Phase 4 reconciliation.
  Reference `netcanon/migration/canonical/intent.py` for the
  `CapabilityMatrix` model itself; each codec's `codec.py` declares
  its instance.
- **Direction** — codec ClassVar declaring its capability; one of
  `bidirectional`, `parse_only`, or `render_only`.
- **INPUT_FORMATS** — codec ClassVar string family (e.g. `cli`,
  `netconf-xml`, `xml`) shown in the target dropdown to disambiguate
  variants of the same vendor (e.g. Cisco IOS-XE NETCONF vs CLI).
- **Primary device class** — the **first** entry in a codec's
  `device_classes` (declared in `netcanon/migration/vendors/<vendor>.yaml`
  and mirrored in its `CapabilityMatrix`).  It is the project's
  authoritative scope declaration for that platform, so the order of
  the list is load-bearing, not cosmetic.  A `firewall`-primary codec
  (`fortigate_cli`, `opnsense`) is one Netcanon translates at the
  L2/L3 layer only, and one that does not front the product — see the
  two-clause scope test in
  [`hard-rules/primary-device-class.md`](hard-rules/primary-device-class.md),
  a Hard Rule of [`AGENTS.md`](../AGENTS.md),
  guarded by
  [`tests/unit/migration/test_scope_boundary.py`](../tests/unit/migration/test_scope_boundary.py).
  Distinct from the *set* of device classes, which is only used by the
  cross-device-class compatibility guard.
- **Probe** — `classmethod probe(raw_prefix) -> (confidence, reason) | None`.
  Each codec votes on a candidate input; the orchestrator picks the
  highest-confidence match for source detection.
- **unsupported_rename_categories** — codec ClassVar (`frozenset[str]`)
  enumerating per-pane-override categories where the codec parses or
  renders but doesn't round-trip the entity end-to-end. Drives the
  amber compatibility banner on the rename rail when the codec is
  selected as target. Every bidirectional codec declares it as empty
  EXCEPT OPNsense (`{"snmpv3"}`) and Cisco IOS-XE NETCONF
  (`{"snmpv3", "ports"}` — the stub has no port-name translation).
- **Wire format** — the operator-paste form of a config: CLI
  `show run`, NETCONF XML, OPNsense `config.xml`, MikroTik `/export`,
  and similar.

## Cross-mesh + testing

- **Cross-mesh / full-mesh** — every-source by every-target test
  matrix. `tests/unit/migration/test_cross_mesh_overrides.py`
  exercises every certified bidirectional pair (a 12-codec
  source × target mesh).
- **Drift guard** — meta-test that catches silent coverage shrinkage
  (e.g. `_DIR_TO_CODEC_NAME` missing a fixture directory, or
  `_SOURCE_CAPABLE` missing a bidirectional codec).
- **Real-capture fixture** — third-party operator config under
  `tests/fixtures/real/<vendor>/`. Source of truth for round-trip
  stability assertions.
- **WANTED.md** — `tests/fixtures/real/WANTED.md`; operator-facing
  catalogue of fixtures we'd like to receive (per-vendor gaps,
  feature surfaces, OS versions). Pairs with `RESULTS.md` (what we
  have + certification state) and `NOTICE.md` (provenance +
  attribution).
- **Round-trip stability** — invariant where
  `parse(raw) -> render(intent) -> parse(rendered)` yields a
  canonically-equal intent. Per-fixture certification state lives in
  `tests/fixtures/real/RESULTS.md`.
- **Port-rename mesh / classify_port_name / format_port_identity** —
  every codec exposes both helpers, allowing port names to translate
  across vendors via the shared `PortIdentity` IR.

## UI + presentation

- **Capability chips** — clickable indicators on `/definitions`
  rendered as `OK N / WARN N / FAIL N` showing per-codec xpath coverage.
- **Per-pane overrides** — the five rename rails surfaced in the
  migrate modal: ports, VLANs, Local Users, SNMP, and SNMPv3.
- **testid discipline** — invariant that every interactive HTML
  element carries a `data-testid`. Inventory lives in
  `tests/testid_reference.md`.

## Operational

- **Backup vs. migration** — the two co-hosted concerns of the
  FastAPI app. Backup pulls raw configs from devices over
  SSH; migration translates a stored backup between
  vendors via the canonical IR.
- **Definitions** — vendor YAML files at `netcanon/definitions/library/` describing
  how to log into a given device class.
- **get_collector** — the single mock-point for backup tests. Hard
  Rule: never patch `ConnectHandler` or `paramiko.SSHClient` directly;
  patch this factory instead.
- **Target profile** — hardware-shape definition, one YAML per model
  under `netcanon/definitions/library/target_profiles/`. Drives port
  rename and VLAN/user fit-checks in the UI. A profile can state the
  one **deployment state** its port names describe and carry an
  **evidence grade** (`capture` / `vendor-doc` / `inferred`) for them;
  one that carries no grade has not been checked yet. See
  ARCHITECTURE.md, "Provenance".
- **Model family** — one YAML under
  `netcanon/definitions/library/model_families/`: models that share a
  naming rule, a set of deployment modes and a set of modules. Unlike a
  target profile it lists facts, not names; names are computed for one
  stated deployment. See ARCHITECTURE.md, "Device models and
  inventories".
- **Deployment** — a device as actually deployed: a **mode** (the state
  that decides port names — standalone, VSF, stacked) plus an ordered
  list of members, each a model with its fitted modules. What a request
  declares for the source and the target.
- **Inventory** — what a deployment compiles to: the ordered list of
  ports that exist, each with its real name, role, position and
  evidence grade.
- **Naming rule** — a small pure function beside a vendor's codec that
  renders one port's name from its coordinates. One per naming grammar,
  not per product line.
- **Name-shape translator** — the ordinary port translation: a target
  name derived from the shape of the source name
  (`GigabitEthernet1/0/1` becomes `1/1`), without knowing either
  device model. What positional port mapping replaces for the ports
  it can pair, and what still handles every other name. Between two
  configs of one vendor it changes no name, and it does not read a
  sub-interface: `<port>.<unit>` goes where its port goes.
- **Deployment proposal** — a deployment read out of a config's own
  statement of its hardware (part number, modules, stacking), resolved
  against the model families and checked against the port names the
  config uses. For an operator to confirm; never applied by itself.
- **Positional port mapping** — pairing the ports of two inventories
  by member rank, role and order, instead of translating names by their
  shape. Produces an ordinary `port_rename_map`. A member's rank is its
  place in the declaration's list, not its member number.
- **Unplaced / off-inventory / displaced** — the ways a used
  source name can be left without a paired target. *Unplaced*: a port
  of the declared source with no position on the target (dropped,
  unless it is a management port). *Off-inventory*: a name the config
  uses that is not a port of the declared source at all. *Displaced*:
  a name nobody decided — one of either kind, or a logical interface —
  that the name-shape translator would have put on a name another
  interface ends on, or on a port of the target, and that was dropped
  instead.
- **Fused** — a target port that more than one source port ended on.
  Positional mapping never produces one; an operator override can.
- **Factory name / labelled port** — RouterOS keeps a port's factory
  name (`ether2`, its hardware identity) beside the name an operator
  gave it (`core-a`). A *labelled port* is one with such a name. It is
  paired by its factory name and goes by the operator's name
  everywhere else. An entry of a rename map NAMES a port; only a
  request that declares the target device can MOVE one onto other
  hardware.
- **Unbound port** — on a RouterOS target, a port that no line of
  its own in the output looks up by its hardware: its name reads as
  another kind of interface (a VLAN, a bridge, a LAG, a loopback),
  the config has no interface for it and an entry gave it a name, or
  it was given the name of another port and only the first is found.
  Found by reading the output back; the job is `partial` until the
  port has a port of the target, or a name that can carry a line.
- **Port names not settled** — why a job is `partial` with a clean
  validation report when no devices were declared: two source names
  ended on one name of the output, or on two names the target reads
  as one interface (`fused_ports` on the job: the config of two
  interfaces written as one); a name was dropped
  because the target has none for it — a hardware port, or a
  logical name such as a loopback or a tunnel (`unresolved_ports`);
  or a name the translator could not read was left as the source
  config has it (`untranslated_ports`); or a sub-interface went with
  its port to another vendor with no 802.1Q tag (`untagged_units`);
  or, onto RouterOS, a port is written under a name no line of the
  output finds the port by (`unbound_ports`).
  Settled by entries of `port_rename_map`: a name, `null`, or — for
  a name left as it was — the name itself.  With both devices
  declared the port plan carries what that path found, for hardware
  ports and their units (`port_mapping_plan.fused`,
  `.unresolved_ports`, `.untagged_units`, `.unbound_ports`).
- **Left under its source name** — a name the port translator could
  not read as any kind of port, which it leaves as the source config
  has it (`could not classify port name ...; left verbatim`).  A
  source vendor's name in another vendor's config, listed in
  `untranslated_ports`.  A name the config only refers to (a route out
  of a name the config has no stanza for) is left the same way and
  listed too (up to 0.8.2 it was not).  Not listed is a name
  that is no foreign name where it lands: any name between two
  codecs of one platform (IOS-XE over CLI and NETCONF), and a
  logical name the target itself writes exactly so for the same
  kind of thing (an AOS-S VLAN's `Vlan10`, on EOS, IOS-XE or
  NX-OS).
- **Landed off-target** — a logical name nobody decided that the
  name-shape translator gave a port-shaped name the declared target
  does not list. Kept, reported, and in need of a decision.
- **Stale next hop** — a static route left naming, as next hop, an
  interface that has another name in the output, or is not in it,
  because the next hop was not exactly that interface's name.
- **Capture claim** — a committed real capture plus the exact
  deployment it is of. The only source of a `capture` evidence grade
  for a model family, granted only where a deployment matches exactly.
- **MODULE_VARIANT_PROFILES** — allowlist (`tests/fixtures/module_variants.py`)
  of `{vendor}/{model}` keys whose target profiles ship `modules:`
  declarations. Both unit + integration test tiers import from this
  shared module; the `test_module_variant_allowlist_shared_with_integration_tier`
  CI guard enforces single-source-of-truth across the test pyramid.
- **effective_ports** — `TargetProfile.effective_ports(module_sku)`
  method returning the base `ports` list plus the module's ports
  (if the target profile is module-variant-shaped). The migrate
  page's fit-check uses this to enumerate the operator-selected
  chassis + module combination.

## Phase 4 reconciliation

- **ALIGNED** — Phase 4 variance class for a per-cell field that
  was preserved on round-trip AND expected to be preserved per the
  Phase 3 vendor-doc-grounded YAML.  Severity: ok.
- **CODEC_BUG** — Phase 4 variance class for a field that drifted
  on round-trip when the docs say it should have been preserved.
  Severity: high — the actionable pile for codec authors.
- **EXPECTED_LOSSY / EXPECTED_UNSUPPORTED** — Phase 4 variance
  classes confirming that drift matches a documented vendor
  limitation or capability gap.  Severity: ok (no codec work
  required).
- **METHODOLOGY_ISSUE_under / METHODOLOGY_ISSUE_over** — Phase 4
  variance classes flagging that the Phase 3 expectation YAML
  disagrees with reality (the codec preserved a field marked
  `lossy`, or drifted on a field marked `not_applicable`).
  Severity: low/medium — usually a docs/expectation update.
- **STRUCTURAL_ONLY** — Phase 4 sub-class on per-cell drift where
  every drift signal in a list-shaped field reduces to ordering /
  representation noise rather than semantic content change.  Used
  by the Phase 4 comparator to collapse a noisy fan-out into a
  single signal per cell.
- **TRIVIAL_EMPTY** — Phase 4 sub-class for fields that drifted
  only because one side held an empty container (`[]`, `{}`, `""`)
  and the other held `None`, or vice versa.  Treated as no-signal
  in the reconciliation summary; useful for filtering audit noise
  on cells with no real divergence.

## See also

- [`../README.md`](../README.md) — project orientation and quickstart
- [`../ARCHITECTURE.md`](../ARCHITECTURE.md) — the 4-layer design
- [`../AGENTS.md`](../AGENTS.md) — contributor directives
