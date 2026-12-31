# Netcanon — Security Architecture

This document describes the security model, threat assumptions, implemented
controls, and known limitations of Netcanon.  It must be updated whenever
a security-relevant change is made to the codebase.

---

## Accounts translated by 0.8.1 or earlier

**Check the user accounts of any device you loaded a translated config
on.  Some have more rights than the source gives them.  Fixed in 0.8.2.**

- **Affected:** every release from 0.1.1 to 0.8.1, by every way it was
  installed.  The forms below were run through each of them.
- **How to check:** list the local users of the target and compare each
  one's rights with the source's, also those you finished by hand from a
  comment in the output.  An administrator is `privilege 15` (IOS-XE),
  `role network-admin` (EOS, NX-OS), `group root-lr` (IOS XR), `group
  administrators` (AOS-CX), `manager` (AOS-S), `role sysadmin` (OS10),
  `class super-user` (Junos), `group=full` (RouterOS), `super_admin`
  (FortiOS), the group `admins` (OPNsense), and any login user (VyOS).
  Look for `class operator` (Junos) and `group=write` (RouterOS) too.
- **What to do:** lower or delete an account that has more than it had on
  the source.  Upgrade to 0.8.2 or later before you translate again.
  There is no Windows installer of 0.8.0 or later yet: run the desktop
  app from source, as the README says, or use the web app.  The source
  device was never changed.
- **Full administrator.**  An account the source gives its top privilege
  level, or an administrators' group, and limits in another way lost the
  limit.  It was written as a full administrator of another platform, and
  the job said `completed`.  The limits, by source:
  - Cisco IOS-XE: `autocommand`, `view`, `access-class`, `one-time`,
    `aaa attribute list`, or a later line with a lower `privilege`.
  - Arista EOS: `privilege 15` with a role other than `network-admin`,
    or with none where `aaa authorization commands` asks the local roles.
  - Junos: a `class` set after `class super-user`.
  - RouterOS: a shipped group with a right taken out.
  - OPNsense: "Deny config write".
  - VyOS, from 0.1.7: `level operator` or an operator group, onto VyOS
    too.
  - Dell OS10, from 0.7.5: `secadmin`, and `netadmin` or `netoperator` at
    level 15.
  - FortiOS, up to 0.7.7: `guest-auth`.
  - AOS-S, 0.8.0 and 0.8.1: a command rule on the group `Level-15`.
- **Onto VyOS, 0.1.7 to 0.7.7:** every account became a login user, who
  has full access, whatever its level.
- **Some rights too many.**  Onto RouterOS, an account at a level from
  10 to 14 was put in the group `write`, which can change the
  configuration.  Onto Junos, one from 5 to 14 (up to 0.7.7, from 1 to
  14) was given the class `operator`, which can clear, restart and trace.

## SNMP access translated by 0.8.2 or earlier

**Check who may ask SNMP on any device you loaded a translated config
on.  A limit of the source may be missing there.  Fixed in 0.9.0.**

- **Affected:** every release from 0.1.1 to 0.8.2.  A list of hosts, an
  ACL, a view, SNMPv3 only or SNMP switched off was not carried from
  AOS-S, AOS-CX, EOS, FortiOS, IOS-XE, Junos, NX-OS, OS10, RouterOS or
  VyOS, and nearly every job said `completed`.
- **How to check:** compare the target's communities, SNMPv3 users and
  the hosts each one answers with the source's.  On RouterOS, look for
  the built-in community `public` too.
- **What to do:** set the limit on the target, or switch SNMP off there.
  Upgrade to 0.9.0 or later before you translate again, and read what
  the job says it left out.

---

## Reporting a Vulnerability

**Do not open public issues for security vulnerabilities.**

Open a **confidential** issue on GitLab.com, which only the maintainers
can read:
**https://gitlab.com/netcanon/netcanon/-/issues/new?issue%5Bconfidential%5D=true**

Check that "This issue is confidential" is ticked before you submit.

What to include:

- Affected component (codec, pipeline stage, API endpoint, desktop shell)
- Affected versions (commit SHA or release tag)
- Steps to reproduce — sanitized; never include real credentials, IPs,
  or hostnames in the report
- Impact assessment as you see it
- Suggested fix if you have one

What to expect:

- Acknowledgment within 7 days
- Triage outcome within 14 days
- Coordinated disclosure if a fix is needed
- Credit in the advisory unless you prefer otherwise

We treat any cross-trust-boundary vulnerability — auth bypass, credential
exposure, arbitrary file write outside the configured directory, code
execution via crafted device output — as critical.  Issues entirely within
the local-trust boundary (a malicious local user) are accepted risks per
the threat model below.

---

## Threat Model

Netcanon ships in two deployment shapes:

1. **Desktop application (primary).**  The Windows MSI / `python -m
   netcanon_desktop` shell binds the embedded server exclusively to
   `127.0.0.1`.  Security controls assume a single-user local
   machine.
2. **Web / Docker deployment.**  The configured default bind is
   `127.0.0.1` (loopback), so exposing the API on a network interface
   is always an explicit choice.  Operators who set
   `NETCANON_HOST=0.0.0.0` / pass `--host 0.0.0.0` (the published GHCR
   image sets the former) are deploying outside the
   single-user-local-machine threat model.  Netcanon does NOT ship
   API authentication, TLS, or rate-limiting — operators in this
   shape must front the app with a reverse proxy that provides those
   controls (nginx + auth_request, Caddy + basic-auth, Cloudflare
   Access, etc.) and restrict ingress at the network layer.

   As an in-app backstop, set `NETCANON_API_KEY=<token>` to require an
   `Authorization: Bearer <token>` header on every `/api/v1`
   data/operation route.  (The `/api/v1/openapi.json` schema stays open
   so the intentionally-unauthenticated `/docs` page can render it; it
   exposes only route metadata — no config contents or credentials.)
   `netcanon serve` (the Docker entry point) refuses to start on a
   non-loopback bind unless a key is set or
   `NETCANON_ALLOW_INSECURE_BIND=1` is passed, so accidental
   unauthenticated exposure is a conscious opt-out, not the default.

   For this shape you can also set `NETCANON_BLOCK_PRIVATE_EGRESS=true`
   (default `false`): the backup entry points then refuse any target
   that resolves to a loopback or link-local address — including the
   `169.254.169.254` cloud-metadata endpoint — so a reachable
   non-operator can't turn the (unauthenticated) backup engine into an
   internal port-scanner / metadata probe.  RFC-1918 ranges stay
   allowed (real managed devices live there).  The check runs at the
   request / schedule entry point, not at SSH-connect time, so it does
   not fully defeat a DNS-rebinding attacker who controls a hostname;
   connect-time re-validation is a noted follow-up.

| Actor | Trust level |
|-------|-------------|
| Local user running the desktop app | Fully trusted |
| Other processes on the same machine | Untrusted |
| Network peers (desktop deployment) | Out of scope — server bound to loopback only |
| Network peers (web deployment without reverse proxy) | Out of scope — operator responsibility to add auth + TLS |

---

## Credential Storage (Encryption at Rest)

**Module:** `netcanon/security/credentials.py`  
**Stores:** `netcanon/storage/device_profile_store.py`, `netcanon/storage/schedule_store.py`

