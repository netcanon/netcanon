# What a number counts

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** copy a number from one platform's config into another's
  without asking what it COUNTS on each.  An interface's `mtu` is the
  payload on IOS-XE, NX-OS, EOS, AOS-CX and RouterOS; the payload and
  the 14-byte Ethernet header on Junos and IOS XR, and 4 bytes more
  for a tag; a frame on OS10.  Every parser read the number as it
  stood and every renderer wrote it so: a Junos `mtu 1514` -- its
  default, for a 1500-byte packet -- was IOS-XE `mtu 1514`, an IP MTU
  14 bytes larger than the source's, and IOS-XE `mtu 9000` was Junos
  `mtu 9000`, which Cisco itself gives as a packet of 8986 bytes, in
  jobs that said `completed`.  The tree holds ONE count
  (`CanonicalInterface.mtu` is the payload), and each platform's
  count is taken to it and from it at the codec's edge, from one
  table (`MTU_BEYOND_THE_PAYLOAD` in `codecs/_helpers.py`), each row
  with the vendor's sentence and its grade in the vendor reference.
  **The blind spot that hid it:** a number copied as it stands agrees
  with itself everywhere -- the target's parser reads back the number
  the renderer wrote, the mesh compares two trees that hold the same
  integer, a job to itself is the identity -- so no check that reads
  a value back with the codec's own reading can see that its unit is
  wrong.  A check of a unit reads the OUTPUT as text, by a reader the
  test owns, against offsets typed by hand from the vendors'
  sentences.  Whether a number is an Ethernet one is a fact about
  the interface (a loopback has no header): the codec's own
  classifier says, a name it does not read is copied as it stands,
  and the vendor page says so.  Guarded by
  `tests/unit/migration/test_an_mtu_counts_the_payload.py`, which
  fails for a public codec that is neither in the table nor named
  with its reason.
  **And one number of the config is not always one fact.**  IOS-XE
  and AOS-CX `ip mtu`, IOS XR `ipv4 mtu` and Junos `family inet mtu`
  state the IP MTU apart from the MTU, and the tree had no field for
  it: the AOS-CX parser skipped it (every jumbo VLAN interface of
  the committed AOS-CX captures was an IP MTU of 1500 on every
  target), the Junos parser read it as the unit's MTU, and nothing
  said so -- a value neither tree holds is no drift.  Nor is a
  default always the MTU's: AOS-CX's IP MTU stays 1500 under a
  raised `mtu`.  It is a field of its own (`ip_mtu`, `None` where it
  is the payload), the parser fills a default that a platform's
  config leaves unstated (`IP_MTU_THAT_IS_NOT_STATED`), and a
  platform with one MTU declares it lost where both are stated and
  differ.  Guarded by `tests/unit/migration/test_an_ip_mtu_of_its_own.py`,
  which reads the IP MTU each output SENDS from its text.  The IPv6
  MTU is the same defect one family over: IOS-XE and IOS XR `ipv6
  mtu` were skipped, and the Junos parser read a unit's `family inet6
  mtu` as the unit's MTU, which its renderer then wrote for IPv4 as
  well.  It is a field of its own too (`ipv6_mtu`); guarded by
  `tests/unit/migration/test_an_ipv6_mtu_of_its_own.py`.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
