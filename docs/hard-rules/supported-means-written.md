# Supported means written

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** let a capability matrix call a path `supported` that the
  codec does not write.  The validation report reads the matrix, and
  `CapabilityMatrix.classify` matches a path as an exact string: a
  path no list names is `supported`, and a record declared
  unsupported leaves every field under it reported as translated.
  Failure mode: on nearly every public codec a field the render writes
  nothing for went out in jobs that said `completed` with nothing
  reported -- the gateway of a DHCP pool on a codec that writes no
  pool, every field of a VRF on a codec with no VRF, the MAC of a
  virtual gateway it writes none of, an HSRP or CARP group on a codec
  that writes VRRP only, a local user from the IOS-XE NETCONF codec.
  Declare what the render does not write, leaf by leaf, by the
  reason, in two tables of the codec's `codec.py`: `_NOT_RENDERED`
  (unsupported -- no form for it, or a field of a record declared
  unsupported) and `_DROPPED` (lossy, severity `warn` -- written only
  in some cases, or the record written without the field).  A path
  the render writes only for one protocol, one shape or one source is
  lossy, never supported.  **The blind spot:** the guard reads each
  output back with the codec's OWN parser, so a line written where the
  device does not take it, and read back from the same place, passes
  -- FortiOS `set vrip6` in an IPv4 `config vrrp` and Junos
  `virtual-inet6-address` under an IPv4 address were found from the
  vendors' documentation, not by any test.  When a render writes a
  form, check that form against the vendor.  Guarded by
  `tests/unit/migration/test_a_supported_path_is_written.py`, which
  builds the smallest tree for every walkable path, renders it onto
  every public codec and fails for a `supported` path that does not
  come back, and fails for a field of a record a codec declares
  unsupported unless the field is too (the record is typed by hand in
  its `OWNER`); a line the parser does not read back is pinned in its
  `KNOWN_OPEN`, and the change that mends one empties its pin.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