Device passwords and enable passwords are **never written to disk in
plaintext**.  The storage layer encrypts all credential fields with
[Fernet symmetric encryption](https://cryptography.io/en/latest/fernet/)
before writing JSON files, and decrypts them immediately after reading.

### Key management — three-tier resolution

The Fernet key is resolved in this order, first hit wins:

| Tier | Source | Best fit | Key on disk? |
|------|--------|----------|--------------|
| **1** | `NETCANON_FERNET_KEY` env var | Container / headless / production | No |
| **2** | OS keyring (Windows Cred Manager / macOS Keychain / Linux SecretService) | Desktop install | No |
| **3** | File at `$NETCANON_DATA_DIR/.fernet_key` (auto-generated) | Zero-config container | Yes, in the operator's bind-mounted data volume |

The key never moves between tiers — once a key exists at any tier, that
key is used.  Tier promotion (e.g. moving from file fallback to env var)
is an operator-driven re-keying operation: read the key from the lower
tier, set it as the higher-tier value, then optionally remove the lower
tier (e.g. `rm $NETCANON_DATA_DIR/.fernet_key` after copying the value
into `NETCANON_FERNET_KEY`).

**Tier 1 — Environment variable (recommended for production):**
Generate once with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Inject via your orchestrator's secret-injection mechanism:

```bash
docker run -e NETCANON_FERNET_KEY=<key> registry.gitlab.com/netcanon/netcanon:latest
```

The key never touches the application's data directory.  This is the
recommended deployment pattern for any environment where the bind-
mounted volume's filesystem permissions aren't sufficient credential
protection (multi-tenant hosts, shared CI environments, regulated
infrastructure).

**Tier 2 — OS keyring (default for desktop installs):**

| Platform | Backend |
|----------|---------|
| Windows  | Windows Credential Manager (DPAPI) |
| macOS    | Keychain |
| Linux    | SecretService / libsecret (via dbus) |

A random 256-bit Fernet key is generated on first use and stored via
the [`keyring`](https://pypi.org/project/keyring/) library.  The
application never writes the key to disk itself.  This is the default
for `pip install netcanon` and MSI / desktop-app deployments.

**Tier 3 — File fallback (zero-config bootstrap):**
When neither the env var nor a working keyring backend is available
(typical container deployments without an injected env var), a new
Fernet key is auto-generated and written to
`$NETCANON_DATA_DIR/.fernet_key` with restrictive permissions (0o600
on POSIX; Windows relies on operator-managed directory perms).  The
file persists in the operator's bind-mounted data volume, so
subsequent container restarts decrypt existing profiles.

The key is plaintext on disk, but the disk in question is
`NETCANON_DATA_DIR` — the same volume the operator already chose to
trust for jobs / schedules / device profile JSON.  This is the weakest
tier; production deployments should prefer tier 1 so the key is
auditable through the orchestrator's secret-management surface rather
than living in the data volume.

A `WARNING`-level log line announces the auto-generation event so the
operator can choose to upgrade to tier 1 by reading the file contents,
setting them as `NETCANON_FERNET_KEY`, and deleting the file.

### Migration

On first startup after upgrading from a pre-encryption version, a
credential field that fails Fernet decryption **and does not have the
structural shape of a Fernet token** is treated as a legacy plaintext
value: `decrypt_field()` returns it and signals the caller to re-save the
file with encryption applied.  That migration is transparent and logged
at `INFO`.

A value that *is* token-shaped but fails to decrypt means the wrong /
rotated / lost key, so `decrypt_field()` **fails closed** — it raises
`CredentialDecryptError` instead of returning the ciphertext as if it
were plaintext.  The migration helper logs loudly, leaves the field
untouched, and skips the re-save, so the still-ciphertext value is never
double-encrypted.  The profile still loads, but the undecryptable
credential fails SSH auth at backup time and is stripped from API output
(`DeviceProfilePublic`) — it is never silently accepted as a password.
Restore the original key (or re-enter the credential) to recover; see the
"Key loss" row under Known Limitations.

### In-memory model

`DeviceProfile`, `ScheduleDevice`, and all other model objects always hold
**plaintext** credential strings in memory.  Encryption is a storage-layer
concern only.  Credential fields are **never logged**: the store loaders
decrypt credentials in memory *before* validating, so a validation failure
could otherwise surface the freshly-decrypted secret through a pydantic
`ValidationError`'s captured input.  Both loaders route their error path
through `scrub_exc_for_log`, which formats a `ValidationError` from its field
locations + error types only (never the input value).  Verified by
`tests/unit/test_credential_log_redaction.py`.

### Backup artifacts are stored in plaintext (deliberate; use an encrypted volume)

Credential *fields* are encrypted (above), but the **fetched device
configurations themselves** are written to `configs/<type>/<host>/*.{ext}`
**verbatim, in plaintext** (`netcanon/services/backup_runner.py`).  A running
config routinely contains device-side secrets — `$9$` / type-7 / `$6$` password
hashes, SNMP / RADIUS / IKE keys.  This is deliberate: a backup is only useful
if it is the real, complete config, and the directory is meant to be
human-readable / diffable.  Netcanon does **not** encrypt or redact stored
backups at rest (the sanitiser is an on-demand, bug-reporting-only tool — it
never runs on the backup-write path).

**Recommended at-rest control: an OS-level encrypted volume** — BitLocker (on by
default on the Windows 11 desktop target), LUKS, or an encrypted cloud volume
(EBS / PV) holding `NETCANON_DATA_DIR`.  One layer covers `configs/`, the
credential JSON, **and** the Tier-3 `.fernet_key`, with no application
complexity.  Its ceiling is honest: an encrypted volume protects an **offline**
copy (stolen disk, leaked volume tarball) — it does *not* defend a read by a
process on the live, mounted host, nor a config an operator deliberately copies
off the box.

> **Why not SOPS / app-level file encryption?**  SOPS's value is keeping the
> decryption key on a *different host* than the ciphertext (the model the sibling
> Kontroll project uses for its multi-service control plane).  Netcanon is a
> local-first single app — desktop / server / Docker / MSI all co-locate the
> process, the key, and the ciphertext on one machine — so SOPS cannot deliver
> that separation, and the one decoupled posture it could offer (an off-host key)
> is exactly what Tier 1 (`NETCANON_FERNET_KEY`) already provides.  SOPS is an
> operator-side delivery option for the Tier-1 key, **not** a netcanon feature.
> (Evaluated 2026-06-17 — see `docs/reviews/2026-06-17-sops-evaluation/`.)

---

## Credential Exposure in the Browser

Credentials are **not embedded in HTML**.

- **Dashboard (`index.html`)** — the Saved Device `<select>` options include
  only non-sensitive fields (`type_key`, `host`, `port`, `username`).

- **Devices page (`devices.html`)** — the `data-profile` DOM attribute
  contains only non-sensitive fields (id, name, type_key, host, port,
  notes, created_at).

The browser **never receives the credential.** Every device-profile API
response is serialised through the write-only `DeviceProfilePublic` model,
which omits the password / enable-password fields entirely — so
`GET /api/v1/devices/{id}` returns no secret.  A backup is launched by
submitting the profile **id**; the server then resolves and decrypts the
credential from encrypted storage server-side (`backup_runner`), so the
plaintext secret never crosses the network to the client.

---

## Path Traversal Protection

**File:** `netcanon/storage/file_store.py` → `FileConfigStore.resolve_path()`

All config file access is gated through `resolve_path()`, which:

1. Requires the filename to match `_FILENAME_RE` — a strict regex that only
   accepts the `{DeviceType}_{safe_host}_{YYYYMMDD_HHmmss}[_N].{ext}` naming
   convention.  Any filename containing `..`, `/`, path separators, or
   characters outside that pattern is immediately rejected with
   `FileNotFoundError`.

2. Resolves symlinks (`Path.resolve()`) and asserts the result lies inside
   `storage_dir` before returning the path.  This is defence-in-depth
   against symlink attacks.

Covered by `tests/unit/test_storage.py` → `TestResolvePathSecurity` and
`tests/integration/test_configs_api.py` → `TestPathTraversal`.

The one request that says where a config is WRITTEN is the save of a
translation's output (`POST /api/v1/configs/`).  Its device type and
extension come from the server's own table (`STORED_AS` in
`netcanon/api/routes/configs.py`), never from the request, and its host
must begin with a letter or digit and hold only letters, digits, dots,
colons and hyphens, which the store writes with dots and colons as
hyphens: no separator and no `..` reach a path.  The hosts refused are
in `tests/integration/test_save_translation_api.py`.  The public demo's
proxy does not pass the request, so the demo stores nothing.

---

## Open-in-Editor Endpoint

**File:** `netcanon/api/routes/configs.py` → `open_config()`

`POST /api/v1/configs/{filename}/open` is **only enabled on the desktop
build** (`Settings.open_in_editor = True`).  It is disabled (403) on all
web deployments.

Two additional guards beyond the path traversal fix:

1. **Extension whitelist** — only `.cfg`, `.conf`, `.txt`, `.xml`, `.log`
   may be opened.  Any other suffix returns 400 before filesystem access.

2. **`resolve_path()` guard** — the filename must pass the regex check;
   traversal attempts are rejected with 404.

Covered by `tests/integration/test_configs_api.py` → `TestOpenConfig`.

---

## Input Validation — Operator-Uploaded XML

**Files:** `netcanon/migration/codecs/opnsense/parse.py` (line 169) +
`netcanon/migration/codecs/cisco_iosxe/codec.py` (line 543)

Both codecs parse operator-uploaded XML — OPNsense `config.xml` files
and Cisco IOS-XE NETCONF outputs.  Until v0.1.2, both used Python's
stdlib `xml.etree.ElementTree.fromstring`, which expands internal
entities by default — verified empirically on Python 3.14.4.  A
five-line billion-laughs payload (`<!ENTITY lol "lol">` + `<!ENTITY
lol1 "&lol;&lol;&lol;">` + `&lol1;`) would return the expanded text
rather than raising, hanging the FastAPI worker on memory exhaustion.
External entities (XXE `SYSTEM "file:///etc/passwd"`) are already
blocked since Python 3.7.1, but the entity-bomb / quadratic-blowup
DoS class was live.

v0.1.2 swapped both parse sites to `defusedxml`.  Its reader
(`defusedxml.ElementTree.XMLParser`, through `read_xml` in
`netcanon/migration/codecs/_xml_read.py`) rejects entity-bomb / external-
entity payloads while preserving full compatibility with normal
config XML.  Generation-side ET use (`ET.Element`, `ET.SubElement`,
`tostring`, `register_namespace`) stays on stdlib — those don't
parse untrusted input.  They do WRITE it: ElementTree escapes an
element's text and attributes, but writes an `ET.Comment` as it
stands, so a value of the config in a comment could end the comment
and be written as XML.  A source account named
`x--><user>...</user><!--`, left out of an OPNsense output for its
password and named in the review comment, was an account the source
never had.  Every such comment is built by
`netcanon/migration/_comments.py`, which breaks `--` and a final `-`
where they stand; the VyOS `/* */` comment the same way for `*/`
(`tests/unit/migration/test_a_value_stays_in_its_comment.py`).

Each call site wraps the rejection in an explicit `DefusedXmlException`
clause so malicious-payload rejection produces a clean operator-facing
`ParseError` (`opnsense: refusing potentially-malicious XML
(entity-bomb / XXE attempt)`) rather than a 500 stack trace.

Triage detail: [`docs/security-triage/2026-05-21/`](docs/security-triage/2026-05-21/)
investigations A § alerts #14/#15.

Covered by the normal codec round-trip test suites; a bomb-payload
unit test is on the v0.1.x follow-up backlog.

---

## Input Validation — Host Field

**Files:** `netcanon/models/device.py`, `netcanon/models/device_profile.py`

`DeviceTarget.host`, `DeviceProfileCreate.host`, and `DeviceProfileUpdate.host`
all run through `_validate_host()`, which accepts only:

- Valid IPv4 addresses (`ipaddress.ip_address()`)
- Valid IPv6 addresses
- RFC-1123 hostnames (alphanumeric labels, hyphens, dots)

Any other value (path separators, semicolons, spaces, shell metacharacters)
is rejected with a Pydantic `ValidationError` → HTTP 422.

Covered by `tests/unit/test_models.py` → `TestDeviceTarget` host validation cases.

---

## Input Validation — Device Declarations

**Files:** `netcanon/models/port_inventory.py`, `netcanon/migration/device_models.py`,
`netcanon/api/routes/_migration_helpers.py`, `netcanon/migration/deployment_detect.py`,
`netcanon/migration/codecs/aruba_aoss/deployment_detect.py`,
`netcanon/migration/codecs/aruba_aoscx/deployment_detect.py`,
`netcanon/migration/codecs/cisco_iosxe_cli/deployment_detect.py`,
`netcanon/migration/codecs/arista_eos/deployment_detect.py`,
`netcanon/migration/codecs/mikrotik_routeros/deployment_detect.py`,
`netcanon/migration/codecs/fortigate_cli/deployment_detect.py`

A plan or inventory request may declare a device: a model family, a mode,
members and modules.  The declaration only ever selects among entries the
server has already loaded; it never supplies a port name, a count or a path.

- Unknown fields **inside a declaration** are rejected (`extra="forbid"`), so
  a misspelt `modules` is a 422 rather than a silently empty bay.  The plan
  request itself still ignores unknown top-level keys, as it always has, so a
  misspelt `source_deployment` is not caught as a misspelling: beside a
  `target_profile` the response simply carries no `port_mapping_plan`, and
  beside a `target_deployment` the request is refused as a target declared
  without a source.
- A request is bounded.  A deployment holds a capped number of members
  (`MAX_DEPLOYMENT_MEMBERS`), each resolved against a family the server has
  already loaded, and every name in it has a capped length
  (`MAX_DECLARED_NAME`), so a request cannot make the server build a port list
  larger than the loaded families allow.  A member id is an integer and
  nothing else: `"2"`, `2.0` and `true` are refused rather than coerced.
- The vendor is taken from the codec the request names, never from the body.
- A deployment that names an unknown model, mode, bay, module or member id,
  and a profile key that is unknown, belongs to another vendor, or has no
  module of the name given, is a 422 that says what was wrong.  Mode, bay,
  module and member-id errors also list what is allowed.
- Which declarations may be combined is checked in the route helper and
  refused with a short string.  It is deliberately not a validator on the
  request model: a pydantic error raised at the body level echoes the whole
  body — the pasted config included — in the 422.
- A field-level validation error is a 422 whatever the input.  The error
  body is written ASCII-escaped, because it echoes the offending value and a
  lone UTF-16 surrogate (valid JSON, `"\ud800"`) cannot be encoded as
  UTF-8: FastAPI's default handler turned such a request into a 500.  A
  `NaN` or `Infinity` the request parser accepted is echoed as text, so the
  body is always strict JSON.  This handler is application-wide.
- A name in a rename map (`port_rename_map` and the local-user and SNMP
  maps) must be text that can be written back.  A job echoes those names,
  and one holding a lone surrogate could not be serialised: it is refused
  with a 422 that echoes the map, never the pasted config.
- A target in `port_rename_map` is a name or `null`.  A blank one (empty,
  only white space, or only control and format characters — a NUL, a
  zero-width space, a byte-order mark: anything with no character
  that is drawn) is refused with a 422 on every plan endpoint,
  with devices declared or not: taken as a name it was written into the
  generated config as an interface with no name, and — an entry being
  what settles a name a job is held for — it would have cleared that
  hold without deciding anything.  The refusal's message names the
  keys, cut short, and at most five of them.  (The `input` member of
  that 422 is the map as it was sent: a field's refusal carries the
  field's value and nothing else of the body, so never the pasted
  config.)
- An operator's `port_rename_map` target is read as the declared target
  device spells its ports where another letter case cannot be another
  interface on the target platform (it has no case, or it names every
  interface itself), and
  a blank target that reaches the pipeline without passing the request
  model (a caller in Python) is set aside.  So a target that differs
  from a port only in case or surrounding space cannot be passed off as
  another port, and a blank cannot be passed off as a decision.  An
  abbreviation the device
  would accept (`Gi1/0/1`) can: it is not recognised as the port, and is
  reported as a target the model does not list rather than as two ports
  on one.
- A name in a rename map is not otherwise restricted: it is written into
  the generated config as typed (a request that declares devices strips
  white space from the ends of a target first), but for a line break or
  a control character, which no value of the tree is written with: each
  run is a space, and the job says so ("Config Text (what reaches the
  output)").  A format character -- a zero-width space between two
  letters -- is written as typed.  The map is the operator's own
  input to their own output; it is noted here because the output is a
  config someone may paste into a device.

Model-family YAML is operator-authorable, and is trusted like a device
definition: these checks stop a mistake, not an attacker with write access to
the definitions directory.

- It is read with `yaml.safe_load`.  A YAML alias is refused outright, which
  removes a self-referential document, an alias bomb and the merge key in one
  rule; a duplicate-key check then walks the composed node tree and constructs
  nothing.
- It is validated against a schema that forbids unknown keys.  A family name,
  model key and module SKU must be a plain token, so a key YAML would read as
  a number or a boolean is an error rather than a model called `True`.
- Every bay-and-module combination of a model is compiled before the family is
  registered.  Each dimension of that work is capped: the ports of one group
  (`_MAX_GROUP_PORTS`), the groups of one panel or module
  (`_MAX_PORT_GROUPS`), the member ids of one mode, and the combinations of one
  model (`_MAX_BAY_COMBINATIONS`).  Each is bounded on its own; their product
  is not, so a file that stays inside every cap can still take minutes to
  compile.  That is a slow start caused by the operator's own file, not a
  hang: the file is compiled or refused, and the application then starts.
- A file that cannot be loaded for any reason — unreadable, not UTF-8, not
  YAML, the wrong schema — is logged and skipped.  It cannot stop the
  application starting.
- A family in an operator's directory can add new families.  It cannot replace
  a shipped family, nor add a model to one: a file that re-declares a shipped
  family is refused whole.
- It cannot award itself the strongest evidence grade.  `capture` means a
  test re-proves the claim against a committed fixture, so only the claims
  listed in `PROVEN_CAPTURE_CLAIMS` — which the shipped-data test requires to
  equal the claims it re-proves — grant it.  An entry is the whole claim
  (family, fixture, mode, and each member's model, id and modules), so this
  holds wherever a file is loaded from: a claim that cites a proven fixture
  for another model is a different claim, is logged, and grants nothing.

`POST /api/v1/migration/detect-deployment` reads a pasted or stored config
and proposes the device it came from, and checks a device the request
declares (`declared`).  A declaration is compiled before the text is read,
with the bounds `/inventory` holds it to, and its check is capped as the
proposal's is.  It only reads: nothing is translated
or stored, the pasted text is capped like a plan request's, and it runs the
same parser a translation would — after a detector of its own, a set of
line-anchored patterns over the whole text.  The text is not vouched for, so
those patterns are bounded in what they take, each line is matched by itself,
and none is applied to a fragment of unbounded length (two of the AOS-S
detector's are applied to the banner's id, which is at most thirty-two
characters; the Catalyst detector has one pattern, for a `switch N
provision` line, and the AOS-CX detector two, for a `vsf member N` line and
the `type` line under it, each matched against one line): the detector's
work grows with the length of the text and no faster.  Each reads the lines with a banner's text emptied, as its
parser does, so a banner's words are not hardware.  (The parser's own cost on that text is the same as on a plan
request.)  The answer quotes the hardware lines only as far as the part
number — a member line's MAC address comes after it and is never read — and
lists, in `missing_ports`, port names the config uses that the proposed device
lacks; those are whatever text the config has where a port name goes — the
first few are repeated inside a note — so a client escapes both before showing
them.  What the config states is held to the bounds of a declaration
(`MAX_DEPLOYMENT_MEMBERS`): past them there is no proposal and a note, not an
error.  A line past the detector's own bounds on a part number or a member
number is not read, and a note counts such member lines, module lines and
`module 1` lines.
The evidence, the list of missing ports and the notes are capped
(`MAX_EVIDENCE_LINES`, `MAX_MISSING_PORTS`, `MAX_NOTES`, `MAX_NOTE_LENGTH`), a
list that was cut says so (`missing_port_count`, or a note), and
a note spells out a few member numbers and counts the rest.  A port name the
answer repeats is the config's own text and has no length of its own: each is
cut to `MAX_PORT_NAME_SHOWN` characters in `missing_ports`, and shorter still
in the note that names the first few, which is written after the detector's
notes were capped and stays within `MAX_NOTE_LENGTH` whatever a port is called
(`tests/unit/migration/test_deployment_detect.py`).  A detector that
raises is answered the same way, and the log line carries the exception's type
only; so is a parser that refuses the text.

Covered by `tests/unit/migration/test_device_models.py` (each bound is tested
at its boundary, against the named constant),
`tests/unit/migration/test_device_models_shipped.py`,
`tests/unit/migration/test_deployment_detect.py` (text made to be slow,
against every registered detector and against each pattern of each one;
the caps; no MAC-shaped string anywhere in a proposal) and
`tests/integration/test_migration_models_api.py`.

---

## Input Validation — Config Text (what it costs to read)

**Files:** `netcanon/migration/_tier3_detection.py`, every codec's
`codec.py` (`probe`), `parse.py` and `render.py` under
`netcanon/migration/codecs/`, `netcanon/services/migration_detect.py`,
the probe and prompt patterns under `netcanon/definitions/library/`,
`netcanon/migration/limits.py`, `netcanon/api/routes/_migration_helpers.py`
(a request's scope, its turn and its answer)

A config is whatever was pasted.  `POST /api/v1/migration/detect`, `/plan`,
the per-pane plan endpoints and `POST /api/v1/sanitize` hand it to code
written for real configs.  The pasted text is capped in length (10,000,000
characters on a plan request); the cap bounds the size of the text, and
neither the time nor the memory that reading it takes: code can take time
that grows with the square of the text, and a few bytes of it can stand for
thousands of entries.  The server is one process and a pattern at work does
not let its other threads run, so one such request delays every other.
What a request may make is counted and limited, and a parse that runs past
the request's deadline is stopped; both are described at the end of this
section, with what they do not cover.

Five shapes did, and were mended:

* **A line-anchored pattern that began with `\s`**, applied to the whole
  text under `re.MULTILINE`.  `\s` matches a newline, so from every line
  start the pattern walked to the end of the run of blank lines it was in.  A
  probe window of lines of spaces held detection for about a minute; a parse
  of a 32 KB run took up to two seconds and quadrupled with each doubling.
  Such patterns now begin with `[^\S\n]` — white space that is not a newline.
* **A lazy value in front of trailing white space**, or two runs either side
  of a separator that each could take it: a run of spaces inside a Dell OS10
  route line, or after an IOS-XR `ntp` line, cost its square.
* **A search that started again inside the run it had just crossed**: a
  trailing number in a port name made of digits and then a letter; the
  RouterOS key=value pattern on a long word.
* **Code that was no pattern**: RouterOS line continuations were joined by
  adding to one string, which was copied for every line it grew by.  Parsing
  3 MB of continued lines took two and a half minutes.
* **A handler that looked through everything the earlier lines had made**,
  once per line: the routing instance of a `vrf` line, the static routes so
  far, every interface for each `trunk` line, every earlier VLAN for each
  `vlan` stanza.  Nothing in such a config is odd; the cost was the square of
  the number of its stanzas.  Measured before the change: 6,000 RouterOS DHCP
  networks and their pools (0.5 MB), 37 seconds; a FortiGate `config system
  interface` block written 10,000 times (1.8 MB), 14; 12,000 AOS-S RADIUS
  hosts (0.6 MB), 15; an Arista `interface Vxlan1` stanza written 6,000 times
  (0.8 MB), 9; 16,000 Junos static routes (1 MB), 7.  Each is now under a
  second: the record is found by key, and a pass over the whole tree is made
  once.  Mended in the Arista, AOS-S, FortiGate, Junos, OPNsense and RouterOS
  parsers, in the switchport-to-VLAN projection the switch codecs share
  (where AOS-CX and Dell OS10 had it), and in the Tier-3 detector every CLI
  parse runs, which looked through the labels it had found for each new
  one: 40,000 `class-map` lines (1.1 MB) took nine seconds.

The same shapes in the shipped device definitions — probe patterns, which
the collectors apply to what a device printed, and prompt patterns — were
mended with them.

One more was found afterwards, in code that search had passed.  The Junos
parser cut comments out of hierarchical text with a pattern (`/\*.*?\*/`),
and ran it over every Junos text before the form of the text was known.
From each `/*` the pattern read on for the `*/`, and with none in the text
it read to the end every time: 8,000 set-form lines that each hold a `/*`
(a third of a megabyte) took seven seconds, sixteen times what a quarter as
many took.  Comments are now recognised in the tokeniser's own walk over
the characters, only where a token can begin, and a set-form text is known
for set-form by its first statement.  The search builds, for a pattern, a
run after what the pattern needs first; it does not write what the pattern
needs first many times over, which is this text.  A text for this one is
pinned in the test module.

And one that was no pattern and not this project's code: the words of a
Junos `set` line were split by the standard library's `shlex`, which adds a
character at a time to a string it keeps on itself, and so copies a word for
every character of it.  One word of 400,000 characters in a line took over a
second, one of 1.6 MB about three minutes.  The search times runs of white
space inside a capture's lines, not one long word.  The Junos parser splits
its lines itself now, in time that fits the line, and its splitter is
compared with `shlex` on every short line and on random longer ones
(`tests/unit/migration/codecs/juniper_junos/test_set_line_words.py`); two
texts are pinned for it.

With the splitting out of the way the stanza search read the Junos parser
again and reported what it had been too slow to see: each `set snmp v3`
line found its user by reading every user so far (32,000
`security-to-group` lines, fifteen seconds).  The user is found by name
now, and a text is pinned.  The search also reported, for Junos, units of
the first kind in the list below — many addresses on one unit.  That is
mended there, and with both changes the search reports no unit for Junos.

The same parser now also drops, before it judges the form, the lines of
the terminal session a capture was copied from (a prompt, `{master:0}`,
`[edit]`, a pager's prompt, a Markdown fence): one pattern over the whole
text, each alternative anchored to a line that begins with a character
that is not white space, bounded in what it takes, and with one way only to
reach the end of the line.  A `deactivate` line's path is held as the path
alone — a line is walked along the paths once, with nothing kept for each
word of each path — and a row that names a statement left out is cut after
the first word that names a secret.

Results are unchanged on every config in the repository and the development
corpora: detection, every codec's probe and every codec's parsed tree were
compared before and after, and every committed capture was replayed through
the plan endpoints.  What did change in meaning is in each case the defect,
or a text no device prints: a pattern for an *indented* keyword no longer
matches that keyword at the left margin when the line before it is blank; a
device-definition probe for a value no longer takes a value that is only
white space; the RouterOS export banner has to be on one line; and in a
prompt pattern the user or host part can no longer contain the separator
that follows it.

The control is a search for work that grows faster than the text, rather
than a list of patterns: `tests/unit/test_untrusted_text_cost.py` builds, for
every regex the product holds, texts from that pattern's own structure, and
times every public codec's `probe` and `parse` on a real capture with a run
put into it.  The fifth shape has a search of its own,
`tools/stanza_cost_search.py`, which writes every line and block of every
committed capture many times over, and of every other codec's captures
translated onto the codec (a block again with the lines under its
first that hold a number left out, too), and every two kinds of top-level line whose
first words agree and then part (a view and a user, a pool and a DHCP network)
many times over together (and, asked with `--kinds inside`, every two kinds
of line one step inside one block; asked with `--kinds apart`, two
top-level stanzas whose first words differ; asked with `--kinds across`,
a record of each of two sections; asked with `--kinds lines`, a top-level
line and a top-level kind of another first word; asked with `--order
turn`, one of each in turn), and with `--stage render` times each codec's
renderer on the trees its parser makes of those texts; it takes minutes and
is run by hand, and the handlers it found are pinned in that test module,
each with a text of its
own, and so are the lookups an independent read found without one.  So is
each place found since: a record that is given many lines, and work that is
done after the parse.  For the first of those the module also reads the
source, with no clock, for a list that one function both looks through and
adds to; a new one fails until it is mended or listed with its bound.  On the
tree before this change it reported 51 units in six codecs, and after it
none - a verdict from timings, which one run in three can put a unit back
into on a busy machine.

**A search is not a proof.**  It does not reach a pattern assembled at call
time from parts that are not literals and not kept where no committed input
makes the product assemble it (one that a committed input does is recorded
as the product runs and timed like any other), a handler for a line no
capture has and no translation onto the codec writes, work that needs two
kinds of stanza to grow together where they
are not two such top-level lines (two kinds inside one block or a config
written all in braces, two top-level stanzas whose first words differ,
two kinds in two blocks, or a top-level line and a kind of another first
word, unless the search is asked for them, and then not past the first
ten kinds of stanza of a text, nor past the first record of each of the
ten sections of a text that hold the most records, nor past the ten
top-level kinds of a text that hold the most units;
a kind past the first twelve after one path, or the first eight
inside a block; a reader that looks, for each line of the earlier kind,
through what the later kind made, unless the search is asked for the order,
and then not where a RouterOS section line it writes again holds a command,
nor, for two records in two sections, where the parser does not read a
section written again as it reads it once), records of an XML list whose
entries share one element name and are told apart by no number in the
text under them, a copy of XML whose numbered name or value the parser
refuses, or code
that is slow on a shape the search does not build; the second to fifth shapes above were each found
after an earlier version of the search had passed.

**More were mended after those five.**  None changes an output: every
committed capture parses, renders and translates onto every codec as it did,
and so does every text built to reach the mended lines, with repeats in it
and its values out of order.

* **A list of one record that a line adds to after reading it.**  The
  addresses of one interface, the members of one LAG, the route targets of one
  VRF are kept in a list, and a line that adds one first looked for it there
  — or compared a new address, field by field, with every address the record
  had, or wrote the list again for each line that took something out.  Many
  lines for ONE record cost their square, and no index of the records helps:
  there is one record.  Measured before the mend: 32,000 addresses on one
  Junos IRB unit (2 MB), 12 seconds; 8,000 secondary addresses on one AOS-CX
  SVI (0.3 MB), 28; 32,000 RouterOS NTP servers (0.8 MB), 24; 32,000 Junos
  SNMPv3 users (3 MB), 20; and in one AOS-S VLAN, 320 lines of `untagged
  1-1000` and then 320 of `no untagged` (13 KB), 4.  Each is about a second
  or less now, but the SNMPv3 users, which take about two.  The look is by key (`Uniques`, beside `GrowingIndex` in
  `netcanon/migration/codecs/_helpers.py`).  Mended in every parser that had
  it, and in the reverse projection, where an honest config reached it: 48
  AOS-S ports tagged in 4,000 VLANs took two seconds to parse.
* **A scan of another list, once for every item**, in what a request does
  after the parse.  To find the parent of each VLAN, the OPNsense renderer
  walked every interface for every LAG, and again for every member: 400
  VLANs, port-channels and member ports (55 KB of IOS-XE) took 12 seconds to
  render.  The port-name translator read every name it had translated for
  each name two ports shared (16,000 such pairs, 1.2 MB: 15 seconds); the
  plan made with both devices declared asked every interface about every LAG
  (8,000 of each, 0.5 MB: 9); the NX-OS renderer looked each route target of
  a VRF up in the other list; the VyOS renderer compared every SNMPv3 user
  with every one it carried.  Each builds its index once now, and is under a
  second on those texts.
* **What the switchport projection made and then dropped.**  For a trunk
  whose list is wide, a VLAN record and a membership were made for every id of
  the list, and all but the declared ones were dropped on the next line.  50
  Arista trunks that each allow VLANs 2-4000 (5 KB) took 180 MB to parse; so
  did 48 trunks that state `1-99,101-4094`, which is an ordinary way to write
  a trunk.  The projection is now told what its caller keeps and makes
  nothing else: those texts take a megabyte or two.  The ids of a list are
  built from one shared tuple of ints, so an id on a port costs the 8 bytes
  of its place in the list where it cost 38; and a membership costs some 45
  bytes while it is stamped, where it cost 800.
* **A repeat of a group, which holds memory for every time round.**
  Python's `re` keeps a record of each time a group's repeat goes round
  (`(?:[^"\\]|\\.)*` inside quotes, `(?:,\w+)+`, `(?:[ \t].*\n)+`) until the
  match ends -- 50 to 200 bytes for each character it takes -- where a
  repeat of one character class keeps none.  Its time is linear, so no
  clock found it: an AOS-S `snmp-server location` line of a megabyte held
  194 MB to parse, on a demo instance of 256 MiB.  The patterns that had
  it, in the AOS-S, RouterOS and IOS XR parsers and the host validator,
  are possessive now (`*+`, `++`), hold nothing for each character, and
  match what they matched on every text of an exhaustive set of short
  ones.  The name of a stored file, whose pattern has to give pieces
  back, is not matched past 255 characters, the longest name NTFS and
  ext4 hold.  `tests/unit/test_untrusted_text_cost.py` reads what every
  regex holds for each character of the texts it builds, by
  `tracemalloc`, which a busy machine does not move.

**What a request may make, and for how long.**  Two more things were
measured and left by the changes above, and are closed now: what a config
expands to, and the product of two kinds of stanza that grow together.  A
third is closed in part: time.

A range is a few bytes that parse to thousands of entries, `all` is 4,094
-- and so, on IOS-XE, NX-OS, EOS and AOS-CX, is a trunk that states no
allowed list at all, which carries every VLAN there -- and two honest counts
multiply, so the size of a request bounds neither the memory it takes nor
its time.  The product therefore COUNTS what a request
makes (`netcanon/migration/limits.py`): at each place where a few bytes
become many entries, before the entries are made; once more on every
finished parse, whoever made what it holds; and the length of every output.
Past a limit the request is refused, in a sentence that names what was
large, how large, and the limit.  What is counted is entries and characters,
never bytes of memory: an operator can check "1,000 trunk ports x 1,000
VLANs" against a device.

| Limit | What is counted | `small` | `standard` | `large` |
|---|---|---:|---:|---:|
| `vlan_ids` | VLAN ids that lists and ranges name (`2-4000`, `all`, `except 7`); the 4,094 of a trunk that states no allowed list, where that is every VLAN (IOS-XE, NX-OS, EOS, AOS-CX) | 1,048,576 | 16,777,216 | 67,108,864 |
| `memberships` | one port in one VLAN's port list, or in one LAG | 50,000 | 1,000,000 | 4,000,000 |
| `ports` | different ports that port ranges name; ports that only a VLAN's or a LAG's list names | 2,048 | 8,192 | 32,768 |
| `interfaces` | interface records, wherever one is made | 2,500 | 50,000 | 200,000 |
| `routes` | static routes, wherever one is made; a RouterOS route with a list of gateways is one for each gateway | 50,000 | 500,000 | 2,000,000 |
| `copies` | entries a Junos `interface-range` copies onto its members; statements a Junos group's wildcard gives to each name it matches, and a Junos group applied below the top level to each level that names it; lines an OS10 `interface range` of Ethernet ports is written out as, for each of its ports; lines of an NX-OS port profile or an IOS-XE interface template, for each interface that takes it | 10,000 | 100,000 | 400,000 |
| `words` | words of set commands written out from block-form Junos, or from a Junos set line's bracket list | 250,000 | 4,000,000 | 16,000,000 |
| `text` | characters of an output; of the nested blocks VyOS set lines are written out as | 8,000,000 | 64,000,000 | 256,000,000 |
| `seconds` | the time one request may take | 20 | 120 | 600 |

One setting chooses the column, by name: `NETCANON_CONFIG_LIMITS` for the
server, the Docker image and pip; **Preferences... -> Config size limit**
in the desktop application; `--limits` on the command line.  The default is
`standard` on both platforms.  `unlimited` is no limit and no deadline.  A
value that is none of the four stops the server at startup: it is not read
as "no limit".  Work that asks for no limits -- a tool, a test, a caller
added next year -- runs under `standard`.  The set also says how many
requests a server works on at once: one under `small`, and no limit under
the others ("Requests at once", below).

A refusal is a result and not a fault.  The endpoints that return a job
answer 200 with a `failed` job whose `error` begins `refused:` and whose
`refusal` carries the same as data (never `parse failed`, which the migrate
page reads as "the wrong vendor?"); the sanitiser answers 413, as it does
for an upload over its byte cap; `detect-deployment` still proposes the
device and says in a note why the proposal was not checked against the port
names; the command line exits 2.  What a refusal quotes from the config --
the range that passed the limit, a port name -- goes to the client and never
to a log: the log line has the name of the limit and the counts.  A request
that did not get a turn ("Requests at once", below) is refused the same
way, with `at_once` as the limit -- except that the sanitiser and `detect`
answer it 503 with `Retry-After`, not 413: nothing was too large, nothing
of the config was read, and the same request can be sent again.

A crash is logged the same way.  A codec that crashes on a config can
raise an exception whose message quotes the line it was reading -- a
password, a key, a community -- and a logged traceback writes the message
under the frames.  The loggers that can log such a crash write the
traceback with every frame and every exception's type and none of their
messages, notes, causes' and contexts' messages included
(`netcanon/logging_config.py`, `keep_exception_messages_out`): the
pipeline's own (`run_plan`'s parse, render and unexpected-error nets),
the sanitiser's crash net, the application's handler of an unhandled
error, and `uvicorn.error`, on which uvicorn logs that error again.  The
message still goes to the client that sent the text: the job's `error`,
or the sanitiser's 422.  `tests/unit/test_a_crash_log_holds_no_config_text.py`
plants a secret in the exception on each of those paths and reads the
captured log for it, and keeps a table of every module of `netcanon` and
`netcanon_desktop` that logs a traceback, with the reason no config text
reaches the ones the filter is not on; a module that starts to log one
fails it until it is in the table.  Not covered: a message put into a
log line's own arguments (`logger.error("...: %s", exc)`), which no
module on a config-text path does today, and which the table does not
look for.

What the texts measured above do now:

* One AOS-S line of 800 ranges of 1,001 ports (11 KB): refused at the ninth
  range, in a hundredth of a second and under two megabytes.  It was 295 MB
  to parse.
* 1,000 Arista trunks that each allow VLANs 2-4000 (89 KB): read under
  `standard` (32 MB of ids), and written by every target as a range, a
  short line a trunk.  Up to 0.8.2 IOS-XE and EOS wrote a list id by id,
  and it was 19 MB of output; a list whose ids do not run (every other
  id) is still written id by id, and the lines that carry such lists are
  counted from the lists before a character of them is written.  Under
  `small` it is refused at the 263rd trunk.
* 1,000 trunks that allow every VLAN and 998 declared VLANs (118 KB): a
  million memberships, which is the `standard` limit exactly.  One trunk
  more is refused before the first membership is stamped: the product is
  known as soon as the two counts are.  (A trunk allows every VLAN by
  saying `all`, or, where a trunk carries every VLAN by default, by
  stating no allowed line at all.  Such a trunk is on VLAN 1 as well,
  whether or not the config declares it: where it states no native VLAN
  it has its platform's default, which is VLAN 1 on IOS-XE, NX-OS, EOS
  and AOS-CX (the vendors' sentences are in
  `docs/vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md`),
  and it carries that VLAN untagged.  That is a VLAN beside the 998, and
  the port's untagged place in it is counted beside the tagged one it
  replaces.)
* 10,000 IOS-XE trunks that state no allowed list (0.6 MB): each carries
  every VLAN there, and the tree says so with the 4,094 ids, some 35 KB a
  trunk.  It is counted as the word `all` is, before its list is made --
  the stanza is two lines, and no character of it stands for the ids.
  Made, the 10,000 are 362 MB of tree.  Under `standard` the 4,099th is
  refused, in half a second, at 159 MB; under `small` a config of such
  trunks is refused at the 257th.  So is what the same parsers make
  beside it: the every-VLAN list a first `add` or `remove` starts from.
  (A stanza met again is the same record with the same list.)  Reading such trunks grows with their number and no faster, and
  so does writing them: a renderer that chooses a port for each VLAN
  asks what a trunk's list says once a port, not once a port for every
  VLAN.
* The ports a Junos `interface-range` names (`member-range`, numbers in
  square brackets) are counted before one is made, and its addresses
  and VLANs before they are copied onto its members.
* An OS10 `interface range` of Ethernet ports is read as each port it names
  with every line of the stanza, so a few bytes name many ports: `interface
  range ethernet1/1/1-1/1/999999999` is a billion.  Its lines are counted
  (`copies`) and then its different ports (`ports`) before one is written
  out: that stanza, 85 bytes of config, is refused at once under every
  limit set, using next to no memory.  200 ranges of 48 ports of ten lines
  each (55 KB) are refused under `small` at the 19th range (10,032 lines),
  using under half a megabyte, and under `standard` at the 171st (8,208
  ports), using under two, in a few hundredths of a second.
* An NX-OS port profile or an IOS-XE interface template is written out
  into each interface that takes it, and an NX-OS profile that inherits
  another is that one's lines as many times as it inherits it: the
  lines are counted (`copies`) before they are made, the profile's and
  then each interface's.

Counting found more of the same, each bounded now.  **The cap on the text
does not bound memory**: 50,000 interface stanzas of one line each are 0.9
MB of text and 240 MB of request, so an interface is counted where it is
made.  Block-form Junos writes the whole path again for every statement
under it (a 5,000-word path over 790 statements, 43 KB, was 295 MB and five
seconds): counted in words -- the `deactivate` line written for a statement
marked `inactive:`, and the line that stands for an empty block, with the
rest.  So is a Junos set line's bracket list (`vlan members [ A B ]`), a
statement a value with the line's path again.  A VyOS set line becomes nested blocks, each
indented once more, so what a line becomes grows with the square of its
depth: counted in characters; and a set line nested more than 64 levels deep
is a parse failure, where past about a thousand it was an unexpected error.
The AOS-S renderer reads the `trunk` lines and VLAN lists it writes back
with the parser's own reader, to know which ports a line gives back: a port
name with a hyphen in it comes back as a range, so what that reader makes is
counted on the render as it is on a parse (`memberships`, `ports`).

**Time.**  A request has one deadline, and every parser looks at it: in
every loop over the lines of a config, in the projection's passes, at every
count, and when a stage starts -- a request that is out of time does not
begin another parse or another render.  Past it the request is refused like
any other, with `seconds` as the limit.

**Requests at once.**  Every limit above is for ONE request, and requests
at once add up: under `small`, two of the largest requests at once ended a
256 MiB instance that either of them fitted in.  So under `small` -- and
under no other set -- a server works on one request that reads config text
at a time.  Every handler that takes config text opens the server's scope
(`limits.server_scope`): the seven endpoints that return a job, the
sanitiser, `detect`, `detect-deployment` and the save of a translation's
output (`POST /api/v1/configs/`); a test finds such handlers by
what they take and fails for one that does not.  The scope takes the
request's turn:

* A request that finds the place taken waits, in order of arrival.  Its
  deadline runs from when it ARRIVED (below), so the wait is time it has
  spent, and a request still in the line when its deadline passes is
  refused in words that say the server was busy and to send it again.
  So is a request that got its turn after a wait and then ran out of
  time: it is told how long it waited, and is answered as busy --
  `at_once` in a job, 503 with `Retry-After` from the sanitiser and
  `detect` -- and not as slow, because nothing was slow but the server.
  (A request that did not wait and ran out of time is refused for its
  time, as above.)
* At most 2 requests wait.  One more is turned away at once, in the same
  words: a request that waits holds a thread of the pool the pages are
  served from, and its body.
* **A request is counted when its headers arrive, before its body is
  read.**  A body is memory, and it was read before the request could ask
  for its turn, so requests that arrived together added up however few of
  them were let work.  The application's outermost middleware now counts
  a request to any of those handlers, by its method and path, when its
  headers are in.  There are 3 places: as many as may work and wait.  One
  more request is answered there and then -- 503 with `Retry-After`, the
  busy sentence -- and its body is never read, whichever of the handlers
  it was for (the seven that return a job answer 503 here too: there is no
  job to make of a request nobody read).  The test that finds the
  handlers by what they take fails for one that is not counted.  A
  `GET`, `/health` and the pages are never counted.
* **A request has its time from its arrival, for all of it.**  A request
  that has a place and has sent no body holds the place, and a client
  that sends no more would hold it for as long as it kept the
  connection.  What bounds it is the request's deadline, which runs from
  when its headers arrived: a body that has not arrived by then is
  answered 408, in words, and the connection is closed.  The place comes
  back on every way out -- an answer, a refusal, an exception, a client
  that left while sending, waiting or reading.
* The turn is given back on every way out -- an answer, a refusal, an
  exception, a client that went away -- and is not given back before the
  request's answer has gone out, because an answer is memory too.  A
  client that does not read its answer cannot keep the turn: past the
  request's deadline it is taken back for whoever is waiting.
* **A late answer is refused before it starts.**  An answer that holds
  a config -- a job's output, a sanitised text -- is not begun once the
  request's deadline has passed: the request is refused, as busy (`503`)
  if it had waited for its turn, and for its time (`413`) if it had not.
* **An answer nobody reads is abandoned at the request's deadline.**
  Taking the turn back left the answer where it was -- tens of megabytes
  that no client was reading -- and four such answers, one after the
  other, ended an instance.  At the deadline an answer that has not gone
  out is let go: nothing more of it is sent, what was held for it is
  freed, and the connection is closed.  The log has a line for each, with
  byte counts and a path and nothing of the request.  So **under `small`
  an answer has the request's 20 seconds to be read in**.  A client that
  reads, however slowly, is not cut inside them; the largest answer
  `small` admits, read at a megabyte a second, is not read in them and is
  cut.  To make "gone out" mean it, an answer is handed to the server 64
  KiB at a time: a server takes whatever it is handed into its buffer at
  once.
* **The connection of a client that takes nothing is ended by the
  system.**  A server closes a connection once what it has written has
  been taken; a client that takes nothing keeps the connection, and
  what the system holds for it is charged to the server.  Nothing in
  the application can end such a connection, so `netcanon serve` -- the
  entry point of the Docker image -- starts the server on a socket that
  asks the system to: `TCP_USER_TIMEOUT`, set on the listening socket
  and so on every connection accepted from it, to the seconds a request
  may take.  A client that takes something, however little, starts the
  time again.  This is Linux's option: on another system nothing is
  set.  And it is the launcher's doing: **a server started another way
  (`uvicorn netcanon.main:app`) binds its own socket and does not have
  it** ("Not bounded", below).  The desktop application's embedded
  server is started the same way as `netcanon serve`, on a system that
  has no such option.
* The wait is on the worker thread a handler runs on, never on the event
  loop: `/health`, the pages, and every endpoint that reads no config text
  are not behind it.
* Work that is not a request to a server -- the command line, a tool, a
  caller of the library -- takes no turn and never waits.

`standard`, `large` and `unlimited` limit no requests at once.  The desktop
application runs `standard`, and one user at a desktop has nobody to wait
behind; on a server it is the operator who knows the machine and how many
use it, and who chooses the set.

Two things were found by measuring this in such a container, and neither
is a limit.  **An answer is written a piece at a time.**  Left to the
framework, a job is made into its answer in five passes (the model to a
dict, the dict validated into a second model, that to JSON-ready values,
those to a string, the string to bytes), and a job's validation report has
a path for every membership: the answer to the largest job `small` admits
is 38 MB, and making it cost more than the translation.  The job is now
written straight to JSON, a field or a run of a long list at a time, under
every set; the bytes and the `Content-Length` are the ones the framework
sent, and a test compares the two job by job.  **Freed memory is handed
back.**  The C library keeps what a thread freed for that thread, and a
server runs its requests on whichever thread is idle, so requests in turn
on different threads left the process holding what all of them had used.
Under a set that limits requests at once, a request that has taken its
turn first hands freed memory back to the system (`malloc_trim`, on Linux
with glibc; nothing elsewhere).

**What the deadline does not stop.**  A handler here is a thread, and a
thread cannot be stopped from outside; only work that looks at the clock
stops.  A renderer that writes XML looks: such an output is built once, and
it is held to the limit on its length, and its request to the deadline,
while it is built.  The other renderers do not look.  Neither does a
transform between the
stages, the walk that builds the validation report, the encoding of the
answer, or one long call into C (a pattern at work, a sort, the XML parser
reading a whole document).  A request whose time runs out in one of those is
not interrupted.  If that was its last stage, **the job comes back as any
other job does** -- `completed` or `partial`, with no word about the limit.
What bounds a renderer that does not look is the counts: it writes a tree
that passed them.

**Not bounded, stated once:**

* **Requests in flight, under every set but `small`.**  Every limit is for
  one request.  Under `standard`, `large` and `unlimited` several at once
  multiply all of the above, and nothing counts them.
* **Connections, under every set.**  Nothing in the application limits how
  many connections a client opens or how long it keeps one.  Under
  `small` what a connection can make the server hold is bounded as
  above -- no body is read without a place, a body has the request's
  seconds to arrive, an answer is abandoned at the deadline -- and under
  `netcanon serve` on Linux the system ends the connection itself.
  Measured in a 256 MiB container so started: 400 clients that asked for
  the migrate page and read nothing took the instance to 103 MB; forty of
  the largest answers one after the other, none of them read, to 198 in one
  run and 206 in another.
  **Without the system's part** -- a server started another way
  (`uvicorn netcanon.main:app`), or on a system with no such option -- an
  abandoned answer's connection lasts until its client lets go, with
  about 3 MB of socket buffer charged to the server: 21 of them were
  all the memory the instance had, and it was gone after the next.  Under the
  other sets none of this applies: every body is read whole, and an
  answer nobody reads is kept whole.  What bounds connections is whatever
  stands in front, or the server's own limit on them.
* **A request whose client has gone is worked on all the same.**  A thread
  cannot be stopped, and a request keeps its place until its work is over:
  thirty clients that send a translation and leave hold the three places
  for the seconds three translations take, and a request sent in those
  seconds is told that the server is busy.
* **What the process keeps.**  Freed memory is not all handed back: after
  ten or more rounds of the largest requests an instance that idled at 84
  MB holds 148 to 190 at rest.  The next request uses it again, so the most
  an instance reaches stops rising -- each request of the demo's table was
  sent until it had, or the table says that it had not -- but it stops
  high ("The public demo", below).
* **The size of an answer.**  A job's validation report has a path for
  every membership, so a million memberships translated to a target that
  reports each as unsupported are an answer of 188 MB under `standard`.
  Under `small` the largest answer is 38 MB, for the text that reaches
  every limit at once: its 50,000 memberships are 9.5 MB of that, and the
  static routes that fill its two megabytes are most of the rest.
* **Records that no limit counts**: addresses, users, DHCP pools.  They
  are bounded by the cap on the text and by nothing else.  Static routes
  are counted (`routes`): a RouterOS route with a list of gateways is a
  route a gateway, a few bytes each, where a route of the other
  platforms is a line.  Two megabytes of one-line routes are fewer than
  `small` allows (about 41,000 IOS-XE `ip route` lines); in the
  container they took an instance to 198 MB translated two at once, and
  to 156 MB sanitised.
* **A renderer, a transform or one call into C that runs long**, as above.
* **Linux.**  The megabytes in this section are a Windows process's, except
  where a container is named.

**The public demo** runs `small`, in a container of 256 MiB and half a CPU
for each visitor, started by `netcanon serve`, behind a proxy that takes
a body of two megabytes and waits 30 seconds.  Measured in such a
container, each request sent again and again until the instance's peak
had stopped rising or sixty times
([`docs/demo-plan/07-budget.md`](docs/demo-plan/07-budget.md) has every
row): the text built to reach every limit at once is translated in two
seconds, and the instance reaches 169 MB the first time and 215 MB of
its 268 after 34 times; sanitised as the page does it, 188 MB.  Three such
translations at once take turns, and reach 233 MB; of twenty at once
seventeen are answered 503 unread, and the instance reaches 237; three
sanitise requests at once and then ten translations at once, alternating
28 times, 230.  None ends the instance.  Before requests took turns,
three translations at once ended it the first time; with turns, and
before a request was counted at its arrival and an unread answer let go,
the fourth burst of twenty ended it, and so did the fourth answer nobody
read.  The peaks are high, and they are the size of one request and of
what the process keeps, not of how many requests arrive.  What is left
is in the list above; a visitor can still end their own sandbox, with
connections enough, and cannot reach another's.

A deployment that takes text from people it does not trust should still put
a request timeout and a memory limit in front of the application - one that
stops the WORKER, since a limit that only frees the caller leaves the work
running - and a limit on connections.  Under any set but `small` it should
limit requests in flight too: there nothing turns a burst away unread, and
nothing lets an answer go that nobody reads.  The limits here bound what
one request can ask for, and under `small` how many work at once and for
how long one may be answered; they are not a wall round the process.

The control is three kinds of test (`tests/unit/migration/test_limits.py`,
`tests/integration/test_config_limits_api.py`,
`tests/integration/test_job_answer.py`).  Each limit has a text
under it that is translated as it is with no limit at all, and one over it
that is refused before what it asks for is made.  Completeness is checked
by experiment -- every codec's parse stops at a deadline it has passed,
every line of every committed capture is walked by a loop that looks at the
clock, a tree whose entries nothing counted is still refused -- and by
reading the code: every loop over the lines of a config, every `range(...)`
in a module under `codecs/`, every broad exception handler on the way.
Requests at once are tested with an event the first request holds, and no
sleep: the second is seen in the line, then seen to run; the refusal of a
request whose time passed in the line is read on every surface; the turn
is seen to come back after an exception, a refusal and a client that left.
The place a request is given at its arrival, the body that does not come
and the answer nobody reads are tested against clients that do those
things, over a real socket, and against a server the test plays itself.
`tests/unit/test_limits_docs_truth.py` holds the numbers in this document
to the code's.

---

## Input Validation — Config Text (what reaches the output)

**Files:** `netcanon/migration/_one_line.py`,
`netcanon/migration/_long_numbers.py`,
`netcanon/migration/codecs/base.py` (`parse`, `render`),
`netcanon/services/migration_pipeline.py` (`run_plan`),
`netcanon/tools/sanitize.py`, `netcanon/migration/codecs/_scanner.py`,
`netcanon/migration/codecs/fortigate_cli/parse.py`,
`netcanon/migration/_user_secrets.py` (`holds_no_secret`,
`classify_hash`, `weak_hash_warnings`, `AOSS_ENCRYPTED`),
`netcanon/migration/codecs/aruba_aoss/accounts.py`

A translation writes the source config's text values -- descriptions,
names, comments -- into the target's config, which an operator then
loads onto a device.  Every renderer writes a config a line at a time
and puts a value into its line as it stands, so a value that held a
line break was written as lines of its own, and the text after the
break was a command: a description that held `username <name>
privilege 15 nopassword` after a break was that account on the target.
No target is given a value of more than one line: the pipeline (and
the sanitiser, before it renders) writes each run of line breaks --
any character `str.splitlines` ends a line at -- as a space, after the
transforms, and says where in the job's warnings; `CodecBase.render`
refuses a tree that still holds one, with a sentence that names the
field and nothing of the value.  The rule is the same for every field
of every target, not a list of the fields a target may hold a break
in.  Guarded by `tests/unit/migration/test_a_value_is_one_line.py`,
which puts a break into every place of a tree built from the schema,
and sends the sources that can hold one onto every public codec.

Nor is any target given a control character: every character Unicode
calls one (`Cc`), but a tab and the line breaks, and every
bidirectional control (`Bidi_Control`), which makes an editor or a
terminal show what follows it reordered.  A parser that reads
its config as text keeps one a value holds, and a renderer wrote it as
it stood, so an IOS-XE description holding `ESC [1A ESC [2K` (up a
line, and erase it) reached the output, and an operator reviewing it
on a terminal did not see the line above it.  The same two halves:
the pipeline and the sanitiser write each run as a space and say
where (`text_only_each`), and the render refuses a tree that still
holds one (`first_control_character`).  A secret is mended neither
way -- with a space in its place, or with the character taken out,
it is another secret, and a target that writes a secret with white
space between quotes wrote it -- so a secret that holds a line break
or a control character is left out first, with what it composes
(`secrets_left_out`: a community -- the first with every trap
host that would carry it -- a user whole, a RADIUS key or an FHRP authentication
alone); the job says each place and never the value, and is
`partial`.  The places of a secret are one table (`SECRETS`), which
a test holds to every field of the schema named as a secret.
Guarded by
`tests/unit/migration/test_a_value_holds_no_control_character.py`.
A format character (`Cf`) is a known limitation (below).

The parsers' half: a body of text the device prints inside its config
(a banner, a FortiOS quoted value of several lines -- a certificate, a
replacement message) is read as text, ended where the vendor ends it,
and never as lines of configuration; a body that does not end, or
whose lines end where the device would not end them, is refused, and
so is an AOS-CX banner line that may or may not be the banner's end
where the two readings put different lines in the configuration.  The
same holds for an IOS XR banner that may have been set through
NETCONF with no end of its own (its first character the comment mark,
or a letter or a digit with more of its line): the line that ends it
is refused where text lies before that end, which read as typed is the
banner's and read as a text with no end is configuration.  Such a text
that begins with another character still runs on to that character's
next occurrence, and the lines between are not read, a known
limitation.  A
body whose end cannot be told is refused where it opens: an IOS-XE
Auto Smartports macro with a body (`macro auto execute` with a brace
on its line), a shell function whose braces may hold braces of their
own.  An IOS-XE Easy VPN group's indented `banner` is read as a global
banner is.  A line of an AOS-CX banner's text that is its delimiter
alone is still read as the end, a known limitation.  The vendor pages
say where each platform ends one.

A number is read only where Python reads one
(`netcanon/migration/_long_numbers.py`).  Python converts a string of
digits to a number only up to a limit (`sys.get_int_max_str_digits()`),
which bounds the time a conversion takes, and every parser reads numbers
from the runs of digits its patterns take: a pasted run past the limit
failed the job as a fault, in the interpreter's words, wherever the
first conversion was.  `CodecBase.parse` refuses such a text before any
parser reads it, naming the line and quoting nothing of it (a parse
failure is logged), and `CodecBase.render` a tree whose value holds
one, naming the field -- an operator's port map puts names into the
tree too.  The limit is not raised: it is read when the check is made,
and a server that sets another is held to its own.  Guarded by
`tests/unit/migration/test_a_number_too_long_to_read.py`.

Nor is any target given an account with no password.  A local user
the source gives none -- nothing, or a tag with nothing after it
(`sha1:`) -- was written on every target but AOS-S: as `nopassword`
on IOS-XE and EOS, an account that logs in with no password (on EOS
from the console), and elsewhere as an account with no password
clause, which on RouterOS has an empty one.  Every renderer of local
users asks `holds_no_secret` first and writes a review line in place
of such an account, its source's own platform included, since the
tree does not say whether the source meant an account with no
password or only printed none; the job has a warning for each.
Guarded by `tests/unit/migration/test_an_account_with_no_password.py`,
which reads every target's output for the account with a reader of
the target's grammar of its own as well as with the target's parser.

Nor is a backup password made the everyday one.  A FortiOS
administrator with `set remote-auth enable` is let in by a remote
server, and a password on it is for when that server cannot be
reached.  The parser read the password alone, so from one FortiGate
to another the account was written as a local one with it, in a job
that said `completed`: whoever the server would have refused could log
in with it.  The tree says the login is remote
(`CanonicalLocalUser.remote_login`), every renderer of local users
asks that before it asks for the password, and a review line stands in
the account's place.  Onto a FortiGate its own lines are comments, not
statements: the user group is not translated, and what FortiOS makes
of an account whose group it refuses is not established.  Guarded by
`tests/unit/migration/test_a_remote_login_is_not_a_local_account.py`.

Nor is a limit on where an account may log in from lost in silence.  A
FortiOS administrator's trusted hosts (`trusthost<N>`,
`ip6-trusthost<N>`) and a RouterOS user's `address=` were read by
nothing, so the account was open to any host in a job that said nothing
of it.  The tree holds them (`CanonicalLocalUser.allowed_from`), a
FortiGate is given all of them and RouterOS a list of one (an account
with more is left out there, never given a wider limit), and the job
names each account whose limit is not in the output -- one left out
under a review line too -- and says how many networks the source gives
it, never which.  An entry that is no network is not guessed at: an
account with no other is not translated.  Guarded by
`tests/unit/migration/test_from_where_an_account_may_log_in.py`.

Nor is an account the source locks written as an open one.  RouterOS
(`disabled=yes`), VyOS (`disable`) and OPNsense (`<disabled>`) keep an
account nobody logs in with, password and all.  The tree says that it is
locked (`CanonicalLocalUser.disabled`), and no renderer is handed it
unless its codec says that it writes the account back locked, which the
three do for an account of their own platform
(`netcanon/migration/_disabled_accounts.py`).  The gate stands where the
pipeline has parsed the tree and again at the boundary of every render,
and is closed for a codec that says nothing; an account it leaves out is
a row that names none.  Two accounts merged into one are locked where
one of them is.  Guarded by
`tests/unit/migration/test_a_disabled_account_stays_disabled.py`.

Nor is a secret written as a password unless the policy knows its
form (`classify_hash`).  The Cisco parsers keep a secret's type
number in front of it, and a type the policy did not know fell
through to "a password as typed": an IOS-XE `password 6` -- AES
under the source device's master key, which no config shows -- was
written as the account's password onto VyOS, FortiOS, RouterOS and
AOS-S, in a job that said `completed`.  Cisco types 4 and 6 are
refused on every target, IOS-XE's own included, and any other type
number is refused as unknown, as an unmodelled `$id$` crypt string
is.  Guarded by `tests/unit/migration/test_secret_fail_open.py`,
which reads every target's output for the ciphertext.

A type number is read with the crypt id after it. A type 5 secret that
holds an MD5 crypt (`$1$`) and a type 10 one that holds a SHA-512
crypt (`$6$`) are the crypt the payload names, and are written
wherever the target takes that crypt; up to 0.8.2 each was refused on
a target that takes the crypt and lists no Cisco type (OS10, and for a
type 10 EOS, Junos and OPNsense). Only those two exact forms are newly
recognised, so no secret that was refused falls through to a password
as typed or to another kind. An MD5 crypt is weak: a job whose output
carries one has a warning for each account that holds it, read from
the rendered text so that an account left out is not said to be
carried, naming the account and never the hash. Guarded by
`tests/unit/migration/test_secret_fail_open.py`.

An AOS-S `encrypted-password` line is a password, not a hash.  A
switch prints its accounts in that form once `encrypt-credentials`
is on, encrypted by default under a fixed key that HPE says is
common to all its networking devices: the default-key form can be
reversed by anyone who holds the line, and Netcanon handles it as
it would the password.  The parser keeps it under its own tag
(`aoss_encrypted:`), and the policy lets AOS-S alone take it.  An
AOS-S output writes it back as it was, on the account's own line
and nowhere else, beside a review line that names the key it needs
(the default, or a pre-shared key no config shows); every other
target writes a review line and a job warning in place of the
account, and neither holds the ciphertext.  The sanitiser fakes it
as it fakes any password, keeping the tag.  Guarded by
`tests/unit/migration/codecs/aruba_aoss/test_an_encrypted_account.py`,
which looks for the ciphertext in every part of a job onto every
public codec, and in the log, and is handed a renderer that puts it
into a warning.

---

## Input Validation — Config Text (a value is not script)

**Files:** `netcanon/migration/codecs/mikrotik_routeros/render.py`
(`_quote_if_needed`, `_escape`),
`netcanon/migration/codecs/mikrotik_routeros/parse.py`

A translation writes the source config's text values into the target's
config, and RouterOS reads that output as a script when it is imported:
outside a string white space parts two words, `;` ends a command, and
`$`, `[ ]`, `( )` and `{ }` substitute a variable, run a command,
evaluate an expression or open a scope; inside one, `$name`, `$[...]`
and `$(...)` are substituted.  A value is written as it stands only
when every character of it is one an export leaves bare (letters,
digits and `- . _ / : , %`), and as a string otherwise, with `\`, `"`
and `$` escaped.  The rule is an allow-list over every value the
renderer takes from the tree, not a list of the characters known to be
dangerous.  Guarded by
`tests/unit/migration/codecs/mikrotik_routeros/test_a_value_is_not_code.py`,
which reads the output with a reader typed from MikroTik's "Scripting"
page (<https://help.mikrotik.com/docs/spaces/ROS/pages/47579229/Scripting>)
for a tree built from the schema with such text in every place, and for
every committed input.  The other targets' outputs are read as
configuration, not run; a value with white space in it written bare
into a line a device reads a word at a time is a known limitation
(below).

The parser reads a string by the same page's table of escapes.  A
line break it reads (`\n`, `\r`, `\v`, `\f`, or its byte) is a line
break of the tree, and `\a`, `\b` or a control character's byte
(`\1B`) a control character of it, neither of which any target is
given ("Config Text (what reaches the output)", above); a run of
bytes that is not UTF-8 is kept as the export wrote it, as text.
Guarded by
`tests/unit/migration/codecs/mikrotik_routeros/test_an_escape_is_read.py`.

---

## Input Validation — Config Text (what a row shows)

**Files:** `netcanon/migration/_tier3_detection.py` (`_shown_label`,
`shown_words`)

A job's `dropped_tier3_sections` -- the sections of the source config
that are not translated, and the statements a parser read and left
out -- is painted on the migrate page and returned in the job's
answer.  A row shows a statement's path and never a value.  The row
of a statement left out (a deactivated Junos statement, an IOS XR
`interface preconfigure` stanza) is cut after the first word with a
secret's name in it (`community`, `password`, `secret`, `key`, `psk`,
`authentication`).  The row of a section is the header line a
detector took, and where the detector takes the whole line, it is cut
after the first word one of whose parts (cut at `-` and `_`) is a
secret's name (`key`, `password`, `passwd`, `passphrase`, `secret`,
`psk`, `psksecret`, `pin`); the cut is marked `...`.  Up to 0.7.7 it
was not cut: an IOS `crypto isakmp key <key> address <peer>` line was
its row, the pre-shared key in plain text or type 6, from the IOS-XE
CLI, EOS, AOS-S and NX-OS parsers.  No job is stored and no row is
logged, so the key went to the client that sent the config and
nowhere else; the sanitiser strips every row.  Guarded by
`tests/unit/migration/test_a_row_holds_no_secret.py`, which writes
each grammar's lines that hold a secret into every committed capture
and looks for the secret in every row, a parser's own included, and
in the rows of a job onto every public codec; with the cut taken out
it finds the `crypto` lines.  It does not see a secret in a line of a
grammar it does not write, nor one that a header line holds after a
word that names none.

