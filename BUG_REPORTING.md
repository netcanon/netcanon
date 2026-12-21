# Bug Reporting + Fixture Submission

The single highest-impact contribution to Netcanon is a **real-world
config that exercises a translation we don't currently test.**
This page walks the workflow.

There are two related-but-distinct submission types:

1. **Bug report** — "I translated my config and got the wrong
   output."  Use the `bug_report.yml` issue template.
2. **Fixture submission** — "I have a real-world config that surfaces
   coverage we don't have.  Please add it to the test matrix."  Use
   the `fixture_submission.yml` issue template.

Both share the same sanitization step.  Both are deeply welcome.

---

## Sanitize first, always

Network configs contain credentials, encryption keys, real WAN IPs,
real internal hostnames, usernames, and personally-identifying
information.  **Never paste raw configs into a public issue.**
Netcanon ships a sanitiser specifically for this workflow, accessible
three ways — all share the same shared library at
[`netcanon.tools.sanitize`](netcanon/tools/sanitize.py), so the
output is identical regardless of invocation path:

* **Option A — Browser UI** (`/sanitize` page).  Easiest if the
  Netcanon server is running.  Paste or pick a stored config, hit
  Sanitize, copy the output.  Audit table renders inline alongside
  the sanitized text.
* **Option B — CLI** (`netcanon sanitize`).  No server required;
  the package install adds the `netcanon` command.
* **Option C — HTTP API** (`POST /api/v1/sanitize`).  For automation
  / scripted submission flows.

### Option A: Browser UI (Netcanon server running)

Open **`http://localhost:8000/sanitize`** (or whatever host:port
your server runs on).

1. **Source vendor**: pick the codec that matches your config
   (e.g. `cisco_iosxe_cli` for IOS-XE CLI output, `opnsense` for
   OPNsense `config.xml`).
2. **Input mode**: paste the config text, or pick a stored config
   from the dropdown (any backup the server has captured is
   listed).
3. **Preview redactions only** (optional checkbox).  When checked,
   only the audit table renders — useful to verify what *will* be
   redacted before trusting the round-tripped output.  When
   unchecked (the default), the page makes both calls, one after the
   other, and renders the audit + sanitized text together.
4. Click **Sanitize**.  The result panel shows a per-category
   counter strip, the sanitized output (with copy + download
   buttons), and a full substitution audit table.

A safety banner above the form reminds you the placeholders
(`device-1`, `localuser1`, `fake-hash-0001`, etc.) are deliberately
non-functional — the output is for sharing as evidence in a ticket,
**not** for redeployment to a live device.

### Option B: CLI (no server required)

```bash
pip install netcanon
netcanon sanitize -i my-config.txt -o sanitised.txt \
    --source-vendor cisco_iosxe_cli --dry-run
```

The `--dry-run` flag prints the substitution table without writing
output — review every replacement before committing:

```
=== Substitution audit (47 entries) ===
  [hostname] hostname
    'production-edge-01'
    -> 'device-1'
  [interface-description] interfaces[0].description
    'Uplink to ISP-PRD'
    -> 'description redacted'
  [snmp-community] snmp.communities[0].community
    'SuperSecret'
    -> 'public_redacted_1'
  [ipv4-public] interfaces[2].ipv4_addresses[0].ip
    '198.51.100.42'
    -> '192.0.2.1'
  ... (full table) ...

47 substitutions identified.
Run again without --dry-run to write the sanitized output.
```

When you're satisfied:

```bash
netcanon sanitize -i my-config.txt -o sanitised.txt \
    --source-vendor cisco_iosxe_cli
```

The output is in the same vendor's format as the input — operators
who understand the source format can read the sanitised output.

### Option C: HTTP API (automation)

If you're running Netcanon as a server and want to script the
submission flow, `curl` against the API directly:

```bash
# Dry-run to preview redactions:
curl -X POST http://localhost:8000/api/v1/sanitize \
    -F "source_vendor=cisco_iosxe_cli" \
    -F "config=@my-config.txt" \
    -F "dry_run=true" | jq .

# Apply for real:
curl -X POST http://localhost:8000/api/v1/sanitize \
    -F "source_vendor=cisco_iosxe_cli" \
    -F "config=@my-config.txt" \
    -o sanitised.txt
```

