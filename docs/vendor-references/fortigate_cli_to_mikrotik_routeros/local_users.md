# Local users and admin profiles: FortiGate FortiOS versus MikroTik RouterOS

<!-- an-account-with-no-password -->
> **Update 2026-11-04 — no account from this source is written for RouterOS.**  A FortiOS `ENC` secret (tagged `fortios:`) is one RouterOS cannot take, and since 2026-10-20 a refused secret drops the whole account: the render writes `# user "<name>" -- review: fortios hash from source vendor cannot be re-used on RouterOS; the account is left out: add it on the device and set its password there` under `/user` IN PLACE of it, not a `/user add` line without a password attribute.  An account the source holds no password for (on this source, admins for remote (RADIUS) login that hold no local secret) was written as `/user add group=<group> name=<name>` with no `password=` up to this change, and is now `# user "<name>" -- review: no password for this account was read from the source, and an account written for RouterOS without one could log in with none; it is left out: add it on the device with a password, or as an account for remote (RADIUS or TACACS+) login`, with one job warning naming each.  Measured on this pair: `local_users` in/out over the 4 cells that populate users is **8 / 0** (6 refused `fortios` secrets, and 2 accounts with no password, on 1 cell); before this change it was **8 / 2**, the 2 being the accounts with no password.  Any statement below that the rendered `/user add` line carries no password attribute describes an earlier render.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/fortigate_cli__mikrotik_routeros.yaml`.

> **Update 2026-12-21 — an account whose login a remote server checks.**  A FortiOS admin with `set remote-auth enable` is one its `remote-group`'s servers let in, and a password on it is a backup.  It is a review line on this target whatever its password: `user "<name>" -- review: a remote server (RADIUS) checks its login, through the user group "<group>"; ...; the account is left out, since RouterOS would be given a local one: set up remote login for it on the device`, with one job warning naming it.  Up to this change the line gave its password as the reason: a form RouterOS cannot take, or none.  `/local-users/user/remote-login` is `unsupported`.

## FortiGate FortiOS CLI

Sources:
- [FortiGate / FortiOS 7.4 Administration Guide — Administrator accounts](https://docs.fortinet.com/document/fortigate/7.4.0/administration-guide/) — `config system admin`.

Retrieved: 2026-04-30

```
config system admin
    edit "admin"
        set accprofile "super_admin"
        set password ENC fakeAdminHashEEEE==
        set trusthost1 10.0.0.0 255.255.0.0
    next
    edit "netops"
        set accprofile "prof_admin"
        set password ENC fakeNetopsHashFFFF==
        set trusthost1 10.50.0.0 255.255.255.0
    next
    edit "auditor"
        set accprofile "super_admin_readonly"
        set password ENC fakeAuditorHashGGGG==
    next
end
```

Notable FortiOS specifics:

- Admin accounts live on `config system admin / edit "<username>"`.
- `set accprofile "<name>"` references a named profile from `config system accprofile` — the canonical built-in profiles include `super_admin` (root-level), `prof_admin` (administrator with default scope), `super_admin_readonly` (read-only root), and `no_access` (lockout).  Custom profiles can be defined.
- `set password ENC <opaque-base64>` is the FortiOS internal-key-encrypted password format.  Plaintext `set password "<text>"` is also accepted on input but the box re-encrypts on storage.
- `set trusthost1 NETWORK MASK` (and `trusthost2`, ..., `trusthost10`) restricts admin login by source-IP subnet (`CanonicalLocalUser.allowed_from`).
- 2FA, RADIUS-bound admin auth, and PKI client-cert auth are FortiOS-specific extensions outside canonical scope.

## MikroTik RouterOS

Sources:
- [User — RouterOS](https://help.mikrotik.com/docs/spaces/ROS/pages/8978504/User) — `/user`, `/user group`, `/user aaa`.

Retrieved: 2026-04-30

```
/user
add group=full name=admin
add group=write name=operator
add group=read name=auditor
```

Notable RouterOS specifics:

- Local users live on `/user` records.  `name=` is the username; `group=` references a built-in or custom user-group.
- Built-in groups: `full` (all permissions), `write` (most read+write but not user-management), `read` (read-only).  Custom groups can be defined on `/user group / add name=... policy=read,write,reboot,...`.
- **RouterOS does not surface its hashed password material in `/export`** — passwords are stored on the box but the `/export` output never includes them.  Operators must `/user set <name> password=<plaintext>` interactively after migration.  This is a deliberate RouterOS design choice and applies in either direction.
- Per-user IP-restriction is `address=<CIDR>` on the `/user` record — analogous to FortiOS `trusthost1` but with a single CIDR, not a netmask form.

## Cross-vendor mapping (FortiGate → RouterOS)

Canonical surface (per-user):

```
CanonicalLocalUser.name: str
CanonicalLocalUser.privilege_level: int    # vendor-specific; 15 = admin on Cisco
CanonicalLocalUser.hashed_password: str    # opaque hash, never plaintext
CanonicalLocalUser.role: str               # "manager"/"operator"/"admin"/...
```

- **name** — `good`.  FortiOS `edit "netops"` parses to canonical `name="netops"`; RouterOS render emits `add name=netops`.
- **privilege_level** — `lossy`.  FortiOS does not use numeric privilege levels; the FortiGate codec normalises `super_admin` accprofile to canonical privilege 15 and other profiles to privilege 1, with the profile name preserved in `role`.  RouterOS render then maps privilege >= 15 to `group=full` and lower to `group=read`, which loses the `prof_admin` / `super_admin_readonly` distinction in the middle.
- **hashed_password** — `lossy`.  Triple loss:
  - FortiOS `ENC <opaque-base64>` is FortiOS-internal-key encrypted; not portable.
  - RouterOS `/export` does not surface password material at all, so the rendered `/user add` line carries no password attribute.  Operators MUST set passwords interactively on the target.
  - Both codecs preserve the source hash verbatim with vendor tags so the loss surfaces in the validation report, but the rendered RouterOS config will not include the FortiOS hash.
- **role** — `lossy`.  FortiOS `set accprofile "<profile>"` populates canonical `role` (e.g. `super_admin`, `prof_admin`, `super_admin_readonly`, custom).  RouterOS has no first-class profile concept — the closest analogue is `/user group` with custom policy bits.  Default mapping collapses to one of the three built-in groups (`full` / `write` / `read`).  Custom FortiOS accprofile names lose their permission semantics on RouterOS without operator-curated `/user group` re-creation.
- **trusthost** — FortiOS-specific source-IP restriction; RouterOS has room for one network on a user (`address=<CIDR>`).  The FortiGate's `trusthost<N> NETWORK MASK` lines are read into `CanonicalLocalUser.allowed_from`; a list of one is written, on an account that is written, and an account with more is a review comment.  A FortiGate's password blob is not one RouterOS takes, so an admin of a FortiGate config is a review comment here, and the job has a warning for each one with a limit, which has to be set when the account is added.
