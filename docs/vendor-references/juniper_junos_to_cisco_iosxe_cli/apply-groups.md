# Apply-groups: Junos-specific configuration inheritance

Junos's `apply-groups` mechanism is a configuration-inheritance
primitive that has no Cisco analogue.  This file documents the
shape so cross-vendor migration's behaviour is understood.

Sources:
- Juniper: https://www.juniper.net/documentation/us/en/software/junos/cli-reference/topics/ref/statement/groups-edit.html (retrieved 2026-04-30)
- Juniper: https://www.juniper.net/documentation/us/en/software/junos/cli/topics/topic-map/junos-config-groups-overview.html (retrieved 2026-04-30)
- Juniper, "Using Wildcards with Configuration Groups" (Junos 13.1): https://networkingdocs.hpe.com/documentation/en_US/junos13.1/topics/concept/junos-cli-wildcard-characters-configuration-groups-usage.html (retrieved 2026-12-06; the juniper.net address now redirects there)
- Juniper, "Applying a Junos Configuration Group" (Junos 13.1): https://networkingdocs.hpe.com/documentation/en_US/junos13.1/topics/task/configuration/junos-software-configuration-groups-applying.html (retrieved 2026-12-06)

Citation ids: `junos-groups-statement`, `junos-config-groups-overview`.

## Junos form

```
set groups GLOBAL system syslog file messages any notice
set groups GLOBAL system services ssh
set groups GLOBAL interfaces <ge-*> mtu 9000

set apply-groups GLOBAL
```

The `groups GLOBAL` block defines a templated set of
configuration; the `apply-groups GLOBAL` directive at the top
level imports the group's content into the active configuration.
Wildcard interface match (`<ge-*>`) is a key feature — one group
can apply MTU 9000 to every Gigabit Ethernet interface.  Juniper: a
wildcard expression matches "existing statements in the
configuration", and "the first item encountered in the configuration
that matches is used".

## Cisco IOS-XE form

Cisco has no direct analogue.  The closest equivalents are:

- **Templates** (`template <name>` under interface configuration)
  — but these are limited to interface-level config and are
  syntactically distinct from running-config defaults.
- **Macros** (legacy IOS feature, deprecated) — operator-defined
  command shortcuts; not a runtime-applied inheritance mechanism.

Most Cisco operators replicate the equivalent intent through
configuration-management tooling (Ansible, Cisco DNA Center,
NSO) rather than through device-side inheritance.

## Mapping notes

- **Canonical surface.** `CanonicalIntent.apply_groups: list[str]`
  carries the apply-groups statement names; `group_content:
  dict[str, list[list[str]]]` carries the original group-scoped
  set-line tails.  Both fields are populated only by the Junos
  parser (GAP 9b) and are always empty for Cisco source.
- **Two-pass parse.** Junos's parser does a two-pass parse:
  first pass flattens apply-groups inheritance into the canonical
  tree (so MTU 9000 appears on every matching interface the config
  states at the top level; a pattern that would match a name only a
  group states is a row, since whether the device matches one is not
  established -- `netcanon/migration/codecs/juniper_junos/group_wildcards.py`); second
  pass preserves the original group-scoped lines so
  same-vendor render emits the original `set groups`/`apply-
  groups` structure.
- **Below the top.**  An `apply-groups` at a level below the top
  (`set interfaces ge-0/0/1 apply-groups GLOBAL`) gives that level
  what the group holds under the level's path, after the groups of
  the top and of any outer level; the level's own values win.  Such a
  group is not kept in `group_content`, so a Junos target is written
  the values it gave, at the level, rather than the group.
- **Junos -> Cisco render.** The flattened canonical content is
  emitted as Cisco config; the apply-groups structure is dropped
  (Cisco has no analogue).  A validation banner notes the loss.
- **Cisco -> Junos render.** Junos render emits flat config with
  no apply-groups optimisation.  Operator may post-edit for
  style.

Disposition: **not_applicable** — Junos-only concept; the
canonical fields exist for Junos same-vendor round-trip
preservation, not for cross-vendor translation.