---

## Data Directory Isolation

Runtime data directories (`devices/`, `schedules/`, `jobs/`, `configs/`)
are listed in `.gitignore` and must not be committed to version control.
These directories are created automatically at runtime.

---

## Localhost-Only Binding (Desktop)

**File:** `netcanon_desktop/settings.py`

The desktop app binds the embedded Uvicorn server to `127.0.0.1` only.
`--host` / `--port` flags for public binding are a web-deployment-only
concern and are never exposed in the desktop shell.

For the web/Docker deployment shape, operators who choose to bind on
a non-loopback address are responsible for fronting the app with a
reverse proxy that adds authentication and TLS — see "Threat Model"
above.

---

## Sanitiser (Bug-Reporting Workflow)

**Module:** `netcanon/tools/sanitize.py`
**CLI:** `netcanon sanitize`
**HTTP:** `POST /api/v1/sanitize`

When operators submit configs for bug reports / fixture submissions,
the sanitiser strips identity-bearing data via field-typed redactions
on the canonical model:

| Category | Replacement |
|---|---|
| Hostname | `device-N` |
| Domain | `example-N.test` |
| Public IPv4 | RFC 5737 docs ranges |
| Public / global IPv6 | RFC 3849 docs range (`2001:db8::`) — ULA / link-local / loopback / multicast / docs preserved |
| Hashed passwords | Format-preserving fakes of the same kind (Junos `$9$`, FortiGate `ENC`, every crypt(3) `$id$`, bcrypt `$2y$`, AOS-CX `AQB` ciphertext, Cisco type-7 hex, Aruba SHA-1).  A parser's tag (`arista:sha512:`, `junos:`, `aoss_encrypted:`, `5 `) is kept and only the payload is faked, so a stored hash is never faked as a password as typed; text before a colon that no parser writes is faked with the rest |
| The user group whose servers check an account's login (a FortiOS `remote-group`) | `usergroupN` |
| A public network an account may log in from (a FortiOS `trusthost<N>`, a RouterOS user's `address=`) | the documentation ranges, its prefix length kept |
| SNMP communities, and the community a trap host is sent (the device's community's placeholder where it is one) | `public_redacted_N` |
| SNMP contact / location (operator PII) | `<contact redacted>` / `<location redacted>` |
| SNMPv3 user names (USM securityName), and the user a trap host is sent SNMPv3 notifications as (that user's placeholder) | `snmpv3userN` |
| SNMPv3 auth/priv passphrases | `REDACTED-AUTH-N` / `REDACTED-PRIV-N` |
| RADIUS shared secrets | `REDACTED-RADIUS-N` |
| RADIUS / SNMP-trap / NTP / syslog / DHCP gateway+range+subnet hosts, and the networks that may query an SNMP community (public IPv4 / IPv6) | RFC 5737 / RFC 3849 docs ranges; an FQDN NTP / syslog / trap / RADIUS target → `host-N.example.test` (bare single label preserved) |
| A tunnel's source address and destination (public IPv4 / IPv6, or a host name) | RFC 5737 / RFC 3849 docs ranges; a host-name destination → `host-N.example.test`; a source interface is a port name and stays |
| A VXLAN VTEP's source address and its flood-list peers (public IPv4 / IPv6) | RFC 5737 / RFC 3849 docs ranges, from the table the interface addresses use, so a VTEP keeps the address of the loopback that holds it; a source interface is a port name and stays.  Up to 0.8.2 an AOS-CX or VyOS source address was kept in the source-interface field and not redacted |
| VLAN-SVI IPv4 addresses (public) | RFC 5737 docs ranges |
| VRRP / CARP / HSRP authentication keys | `<scheme>:REDACTED-VRRP-AUTH-N` (scheme prefix preserved, secret value redacted; a key in the form Junos stores one keeps its type and its `$9$`) |
| VRRP / CARP virtual IPs (public, v4 + v6) | RFC 5737 / RFC 3849 docs ranges |
| Anycast / VARP virtual-gateway addresses (public, v4 + v6) | RFC 5737 / RFC 3849 docs ranges |
| Anycast virtual-gateway MAC + VRRP virtual MAC + system anycast-gateway MAC (burned-in / operator-assigned) | RFC 7042 documentation MAC (`00:00:5e:00:53:NN`), separator style preserved; protocol-standard VRRP / HSRP / GLBP / CARP vMACs + multicast / broadcast preserved (identify nothing) |
| Static-route destination prefix + next-hop (public) | RFC 5737 / RFC 3849 docs ranges (prefix length preserved) |
| Route distinguishers + route-targets (`<asn>:<nn>` / `<ip>:<nn>`) | Stable `64496:N` placeholders on the RFC 5398 documentation ASN, so the correlation structure between a VRF's RD and the RTs that import it survives.  **The `auto` derivation keyword is preserved verbatim** — it is an instruction to the device, not an identity, so redacting it fabricated a value the operator never wrote AND collided (one keyword stands for N different real values, so two tenants' distinct RDs merged onto one placeholder) |
| Interface descriptions | `description redacted` |
| Tier-3 sections (firewall / NAT / VPN), the rows that name them, text kept as written for a section the tree does not model, the names of the roles a config defines, and Junos group bodies with the `apply-groups` that name them | Stripped entirely.  The settings a parser read from a Junos group into the tree (users, communities, addresses) are redacted as the rows above say |

Counter-per-session stable: same input value always maps to the same
redaction (so cross-references survive — a hostname referenced 5 times
gets the same redacted value all 5 times).  `--dry-run` prints the
substitution table for operator review before writing output.

Known limitations are listed in
[`BUG_REPORTING.md`](BUG_REPORTING.md) — IP-typed redaction covers both
IPv4 and IPv6, FQDN-form NTP / syslog / SNMP-trap / RADIUS host targets
and tunnel destinations are redacted to a `host-N.example.test`
placeholder, banner / comment
text is parse-and-ignored rather than redacted, and a time zone the
config states is kept as written (a region, not an address;
`TestTimeZoneKept` in `tests/unit/tools/test_sanitize.py` pins it).

---

## Template Security

All Jinja2 templates use **automatic HTML escaping** (the default for HTML
templates).  No `| safe` filter is applied to any user-controlled value.
XSS via template injection is not possible under the current design.

---

## Content-Security-Policy (SEC-9)

Every response carries a `Content-Security-Policy` header (set in the
middleware in `netcanon/main.py`) as defense-in-depth on top of Jinja2
autoescape.  Two policies are served:

- **Default** (`_CSP_DEFAULT`, every UI page + JSON API route):
  `default-src 'self'` with `img-src` also allowing `data:`, `object-src
  'none'`, and `frame-ancestors 'none'` (the modern companion to the
  `X-Frame-Options: DENY` header set alongside it).  It forbids loading or
  connecting to any off-origin host.
- **`/docs` variant** (`_CSP_DOCS`, the Swagger page only): the same base
  policy widened to permit the `cdn.jsdelivr.net` (and `fastapi.tiangolo.com`
  image) hosts Swagger UI needs, and nothing else.

`script-src` / `style-src` carry `'unsafe-inline'`: the hand-written UI uses
inline `<script>`/`style=` throughout, so a nonce/hash policy would require a
full template refactor.  The origin restriction is the control that adds real,
non-breaking value; the constants in `main.py` are the source of truth for the
exact directive strings.

---

## SSH Session Output Bounds (SEC-5)

The paramiko shell collector's pre-command flush (`_drain` in
`netcanon/collectors/paramiko_collector.py`) carries absolute idle-poll,
wall-clock, and byte caps so a device that streams output without ever pausing
— wedged, or hostile once the connection is already trusted — cannot hang a
worker or exhaust memory: without a hard cap the idle window never expires
against a continuous stream.  `_drain` is a best-effort banner / menu flush,
not the config capture, so on hitting a cap it returns what it has rather than
failing the backup.