All three paths (Browser UI, CLI, HTTP API) call the same shared
library ([`netcanon.tools.sanitize`](netcanon/tools/sanitize.py))
— output is byte-identical regardless of invocation.

### What gets sanitised

The sanitiser walks the canonical-intermediate model and applies
field-typed redactions.  Counter-per-session stable: same input
value always maps to the same redaction across the whole config
(so cross-references survive — a hostname referenced 5 times gets
the same redacted value all 5 times).

| Field | Replacement |
|---|---|
| Hostname | `device-N` |
| Domain | `example-N.test` |
| Public IPv4 | RFC 5737 docs ranges (`192.0.2.x` / `198.51.100.x` / `203.0.113.x`) |
| Private IPs (RFC 1918, ULA, link-local, loopback, multicast, CGNAT) | Preserved |
| Local user names | `localuserN` (iterative per-class numbering, cross-reference-stable so AAA / sudo / role references resolve to the same placeholder) |
| Local user hashed passwords | Format-preserving fakes of the same kind (Junos `$9$`, FortiGate `ENC`, every crypt(3) `$id$`, bcrypt `$2y$`, AOS-CX `AQB` ciphertext, Cisco type-7 hex, Aruba SHA-1).  A parser's tag (`arista:sha512:`, `junos:`, `aoss_encrypted:`, `5 `) is kept and only the payload is faked, so a stored hash is never faked as a password as typed; text before a colon that no parser writes is faked with the rest |
| The user group whose servers check an account's login (a FortiOS `remote-group`) | `usergroupN` (the same group, the same placeholder) |
| A public network an account may log in from (a FortiOS `trusthost<N>`, a RouterOS user's `address=`) | the documentation ranges, its prefix length kept |
| SNMP communities, and the community a trap host is sent (the device's community's placeholder where it is one) | `public_redacted_N` |
| SNMP contact / location (operator PII — email / name / site) | `<contact redacted>` / `<location redacted>` |
| SNMPv3 user names (USM securityName), and the user a trap host is sent SNMPv3 notifications as (that user's placeholder, so the host still names its user) | `snmpv3userN` (independent counter from local-user-name) |
| SNMPv3 auth/priv passphrases | `REDACTED-AUTH-N` / `REDACTED-PRIV-N` |
| RADIUS shared secrets | `REDACTED-RADIUS-N` |
| RADIUS / SNMP-trap / NTP / syslog / DHCP gateway+range+subnet hosts, and the networks that may query an SNMP community (a FortiOS record's hosts; prefix length preserved) | Public IPv4 / IPv6 → docs ranges; an FQDN NTP / syslog / trap / RADIUS target → `host-N.example.test`; private IP + bare single label preserved |
| Interface IPv6 addresses | Public / global IPv6 → `2001:db8::`; ULA / link-local / loopback / multicast preserved |
| A tunnel's source address and destination | Public IPv4 / IPv6 → docs ranges; a host-name destination → `host-N.example.test`; private IP and a source interface preserved |
| A VXLAN VTEP's source address and flood-list peers | Public IPv4 / IPv6 → docs ranges, the same value the interface that holds the address gets; private IP and a source interface preserved |
| VLAN-SVI IPv4 addresses (the VLAN interface's L3 config) | Public IPv4 → docs ranges; private preserved |
| VRRP / CARP / HSRP authentication keys | `<scheme>:REDACTED-VRRP-AUTH-N` (scheme prefix preserved, secret value redacted; a key in the form Junos stores one keeps its type and its `$9$`) |
| VRRP / CARP virtual IPs (v4 + v6) | Public → docs ranges; private / ULA preserved |
| Static-route destination prefix + next-hop | Public IPv4 / IPv6 → docs ranges (prefix length preserved); default route + private aggregates preserved |
| Route distinguishers + route-targets | Stable `64496:N` placeholders (RFC 5398 documentation ASN); cross-references between a VRF's RD and its route-targets survive.  `auto` is left alone — it is a keyword telling the device to derive the value, not operator data |
| Interface descriptions | `description redacted` |
| Tier-3 sections (firewall, NAT, VPN), the rows that name them, text kept as written for a section the tree does not model, the names of the roles a config defines, and Junos group bodies with the `apply-groups` that name them | Stripped entirely.  The settings a parser read from a Junos group into the tree (users, communities, addresses) are redacted as the rows above say |

Full rules and limitations in the sanitiser's module docstring at
[`netcanon/tools/sanitize.py`](netcanon/tools/sanitize.py).

### Limitations of the sanitiser

- **Round-trip is sub-lossless.**  Parse drops Tier-3 content, render
  emits only what the codec models.  Sanitised output is the
  supported-subset reshape, not byte-identical with the original.
  This is acceptable for bug reports — operators usually don't want
  to share Tier-3 content (firewall, NAT, VPN) anyway.
- **A config past the server's config size limits is refused, not
  sanitised.**  The sanitiser parses and re-renders, so it is under the
  same limits as a translation: the page shows the sentence under the
  form, the API answers 413, and the CLI exits 2 (`--limits large`
  allows more).  (On the public demo a sanitise request can also be
  answered "busy" — 503 — when the instance was at work on another
  config: send it again.)  The sentence names what was large and the limit — see
  [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) "The job says
  `refused:`".  If the refusal is the bug you are reporting, paste the
  sentence: it quotes one range, one port name or the name of one
  statement from the config -- never a statement's value -- and
  nothing else.
- **The time zone is kept.**  A zone the config states
  (`Europe/Berlin`, `America/Chicago`) is a region, not an address,
  and the sanitised config keeps it as written.  If the region is
  itself what you would rather not share, change it by hand (to
  `Etc/UTC`, say) before you submit; a translation bug rarely
  depends on it.
- **Banner / comment text not redacted.**  These aren't in the
  canonical model.  Most are parse-and-ignored.  If your config has
  sensitive banner text, hand-edit it after sanitising.
- **A deactivated Junos statement is not in the output.**  What the
  source holds under `deactivate` (`inactive:` in the hierarchical
  form) is left out by the parser, so the sanitised config does not
  have it, and nothing in it says it was there.  If the bug is about
  such a statement, say so in the report and write the statement out
  by hand, with its values changed.  The same goes for an IOS XR
  `interface preconfigure` stanza, which the parser leaves out too.
- **An account with no password is a review line.**  The sanitised
  config is rendered by its own codec, which writes no account that
  has no password (an EOS `nopassword` account, a Junos `remote`
  template, a FortiOS remote administrator, an OPNsense `<user>` with
  no `<password>`, a VyOS user with no `authentication`, every user of
  a RouterOS export): a `review:` comment naming the account stands in
  its place.  If the bug is about such
  an account, say so in the report and write its lines out by hand,
  with the name changed.
- **FQDN host targets redacted; unmodelled host references not.**  The
  modelled host fields (NTP / syslog / SNMP-trap / RADIUS targets, a
  tunnel's destination) now
  redact an FQDN to a stable `host-N.example.test` placeholder so the org
  domain does not re-leak; bare IPv4 / IPv6 literals → docs ranges and a
  bare single label (`localhost`) is preserved.  A host written into a
  region the canonical model does not type as a host (Tier-3 / banner
  text) still passes through — hand-edit those before sharing.

---

## Filing a bug report

Open an [issue on GitLab.com](https://gitlab.com/netcanon/netcanon/-/issues/new) with these fields:

| Field | Example |
|---|---|
| Source vendor + OS version | `Cisco IOS-XE 17.6.4` |
| Target vendor + OS version | `Aruba AOS-CX 10.13` |
| Sanitised input snippet | The smallest reproducer (post-sanitiser) |
| Expected output | What you expected the translation to produce |
| Actual output | What Netcanon produced (sanitised) |
| Netcanon version / commit SHA | `v0.1.0-rc1` (or whichever release tag you ran) or commit short-SHA |

Plus the confirmation checkboxes:
- [ ] I have replaced all real credentials, IPs, and hostnames in
      the snippets above with synthetic equivalents.
- [ ] I have searched existing issues for this bug.

Paste the two boxes into the issue and tick them: nothing on
GitLab.com enforces them, so they are your own check.  If you didn't
sanitise, please **don't submit yet** — sanitise first.

---

## Filing a fixture submission

Use the `fixture_submission.yml` issue template.  This is for "here's
a real-world config that exercises grammar / a vendor-pair we don't
yet test."  These are the highest-impact contributions to the
project.

**Before submitting, check
[`tests/fixtures/real/WANTED.md`](tests/fixtures/real/WANTED.md)** —
it lists the specific OS-version / platform-class gaps in the current
corpus so you can prioritise high-impact additions over duplicates.

| Field | What to provide |
|---|---|
| Vendor + OS version | `Cisco IOS-XE 17.6.4` |
| Sanitised capture | Paste inline if < 1000 lines, else gist + link |
| What does this fixture cover? | "VRF on FortiGate", "EVPN type-5 on Arista with route-target manual mode", etc. |
| Translation expectation (optional) | If you have an expected target-vendor output |
| Provenance | Where did this capture come from?  E.g. "production switch in my own network, sanitised", "public-research repo X under MIT license", "vendor doc example" |

Plus confirmation:
- [ ] All real credentials, IPs, hostnames, and identifying
      information have been replaced with synthetic equivalents.
- [ ] I have the right to share this capture under the project's
      license.

---

## What we'll do with your submission

### For bug reports

This is a one-maintainer project worked on alongside a 50-hour-a-
week dayjob, so SLAs are realistic rather than aspirational:

1. **Triage within 2 weeks.**  Maintainer reads the report,
   classifies it (CODEC_BUG vs expected-Tier-3 vs lossy-within-
   bounds vs methodology-issue), and posts a triage comment.
2. **Reproduction.**  When the fix lands, we add a unit test that
   captures the bug shape against your sanitised snippet.
3. **Fix wave.**  Codec change + matrix regen + fixture import +
   regression-guard test.
4. **Disclosure.**  Issue closes with a CHANGELOG entry crediting
   the report.

If a report is critical (security, silent data loss in a translation
that was previously declared `supported`), it'll move faster — flag
it explicitly in the issue and we'll escalate.

If we conclude it's expected behaviour (Tier-3 / lossy / by-design),
we'll explain why and link the relevant capability matrix
declaration.  An honest "this is by design and here's the cited
reason" is the right outcome — not every issue is a bug.

### For fixture submissions

1. **Review provenance.**  We confirm the capture is shareable
   under a permissive licence.
2. **Drop into `tests/fixtures/real/<vendor>/`.**  Add to
   `NOTICE.md` with provenance; add to `RESULTS.md` with what
   it covers.
3. **Run the matrix.**  Surface any new variance cells.  If
   anything classifies as `CODEC_BUG`, that's the highest-value
   outcome — it found something the synthetic suite missed.
4. **Wire into the per-vendor unit test.**  Pinned regression
   guard so future codec changes don't drift.
5. **Disclosure.**  CHANGELOG entry crediting the contribution.

---

## What we WON'T accept

- **Configs with real credentials / IPs / hostnames.**  Sanitise
  first.  We can't accept binary device-config submissions in
  public issues.
- **Closed-source vendor configs you don't have rights to share.**
  Provenance must be permissive (operator's own network with
  appropriate authorisation; public-research repos under MIT /
  Apache / BSD; vendor docs).
- **Feature requests for Tier-3 surfaces** (firewall translation,
  NAT translation, VPN translation, QoS).  These are deliberate
  deferrals; see [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md).
  We may build a sister product for these surfaces; we won't add
  them to this one.

---

## Security vulnerabilities

**Don't open public issues for security vulnerabilities.**  Open a
[confidential issue](https://gitlab.com/netcanon/netcanon/-/issues/new?issue%5Bconfidential%5D=true) on GitLab.com
instead (check that "This issue is confidential" is ticked).

See [`SECURITY.md`](SECURITY.md) for the full policy.

---

## See also

- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — diagnostic
  flowchart before filing
- [`docs/HOW_WE_TEST.md`](docs/HOW_WE_TEST.md) — what the audit
  matrix means
- [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md) — what's
  supported / lossy / out of scope
- [`docs/vendors/`](docs/vendors/) — per-vendor pages with what
  works for your vendor
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — broader contribution
  guide (codec authors, canonical-field additions)
- [`SECURITY.md`](SECURITY.md) — security disclosure flow
- [`docs/security-triage/`](docs/security-triage/) — internal process
  for triaging Code Scanning / Dependabot alert waves; Stage 1 agents
  apply this file's sanitiser pattern when their investigation touches
  operator-supplied fixtures