---

## Dependency Supply Chain

Key dependencies and their security relevance:

| Package | Role | Notes |
|---------|------|-------|
| `cryptography` | Fernet encryption | Well-maintained; used by Paramiko |
| `keyring` | OS credential store access | Thin wrapper; minimal attack surface |
| `paramiko` | SSH transport | Keep updated; historical key-handling CVEs |
| `netmiko` | SSH device abstraction | Wraps Paramiko |
| `pyyaml` | Definition file parsing | Uses `safe_load()` exclusively |
| `fastapi` | Web framework | Actively maintained.  Recent releases instrument every request with OpenTelemetry (and depend on `opentelemetry-api`); Netcanon configures no OpenTelemetry and turns that instrumentation off when it builds the app (`native_telemetry_off` in `netcanon/main.py`) |
| `pydantic` | Input validation | v2; strict validation model |
| `defusedxml` | Safe XML parsing for operator-uploaded input | Added v0.1.2. Its `XMLParser` reads the text at the OPNsense + Cisco IOS-XE NETCONF parse sites (`codecs/_xml_read.py`), in the place of `xml.etree.ElementTree.fromstring`; rejects entity-bomb / billion-laughs / quadratic-blowup payloads.  Stdlib ET expands internal entities by default on Python 3.x (verified empirically on 3.14.4) — `defusedxml` closes that DoS class without altering legitimate-config behaviour |

Run `pip-audit` or `safety check` regularly to detect known CVEs.
Renovate, which runs on the forge, is configured (`renovate.json`) with a
7-day cooldown across everything it watches (Python dependencies, workflow
actions, the Docker base image) so that upstream yank windows close before a
bump is proposed.  See "Renovate cooldown" under Supply-Chain Integrity.

---

## Supply-Chain Integrity

Phase 6 of the public release plan shipped the following supply-chain
integrity controls.  Operators in environments that require attested
provenance can verify each:

- **Multi-stage Docker builds.**  `Dockerfile` separates a `builder`
  stage (compiles wheels with `build-essential`) from a `runtime`
  stage that installs prebuilt wheels with `pip install --no-index`.
  No compilers in the runtime layer; no network during the runtime
  install.  And no pip: the runtime stage uninstalls it once netcanon
  is installed.  pip carries its own copies of third-party libraries,
  pinned by the base image's pip release rather than by
  `requirements.lock`, and the certifi CA bundle that pip 26.2.1
  vendors is a CRITICAL advisory (GHSA-6q48-6c7w-9gw2) the gating scan
  found in an image whose own dependencies were clean.  Nothing in
  the server uses pip.  Guarded by
  `tests/unit/test_dockerfile_runtime_pip.py`.
- **No build cache on the release path.**  The tag-triggered publish
  builds clean from source with no `cache-from` / `cache-to`.  A
  writable shared cache (e.g. `type=gha`) could otherwise launder a
  poisoned layer into a signed, attested release before the SBOM and
  signature are produced, so the release build deliberately forgoes it.
- **Cosign signatures via Sigstore (GHCR and the GitLab.com leg's
  registry; not the Docker Hub mirror).**  Published GHCR
  images (`ghcr.io/netcanon/netcanon`, releases up to 0.7.7) are signed with keyless cosign
  through GitHub Actions OIDC.  Verify against the **immutable digest**,
  not a mutable tag — a tag can be repointed after you read it, and
  because the build sets `provenance: true` the published reference is a
  multi-arch manifest-list whose digest is what cosign signs.  Resolve
  the digest first (the GHCR package page, `docker buildx imagetools
  inspect ghcr.io/netcanon/netcanon:<tag>`, or `crane digest`), then
  verify the digest:
  ```
  cosign verify ghcr.io/netcanon/netcanon@sha256:<digest> \
      --certificate-identity 'https://github.com/netcanon/netcanon/.github/workflows/docker-publish.yml@refs/tags/vX.Y.Z' \
      --certificate-oidc-issuer https://token.actions.githubusercontent.com
  ```
  Replace `vX.Y.Z` with the exact release tag you are verifying — this is
  the full signer identity (`--certificate-identity`, not a regexp) that
  the publish workflow pins, so the check matches the image byte-for-byte.
  Do **not** substitute a truncated `--certificate-identity-regexp`
  ending in `@refs/tags/v`: without a tail anchor it accepts a signature
  minted by *any* version tag's run of this workflow, so a `vX.Y.Z`-claimed
  digest would pass against `v0.0.1`'s legitimate signature — the
  cross-version substitution hole the release workflow itself closed.
  A release cut by the GitLab.com release leg (`.gitlab-ci.yml`) is
  built, pushed and signed there, under GitLab.com's OIDC identity — the
  pipeline file at the exact tag (the double slash is GitLab's: project
  path, then file):
  ```
  cosign verify registry.gitlab.com/netcanon/netcanon@sha256:<digest> \
      --certificate-identity 'https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/vX.Y.Z' \
      --certificate-oidc-issuer https://gitlab.com
  ```
  The `netcanon` group on GitLab.com is the project's own, so no one
  else can sign under that path.  Releases from 0.8.0 on are cut
  there; an earlier tag has no signature under this identity.
  Each leg builds its own image, so expect the digests to differ: verify
  each registry's digest against its own leg's identity, exactly, never
  with a regexp spanning both.
- **SBOM via syft + cosign attestation (GHCR and the GitLab.com leg's
  registry).**  An SPDX-format SBOM is generated by syft and attached to
  the image as a cosign attestation.  Verifiable with `cosign
  verify-attestation`, with the same identity and issuer as the image's
  signature on each leg.
- **Trusted Publishing for PyPI.**  No long-lived API tokens: the
  release pipeline's `pypi` job, in the `pypi` environment, exchanges
  the job's OIDC token (audience `pypi`) for an upload token that lives
  for minutes, and uploads with twine.  It makes no PEP 740
  attestations.  Releases up to 0.7.7 were uploaded from GitHub, by
  `pypa/gh-action-pypi-publish` under the same kind of token.
- **Non-root container runtime.**  The image runs as `app` (uid=1000);
  bind-mounted volumes are the only writable surface.
- **One release leg, one switch.**  A tag publishes from GitLab.com
  (`.gitlab-ci.yml`), and only while that project's `RELEASE_LEG`
  variable is `on`: the pipeline's `workflow: rules` require it.
  GitHub holds a mirror of the repository and publishes nothing.  The
  workflows the mirror carries are the development forge's CI (the
  tests, the PII guard, the secret scan, zizmor), and none of them may
  grant itself a permission to write contents, packages, pages,
  attestations or an OIDC token, or read a secret beyond the PII
  guard's, so a tag the mirror carries publishes nothing there.  Up to
  0.7.7 releases were made on GitHub, by workflows since removed.
  The GitLab leg builds every artifact it signs from
  the tag, in its own pipeline, and gates itself (lint, the unit tests,
  the PII guard with every layer); it never asks another forge whether a
  commit passed.  Nor does it need GitHub to sign: cosign and syft are
  read from the GitLab project's own package registry, each checked
  against a pinned sha256 before it runs, and the owner seeds them there
  once per version.  Every image the pipeline runs in is pinned by
  digest.  What it still fetches from a GitHub host is listed, with the
  reason, in `KNOWN_GITHUB_FETCHES`.  Every job runs on a dedicated
  project runner (tag `netcanon-release`, registered to that project
  alone, protected refs only), never on a GitLab-hosted one: the
  project's instance runners and group runners are both off (the
  `netcanon` group allows no instance runners in any of its projects),
  so no job, whatever its tags, can be taken by any runner but the
  project's own.  While a
  job runs, that machine holds the PyPI upload token, the signing
  token and the registry logins, so it must be a VM of its own that
  runs no other project's jobs: the signature vouches for the pipeline
  file at the tag, not for the machine.  The MSI is not built on this
  leg until there is a Windows release runner; its job is parked
  (`.build-msi`), its Python still nuget.org's `python` package, pinned
  by version and SHA-512.  Guarded by `tests/unit/test_release_leg.py`.
- **How a release tag reaches GitLab.com.**  From the first release
  after 0.8.0, a release tag is made on the project's own development
  forge, after that forge's release gate has passed the commit, and
  the forge's push mirror carries it to GitLab.com with the mirror's
  deploy key; nobody pushes a release tag to GitLab.com by hand.  To
  keep small what a deploy key can push, every branch on GitLab.com
  but `main` is protected against every push (a catch-all rule `*`).
  A push of a tag alone does not start the mirror's sync, so the
  forge's operator starts it once the tag is made, and GitLab.com
  then checks the push twice.  First, for a deploy key, its push
  check matches the tag's full ref (`refs/tags/v0.8.1`) against the
  protected-BRANCH rules, where the catch-all would refuse it: two
  branch rules, `refs/tags/v*` and `refs/tags/demo-v*`, let the
  mirror's key alone push those refs.  They also match a branch of
  that literal name, which the mirror's key could therefore create;
  no pipeline runs for a branch (`workflow:rules` starts one for a
  release tag only).  Second, every protected-tag rule that matches
  the tag must allow it: `*`, `v*` and `demo-v*` each allow
  Maintainers and the mirror's key.  Those rules hold less than they
  list: on GitLab.com's Free tier a rule that lists one deploy key
  lets every deploy key of the project with write access through it
  (GitLab issue 384371, "Protected Tags Bypass Using Deploy Keys"),
  so they say who may create a release tag only while the mirror's
  key is the project's one deploy key.  What they hold whatever the
  keys are is that a protected tag, once made, is moved or deleted by
  no push.  A release is held to the gate by a check that runs on a
  timer away from GitLab.com: it reads GitLab.com's `main` and its
  release tags, and raises an alarm for any commit or tag the gate
  did not pass.  It detects; it does not prevent -- a tag made some
  other way publishes before the alarm is answered.
- **One approval before a release pipeline runs.**  Every release
  pipeline starts with a manual job, `approve`, that checks nothing
  out and runs nothing from the repository.  The gate waits for it,
  so a tag that reaches GitLab.com starts a pipeline that does
  nothing until someone plays that job.  It holds less than it
  looks: the job is in the pipeline file of the tagged commit, so a
  commit that edits the file can take it out, and the project's
  Owner account, or anything holding a token for it, can play it.

### v0.1.2 supply-chain hardening

The v0.1.2 release added a second layer of supply-chain integrity
controls focused on the CI/workflow surface and the artifact-scan
surface.  Triage scaffolding for handling alerts these controls
surface lives at [`docs/security-triage/`](docs/security-triage/);
the worked example is the 2026-05-21 cycle that produced this
hardening.

- **GitHub Code Scanning enabled.**  CodeQL default setup covers
  Python + JavaScript/TypeScript + GitHub Actions surfaces.  Findings
  surface in the repo's Security → Code scanning view with
  Copilot Autofix suggestions.
- **`zizmor` workflow security scanning.**
  `.github/workflows/zizmor.yml` runs on every workflow-file or
  zizmor-config change + a weekly cron.  SARIF results upload to
  Code scanning under the `zizmor` category.  The action is pinned by
  commit, and it takes the zizmor release of its own list from PyPI as a
  wheel, checked against the hashes it carries.  A forge, which has no
  code scanning and whose job token github.com refuses, sets
  `vars.NETCANON_ZIZMOR_ONLINE` and
  `vars.NETCANON_ZIZMOR_ADVANCED_SECURITY` to `false`, and zizmor runs
  there offline, with no request to github.com, and its findings in the
  job's log; both are unset,
  so `true`, on GitHub.  The job's token is given to zizmor on
  github.com only.  Site config at
  `.github/zizmor.yml` implements the hybrid action-pinning policy
  (tag-pin allowed for `actions/*` + `github/*` first-party
  publishers; SHA-pin required for third-party publishers).
- **Trivy Docker image scanning.**  The release pipeline's
  `scan-image` and `scan-demo-images` jobs run Trivy on the signed
  digest, after the release is made — deliberately AFTER the image is
  signed, SBOM-attested and signature-verified — for OS-package and
  Python-package CVEs at HIGH+CRITICAL severity (`--ignore-unfixed`
  filters noise).  There is no code-scanning view to upload to: the
  findings are in the job's log, and the job is allowed to fail.

  The ordering is a security property, not a preference.  A push makes
  every tag it names live — `:latest` included — the instant it
  completes, and a later step failing aborts the job with the tag still
  moved.  On GitHub, where releases up to 0.7.7 were made, scanning once
  sat between the push and `cosign sign`, so a GitHub Code Scanning
  outage could leave GHCR serving a permanently unsigned `:latest`; the
  demo's workflow there then drifted into the same three violations
  (the cosign install after both image pushes, an upload whose failure
  aborted the job, verification behind the scans) while the guard named
  only the product's workflow.  Enforced by
  `tests/unit/test_docker_publish_signing_window.py`, against the PARSED
  pipeline, for every job that pushes: a job that pushes and is not
  among its cases fails the test.  `demo-images` signs the demo warden
  and authz-shim, which are Trusted Computing Base components.
- **SHA-pinned third-party actions.**  Every third-party action
  reference in the workflow corpus (`aquasecurity/trivy-action`,
  `aquasecurity/setup-trivy`, `zizmorcore/zizmor-action`) is
  pinned to a full commit SHA with a trailing tag comment
  (`@<sha>  # <tag>`) so Renovate can still propose bumps.  GitHub
  first-party actions (`actions/*`, `github/*`) retain tag-pins per
  the hybrid policy — GitHub controls those repos with force-push
  protection.
- **Workflow-level `permissions: contents: read` on `ci.yml`.**
  Default-deny `GITHUB_TOKEN` scope at workflow level; every ci.yml job
  is read-only (none override it).  So are the PII guard and the
  secret scan; zizmor's job alone takes `security-events: write`, to
  upload its SARIF.  No workflow may take a publishing permission
  (`tests/unit/test_release_leg.py`).
- **`persist-credentials: false` on all `actions/checkout` calls.**
  Closes the default behaviour of `actions/checkout` writing
  `GITHUB_TOKEN` into `.git/config` for later steps.  No netcanon
  workflow performs a git push / fetch / tag / config write that
  needs the persisted credential helper; registry logins use
  explicit secrets, OIDC, or action-internal auth.
- **Renovate cooldown.**  Renovate runs on the forge and replaced
  Dependabot, whose policy `renovate.json` carries over.  Every update it
  proposes waits 7 days after the upstream release
  (`minimumReleaseAge`).  A release still inside those days gets no
  branch at all (`internalChecksFilter: strict`).  A release whose
  registry gives no publish time is held, never proposed early
  (`minimumReleaseAgeBehaviour: timestamp-required`).  A Docker digest
  update is timed by when its tag was last pushed to Docker Hub, so it
  can wait longer than 7 days, never less.  A lookup that fails (an
  anonymous Docker Hub request refused for its rate, say) proposes
  nothing.  This closes the
  rare-but-real window where a briefly-hijacked release tag gets picked
  up automatically before the upstream maintainer notices.  Nothing
  merges without review.  Renovate reads what Dependabot read:
  - `pyproject.toml`, weekly on Monday, with minor and patch updates in
    one PR.  A `>=` floor stays a floor, and an exact pin such as ruff's
    moves.
  - What a workflow `uses:`, weekly on Monday, in one PR.  It does not
    touch a runner label or a setup action's `python-version`.  Renovate
    looks action versions up on github.com, which takes a github.com
    token in its host rules: without one it skips every action
    (`github-token-required`) and proposes no action bump.
  - The `FROM` lines of `Dockerfile`, monthly.  It does not touch the
    `# syntax=` line or `demo/`.

  It reads two things Dependabot did not:
  - The `PYTHON_IMAGE` pin in `.gitlab-ci.yml` and the `BASE=` pin in
    `tools/gen_requirements_lock.sh`, each held equal to the
    `Dockerfile`'s base by a test, so the three move in one branch.
  - The demo warden's `demo/warden/requirements.txt`, weekly on
    Monday, in one PR.  Its pins are exact, and a test holds them so.
    No other requirements file is read.

  Every other pin in `.gitlab-ci.yml` (the Docker and release-CLI
  images, cosign, syft, Trivy) is moved by hand, each by version and
  digest or sha256.  So are `requirements.lock`, regenerated with
  `tools/gen_requirements_lock.sh`, and the demo's other pins (the
  warden's base image among them).
  `tests/unit/test_renovate_policy.py` holds the config to this
  paragraph: the cooldown, the managers, what each reads, and that no
  rule sets the cooldown or automerge for itself.
- **Secret scan of every commit not yet released.**  The forge's
  release gate runs trufflehog over the commits it is asked to promote
  to the public repository and refuses the promote over any result,
  verified or not.  `.github/workflows/secret-scan.yml` runs the same
  scan on every pull request and push to main: the same release of
  trufflehog, pinned by digest, with the gate's arguments
  (`--since-commit`, `--branch`, `--json`, `--no-verification`), in a
  container with no network.  Its base is where the commit's history
  meets the dev repository's `release` branch, so it reads every commit
  not yet released, the ones already merged included; with no `release`
  branch to read it fails closed, and it never falls back to the pull
  request's base.  Before the scan, a self-test plants two secrets,
  built at run time, in a throw-away repository and requires the scan
  to find one; trufflehog given a `--since-commit` its clone does not
  hold scans nothing and exits 0, so the scan refuses a base or head
  the clone does not hold, or a base that is not an ancestor of the
  head, and a second self-test requires a scan from a base the
  throw-away repository lacks to fail; a scan whose log does not say
  it finished fails; and a
  finding is printed as commit, file, line and detector, never the
  matched text.  No tracked file may carry an inline marker of
  trufflehog's or gitleaks's: a line that has one is not reported, and
  the release gate refuses the commit.  A line a detector takes for a
  secret is written so that it does not match.
  A URI in a fixture that holds a user and a password is
  a finding even when the password is a placeholder: build such a
  string at run time.  The image moves when the gate's does, not on its
  own (Renovate does not read it).  Guarded by
  `tests/unit/test_secret_scan.py`.
- **Secret scanning + push protection + Dependabot malware alerts
  (GitHub).**  Enabled on the GitHub repository via GitHub's Advanced
  Security settings: secret scanning runs on history + blocks
  credential pushes at commit time.  Researchers disclose privately
  through a confidential issue on GitLab.com ("Reporting a
  Vulnerability", above), not through GitHub's advisory form.

### Release gate — how every published artefact is tied to green tests

The release pipeline gates on tests in **two independent layers**, so a
published artefact (PyPI wheel and sdist, the image in the project's
GitLab.com registry and its Docker Hub copy, the demo bundle) is tied to
passing tests even if one layer is bypassed.

1. **Gate-at-merge.**  A change reaches `main` on the project's own
   development forge through a pull request, merged once its CI run has
   passed: `.github/workflows/ci.yml` (lint, the tests on every supported
   Python, E2E, desktop, the sdist and wheel build, the Docker build smoke
   test), the PII guard and the secret scan.  A release tag is made only
   on a commit that the forge's release gate has passed ("How a release
   tag reaches GitLab.com", above).  So a release tag normally derives
   from a commit that passed the full CI matrix.

2. **Gate-at-publish (in the release pipeline itself).**  A release is
   gated in its own pipeline and by nothing else: its `gate` job checks
   that the tag is a release tag and that its commit is on `main`, runs
   the PII guard with every layer, the linter and the unit tier (and the
   demo tier for a demo tag), and every other job waits for it.  It does
   not run the integration, E2E or desktop tiers, and it does not ask
   anyone whether that commit's CI passed — so layer 1 is what vouches
   for those tiers.

**Residual risks (explicitly accepted).**  Layer 1 lives in the
development forge's settings and in how its maintainers merge, neither of
which is committed to the tree — a single-maintainer reality, not a
defended boundary.  Layer 2 runs the unit tier only (with the demo tier
for a demo tag), so a defect only the integration, E2E or desktop tiers
would catch is stopped by layer 1 alone.  Every release pipeline also
waits for the Owner's approval ("One approval before a release pipeline
runs", above).  Releases up to 0.7.7 were published from GitHub, whose
publish workflows re-ran the unit and integration tiers in the publish
run and refused a commit whose CI run had not concluded `success`; see
blind-audit `3ec11f3` (T0-4).

### Distribution channels and what each provides

| Channel | Image bytes | Cosign signature | SBOM attestation |
|---|---|---|---|
| GHCR — `ghcr.io/netcanon/netcanon` (releases up to 0.7.7) | ✅ built by the GitHub leg (its own digest) | ✅ keyless via Sigstore + GitHub OIDC | ✅ SPDX JSON via syft |
| Docker Hub — `docker.io/netcanon/netcanon` | ✅ same bytes (a copy of the signed registry's digest) | ❌ unsigned | ❌ no attestation |
| PyPI — `pip install netcanon` | n/a | ✅ Trusted Publishing (OIDC) | n/a |
| GitLab.com leg — `registry.gitlab.com/netcanon/netcanon` (from 0.8.0) | ✅ built by that leg (its own digest) | ✅ keyless via Sigstore + GitLab.com OIDC | ✅ SPDX JSON via syft |
| GitLab.com leg — release files in the project's generic package registry (from 0.8.0) | n/a | ❌ unsigned (no MSI is built yet; the MSIs up to 0.7.7, made on GitHub, are not code-signed); the demo bundle's `SHA256SUMS` is signed | n/a |
| GitLab.com leg — `registry.gitlab.com/netcanon/netcanon/third-party/` (the demo stack's socket proxy and Caddy; not ours) | ✅ the upstream linux/amd64 image's digest, copied by the `demo-bundle` job and read back against it | ❌ not signed by this project; the signed demo bundle pins each by digest | n/a |

Docker Hub is a convenience mirror: the same digest as the releasing
leg's registry, with no signature and no attestation there.  Up to
0.7.7 one `docker/build-push-action` step pushed to GHCR and Docker
Hub together.  From the GitLab.com leg the copy is made after the
image is signed: its `image-dockerhub` job copies the digest signed in
that project's registry and nothing else, checks that each Docker Hub
tag has that digest, and runs only when the project holds a Docker
Hub token.  Operators who need the attested provenance chain pull
from the signed registry for their version; operators who just want
the image working can use either.

The floating tags move forward only.  Right before it builds, the
`product-image` job asks the project for its tags as they are then and
compares the `vX.Y.Z` ones as numbers: the release moves `X.Y` if it is
the highest of that line and `latest` if it is the highest of all, so a
fix released on an older line leaves `latest` where it is.  A list that
cannot be read, or that does not hold the tag being built, stops the
job before anything is pushed.  What counts is the tag, not whether it
was published: if the highest tag never was, an older line's fix does
not move `latest`, and the job's log names the tag it stays for.  The
Docker Hub copy takes the tags decided there (and leaves out one that a
newer release has moved in the registry since), and two releases never
run those two jobs at the same time (`resource_group`).

The mirror's page is set from the repository too.  At a stable tag
that moves `latest`, after the copy, the `dockerhub-overview` job runs
`tools/dockerhub_overview.py`, which sets the short description (the
tagline in `pyproject.toml`) and the overview
(`docs/docker-hub-overview.md`) and reads the public record back to
check that it holds them.  The job changes no image and gates nothing
(`allow_failure`).  It holds a standing credential of its own,
`DOCKERHUB_DESCRIPTION_TOKEN` (protected + masked), never the copy's
`DOCKERHUB_TOKEN`, so either can be revoked without the other.  It is
broader than it looks: Docker Hub cannot limit a personal access token
to one repository, and the action that uses the same route documents
the **Repo Read, Write, Delete** permission for a description (Docker's
pages say nothing), so the token could also push or delete any
repository of the account.  What bounds it: as a protected variable
it reaches protected refs only, and the one job that reads it runs only
at a stable release tag; the script sends
it to `hub.docker.com` and nowhere else, refuses a redirect rather than
follow one (urllib would carry the header to the new host), and prints
it in no message; it is given an expiry date when it is made, and
renewed then.  Docker documents the token exchange and the repository
record, not the update route, which is the one the
`peter-evans/dockerhub-description` action uses; the read-back is what
says it still works.  Without the token the descriptions are left as
they are.

**Shipped (v0.4.8):** a hash-pinned dependency manifest
(`requirements.lock`).  The Docker image installs its dependencies with
`pip --require-hashes -r requirements.lock` (see the `Dockerfile` builder
stage), so the shipped container's dependency input set is constrained
and integrity-verified rather than re-resolved from `pyproject.toml`
ranges at build time.  The lock is resolved *for* the digest-pinned
base image: `tools/gen_requirements_lock.sh` reads its CPython version
and Debian release from the image tag and runs `uv pip compile` for
that Python on x86_64 with that release's glibc, so its pins + hashes
match the deploy platform.  It runs no package's code (`--no-build`: a
dependency with no wheel stops the script) and installs nothing.  It
used to run pip-tools inside the image; resolved at the same date, uv
gave the same pins with the same hashes.  The source is
`requirements.in`, pyproject's `[project.dependencies]` verbatim, and
`tests/unit/test_requirements_lock.py` fails CI if it, or the lock,
drifts out of sync with `pyproject.toml`, or if the lock's header names
another Python or glibc than the base image's.  The PyPI sdist/wheel
deliberately keeps `pyproject`'s version *ranges* — that artifact is a
library and must let downstream resolvers co-install it; the lock
constrains the *application* (the container).

---

## Known Limitations / Accepted Risks

| Item | Risk | Accepted? | Rationale |
|------|------|-----------|-----------|
| No API authentication by default | Any reachable peer can call the API when exposed | Opt-in: set `NETCANON_API_KEY` to gate `/api/v1`; `netcanon serve` refuses a non-loopback bind without a key or `NETCANON_ALLOW_INSECURE_BIND=1` | Desktop binds loopback; the key gates `/api/v1` only (NOT the UI — see next row), so web operators must front the app with a reverse proxy |
| HTML UI not covered by the API key | The server-rendered UI pages read data server-side, *not* through the key-gated `/api/v1`: the diff view (`/configs/{a}/vs/{b}`) emits full config text (secrets included) and `/configs` / `/devices` list the config + device inventory.  `NETCANON_API_KEY` does **not** protect them | Documented | The key is an `/api/v1`-only control; the UI targets the loopback / reverse-proxy-fronted posture.  For any non-loopback exposure a reverse proxy authenticating the whole surface is **required** — the key alone does not secure the UI.  A native in-app UI session/login is intentionally not implemented (would duplicate what the reverse proxy provides). |
| Credentials over localhost HTTP | Plaintext in transit on loopback | Yes | Loopback is not a network interface; TLS on localhost adds no practical security |
| OS keyring unavailable (container / headless Linux) | Resolved via env-var tier (recommended) or file-fallback tier (auto-bootstrap) | No (resolved) | Three-tier key resolution — `NETCANON_FERNET_KEY` for production; `$NETCANON_DATA_DIR/.fernet_key` auto-bootstrap for zero-config containers.  See "Credential Storage" above |
| Key loss (keyring entry deleted / env var unset on restart / `.fernet_key` deleted) | Encrypted profiles become unreadable | Accepted | User must re-enter credentials; profiles are low-volume.  Operators using tier 1 / tier 3 should back the key up alongside their other infrastructure secrets |
| SSH host-key trust-on-first-use | A MITM present on the **first** connect to a given device is trusted + pinned (the classic TOFU window) | Yes (TOFU is the default, v0.4.5+) | Default `ssh_host_key_checking=tofu`: the first key seen per device is pinned under `{data_dir}/known_hosts` and a later **changed** key is rejected (`BadHostKeyException`) — on both collectors (Paramiko inline; Netmiko via an auth-less `verify_host_key` pre-flight that reads + pins/rejects before Netmiko connects `ssh_strict`).  Eliminate the first-connect window with `reject` + a pre-seeded store.  `auto_add` (legacy trust-anything, no pinning) remains an opt-out and warns at startup.  A legitimately re-keyed device needs its line cleared from the store before the next backup. |
| Banner / comment text not sanitised | Operator-submitted bug reports may leak banner content | Documented | Sanitiser is canonical-model-driven; banner text is parse-and-ignored.  See `BUG_REPORTING.md`; hand-redact banners before submission. |
| DNS-name in an UNMODELLED host region | An FQDN inside a Tier-3 / banner / comment region the canonical model doesn't type as a host passes through verbatim | Documented (narrowed) | The modelled host fields (NTP / syslog / SNMP-trap / RADIUS) now redact an FQDN target to `host-N.example.test`; only hosts the model can't see (Tier-3 / banner text, itself parse-and-ignored) remain.  Hand-redact those before submission. |
| Backup artifacts (`configs/`) stored plaintext | Fetched device configs contain device secrets (`$9$`/type-7/`$6$`, SNMP/RADIUS/IKE) written verbatim | Yes (deliberate) | A backup must be the real, complete, diffable config; recommended at-rest control is an OS-encrypted volume (covers `configs/` + the key in one layer; offline-threat only).  See "Credential Storage → Backup artifacts" |
| A RADIUS key stored in a platform's own form | An IOS-XE `key 7` / `key 6`, an EOS `key 7`, an AOS-S `encrypted-key` or a FortiOS `ENC` secret is not decoded: onto another platform the server is written with no key and a review line, and the job is `partial`.  A plaintext secret that begins with one of the envelopes the parsers put on such a form (`iosxe:`, `eos:`, `aoss:`, `fortios:`) is read as that form | Documented | Refusing keeps the server where the operator can see and finish it, and writes no secret that authenticates nobody.  Cisco type 7 could be decoded and is not; whether EOS type 7 is Cisco's is not established (`netcanon/migration/_radius_secrets.py`) |
| Translation requests in flight are limited only under `small` | Every config limit is for one request.  Under `small` (the public demo) one request that reads config text works at a time and 2 may wait; under `standard`, `large` and `unlimited` several large ones at once multiply the memory, and nothing counts them.  Under `small` a request is also counted before its body is read and an answer nobody reads is let go at the request's deadline; under the other sets every body is read and every answer kept.  Under every set nothing limits how many connections are opened and kept | Accepted | A deployment that takes text from people it does not trust puts a limit on connections, a memory limit that stops the worker and -- unless it runs `small` -- a limit on requests in flight, in front of the application.  See "Input Validation — Config Text" |
| Most renderers are not stopped by the request's deadline | The deadline is looked at by parsers, and by the renderers that write XML while they build it.  A request whose time runs out in another renderer, a transform or one call into C runs to its end, and its job reads as any other | Accepted | A thread cannot be stopped from outside.  What bounds such a renderer is the counts on the tree it is handed.  `tools/stanza_cost_search.py --stage render` looks for a renderer whose work grows faster than the records of a tree its parser made, or that needs more memory than its process is held to, which is a search, not a bound.  See "Input Validation — Config Text" |
| The size of an answer, and records no limit counts | A job's validation report grows with the memberships it reports (188 MB at the `standard` limit, to a target that reports each as unsupported); addresses are bounded only by the cap on the text, and static routes by `routes` as well | Documented | See "Input Validation — Config Text" |
| A format character in a value reaches the output | A zero-width space or a joiner (Unicode's `Cf`, but the bidirectional controls, which are mended as control characters) a value holds is written as it stands, and can make a line on a terminal or in an editor read otherwise than it is | Documented (not mended) | A control character and a line break are mended on the way ("Config Text (what reaches the output)"); a format character is also part of text in several scripts, and is not taken out.  Read an output with an editor that shows such characters |
| A trap host's own SNMP community | A trap host holds the community its source sends it (named on its host line, a Junos trap group's name, the `community` of a VyOS `trap-target`, the FortiOS community record that lists it, RouterOS's `trap-community`), and a target that cannot send it that community -- one community for every trap host (RouterOS, OPNsense), one for an address (VyOS; IOS-XE CLI, whose later host line for an address overwrites the earlier), or a form for the host that makes a community the source only sent one the device answers queries with (IOS-XE CLI, FortiOS, RouterOS) -- writes the host as a `review:` line, and the job is `partial`.  Where no vendor page found says whether a second host line for one address adds a receiver or replaces the first (EOS, NX-OS, OS10), both lines are written, the second under a `review:` line that asks for a check on the device.  Up to 0.8.2 every host was sent the tree's first community, one the source did not send it | Documented | A host's own community is a secret: the sanitiser redacts it as the community it is (the placeholder of the device's community where it is one), and one that holds a line break or a control character is left out with its host.  No community is invented: a trap host with none is a `review:` line on every target whose host line takes one (`no_trap_community` in `netcanon/migration/codecs/_helpers.py`), where up to 0.7.7 it was `public`, and on FortiOS a `public` community record its hosts could query the device with.  A host sent SNMPv3 notifications holds the user it is sent as and is sent no community (`CanonicalSNMP.community_of`), and is written only beside that user in the output (`test_a_v3_trap_host_names_its_user.py`).  Guarded by `tests/unit/migration/test_a_trap_host_keeps_its_community.py`, `test_a_trap_host_has_no_invented_community.py` and `test_one_address_two_communities.py` |
| What restricts an SNMP community | A community restricted to an ACL, a MIB view, a list of clients or addresses or a custom group would, written without the restriction, answer more hosts or more objects than on the source | Yes (fails closed) | The canonical tree has no form for a restriction, so every parser leaves such a community out and a row counts it (never quoting it); so is a community the source holds disabled.  The one restriction the tree holds is a list of networks a community is answered from (`CanonicalSNMPCommunity.clients`): a FortiOS record's hosts, which FortiOS writes back, a RouterOS community's one network (`addresses`), which RouterOS writes back, a VyOS community's networks and hosts (`network`, `client`), which VyOS writes back, each as a `network` -- a VyOS `client` with no `network` answers every host from VyOS 1.4, and is left out at the parse -- and the `clients` entries a Junos community grants where an entry restricts every other host, which Junos writes back closed by `default restrict` (a list with no such entry, or one that restricts a narrower network, is left out at the parse).  Every render path of a target that does not write a community's list (each codec says which lists it writes, `writes_snmp_clients_of`) is handed the tree without that community, at the boundary every `render` crosses (`netcanon/migration/_snmp_clients.py`); the job says each one by its number, never its string.  Up to 0.8.2 a FortiOS community was written open to every host on every other target.  Guarded by `tests/unit/migration/test_snmp_communities.py`, which renders each onto every public codec and searches the output for the string, and `test_a_community_only_its_hosts_query.py` |
| What restricts an SNMPv3 user | A v3 user whose group reads, writes or is sent a MIB view that is not every object, or is bound to an ACL or a context, or whose own line names an ACL, would, written without it, read more objects than on the source, or be in a group the target does not declare | Partly (fails closed on IOS-XE CLI, EOS, OS10, Junos and VyOS) | The tree holds a user's group by its name only, so those five parsers leave such a user out, with every trap host sent notifications as it, and a row counts them (never naming them).  A user whose group names no view reads its platform's default view, which the tree cannot say either; it is kept, as is one whose group the config does not state.  Junos (`vacm access`, `snmp view`) and VyOS (`service snmp v3 group`, `service snmp v3 view`) state a group's views in grammars of their own, which their parsers read into the same rule.  A user that is kept has what its group grants it held (read access to every object, or read and write access to it), and IOS-XE, EOS, OS10, NX-OS, Junos and VyOS declare the group with it; where the tree holds no grant, the user is written into its group under a line that asks for a check and the job is `partial`, and no entry is declared that such a user of a shared group would meet.  AOS-CX, AOS-S, FortiOS and RouterOS write a user with no group of the source's: the grant is not written there.  Up to 0.8.2 every parser kept such a user, and every kept user was written into a group the output did not declare.  Guarded by `tests/unit/migration/test_a_v3_user_in_a_restricted_group.py`, which reads every public codec's output for the user's name, and `tests/unit/migration/test_a_v3_users_group_is_declared.py`, which reads each target's declaration as text |
| An SNMPv3 user where one record is a user or a community | RouterOS keeps v1/v2c communities and SNMPv3 users in one menu, and a record whose `security` is `none` (the default) is a community whose name alone grants access: a v3 user written with no level answers v1 and v2c requests, with no authentication, by its name | Yes (mended) | The RouterOS renderer writes `security=authorized` or `security=private` for a user with authentication, and the parser reads a record by its level, not by whether it prints a protocol.  A user with no authentication has no v3-only record on RouterOS: it is written with no level (so `security=none`, the default) under a `review:` line that says v1 and v2c requests are answered by its name too.  Up to 0.8.2 every v3 user written onto RouterOS was such a community.  Guarded by `tests/unit/migration/test_snmpv3_wire_through.py` (`TestMikroTikRouterOSSNMPv3`) |
| A value with white space written bare into a line read a word at a time | A target whose line a device reads a word at a time (IOS-XE CLI, NX-OS, EOS, AOS-CX, AOS-S, OS10, IOS XR) would read a value from another vendor with white space or a quote in it as more words on its line | Documented | Every line renderer writes a name, an address, a text and a secret -- a RADIUS key included -- as one value of its place, or leaves it out and says so (`netcanon/migration/_one_value.py`).  The rule names its fields by kind: a field it does not name would be written as it stands.  See "Input Validation — Config Text (a value is not script)" |
| Backup-engine resource exhaustion (many concurrent jobs) | The per-job worker pool caps a *single* job at `MAX_BACKUP_CONCURRENCY` (10), but several schedules firing together — or a schedule firing during a manual run — each spin up their own pool, so the total SSH/NETCONF session count was unbounded (N jobs x per-job cap), able to exhaust threads / file descriptors on the backup host | No (mitigated) | A process-wide `BoundedSemaphore` (`netcanon/services/backup_runner.py`) caps the *sum* of in-flight device collections across all concurrent jobs at `MAX_GLOBAL_BACKUP_CONCURRENCY` (defaults to the per-job cap, so single-job behaviour is unchanged); an over-limit worker blocks (back-pressure) until a slot frees, never failing.  Raise via `NETCANON_MAX_GLOBAL_BACKUP_CONCURRENCY`.  The 500-device per-request cap + opt-in egress allow-list bound the surface further.  (blind audit `3ec11f3`, r7) |
| A set-form Junos or VyOS text is read a line at a time | A line after a quote that no later quote on its line ends is read as a statement of its own, so a quoted value of several lines -- if either device prints one so, which is not established -- would be read as configuration of the source | Documented | No value of the tree is written on more than one line, so such a value cannot add a line to the output; what it can do is make the source's tree hold a statement the source does not.  FortiOS reads a quoted value of several lines whole.  See "Input Validation — Config Text (what reaches the output)" |
| An OPNsense account that expires is carried with no expiry | An account whose `<expires>` holds a date, which OPNsense locks a day after that date, is written onto the target as an account that does not expire -- one that may already be past its date, and one anybody with its password can then log in with | Documented | The canonical tree has no expiry, and no target is given the date.  A row of the job says so, naming neither the account nor the date; lock or remove the account on the target if its date has passed.  An account whose `<disabled>` is set is left out, and said; onto OPNsense it is written with its `<disabled>`.  See `docs/vendors/opnsense.md` |

---

## Updating This Document

This file must be updated when any of the following change:

- A new credential field is added to any persisted model
- A new file-access endpoint is added
- A new input field is accepted from untrusted sources
- A dependency with security relevance is added or removed
- The threat model assumption (localhost-only desktop / operator-
  responsibility web) changes
- A new redaction category lands in `netcanon/tools/sanitize.py`
- A new supply-chain integrity control ships (signature, attestation,
  lock manifest, etc.)
- A config limit changes, a new kind is counted, or something the limits
  do not bound is closed (`netcanon/migration/limits.py`; "Input
  Validation — Config Text")

---

## See also

- [`README.md`](README.md) — project orientation and quickstart
- [`BUG_REPORTING.md`](BUG_REPORTING.md) — sanitiser workflow for
  submitting configs in public issues
- [`docs/CAPABILITIES.md`](docs/CAPABILITIES.md) — per-codec capability
  matrix and Tier-3 boundary
- [`AGENTS.md`](AGENTS.md) — contributor directives, including the
  "never commit real credentials" hard rule and the
  "PII review before any push to an online repo" hard rule
- [`docs/security-triage/`](docs/security-triage/) — process + per-run
  evidence trail for triaging Code Scanning / Dependabot / secret-
  scanning alert waves; the operational complement to the controls
  documented above
- [`docs/docs-audit/`](docs/docs-audit/) — sister process applying the
  same cluster-scaffolded read-only-agents-then-orchestrator-fixes
  pattern to documentation hygiene; recurring cycle that catches
  drift between docs and code (the v0.1.2 SECURITY.md update wave
  documented above was produced by the 2026-05-21 audit cycle)
