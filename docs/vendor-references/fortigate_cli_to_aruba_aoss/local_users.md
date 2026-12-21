# Local users + admin profiles: FortiGate FortiOS versus Aruba AOS-S

This is the reverse-direction sibling of
[`../aruba_aoss_to_fortigate_cli/local_users.md`](../aruba_aoss_to_fortigate_cli/local_users.md).

> **Update 2026-12-21 — an account whose login a remote server checks.**  A FortiOS admin with `set remote-auth enable` is one its `remote-group`'s servers let in, and a password on it is a backup.  It is a review line on this target whatever its password: `user "<name>" -- review: a remote server (RADIUS) checks its login, through the user group "<group>"; ...; the account is left out, since AOS-S would be given a local one: set up remote login for it on the device`, with one job warning naming it.  Up to this change the line gave its password as the reason: a form AOS-S cannot take, or none.  `/local-users/user/remote-login` is `unsupported`.

## FortiGate FortiOS CLI

Source: [Fortinet FortiGate / FortiOS Administration Guide — Administrators](https://docs.fortinet.com/document/fortigate/7.4.0/administration-guide/).
Retrieved: 2026-04-30

```
config system admin
    edit "admin"
        set accprofile "super_admin"
        set password ENC fakeAdminHashEEEEEEEEEEEEEE==
        set trusthost1 10.0.0.0 255.255.0.0
    next
    edit "netops"
        set accprofile "prof_admin"
        set password ENC fakeNetopsHashFFFFFFFFFFFFFF==
        set trusthost1 10.50.0.0 255.255.255.0
    next
    edit "auditor"
        set accprofile "super_admin_readonly"
        set password ENC fakeAuditorHashGGGGGGGGGGGGGG==
    next
end
```

Built-in accprofiles: `super_admin` (full read/write),
`super_admin_readonly` (full read-only), `prof_admin` (operator-
class).  Custom profiles via `config system accprofile`.

- **`set password ENC <opaque-base64>`** — internal-key encryption.
- **`set trusthost1` ... `set trusthost10`** — IP-based access
  controls, read into `CanonicalLocalUser.allowed_from`.

## Aruba AOS-S

Source: [Aruba ArubaOS-Switch 16.10 Access Security Guide for 2930F/2930M/3810/5400R](https://www.arubanetworks.com/techdocs/AOS-S/16.10/ASG/2930F-3810-5400/index.htm)
Retrieved: 2026-04-30

Two-role model (`manager` / `operator`):

```
password manager user-name "admin" sha1 "fa1cefa1cefa1cefa1cefa1cefa1cefa1cefa1ce"
password operator user-name "netops" sha1 "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
```

AOS-S holds **one** manager and **one** operator account: the
user-name names the account, and a second `password manager` line
re-points the same one (HPE Access Security Guide, AOS-S 16.x).  An
operator password with no manager password gives manager access.
Netcanon writes the first user of each role that AOS-S can take, an
operator only beside a manager, and every other user as a `; ...
-- review:` comment, with a job warning where the reason is AOS-S's
own; further named accounts on a switch are `aaa authentication
local-user` (CLI only; not written).
See [`../../vendors/aruba_aoss.md`](../../vendors/aruba_aoss.md#local-users-one-manager-and-one-operator).

See [`../aruba_aoss_to_fortigate_cli/local_users.md`](../aruba_aoss_to_fortigate_cli/local_users.md)
for full Aruba specifics.

## Cross-vendor mapping (FortiGate -> Aruba)

Canonical surface:

```
class CanonicalLocalUser(BaseModel):
    name: str
    privilege_level: int = 1
    hashed_password: str = ""
    role: str = ""
```

- **name** — `good`.  Direct preservation.
- **role / privilege_level** — `lossy`.  FortiGate accprofile
  strings collapse to Aruba's two-role model:
    - `super_admin` -> `manager` (all-access).
    - `super_admin_readonly` -> `operator` (read-only collapses
      to read-mostly; semantic shift).
    - `prof_admin` -> `operator`.
    - Custom accprofiles -> `operator` (granularity lost).
- **hashed_password** — `lossy`.  FortiOS `ENC <opaque-base64>`
  is FortiGate-only; AOS-S takes plaintext / sha1 / sha256 but not
  the FortiOS form, so such an account is a review comment in place
  of the account.  Cross-vendor migration of admin accounts
  requires re-setting passwords on the target device.
- **trusthost rules (`set trusthost1` ...)** — `unsupported`.
  Read, and not written: the job has a warning for each account that
  has them, with how many networks they name.  Aruba target
  has no equivalent IP-based access-restriction primitive in the
  user record (operators may emulate via management-VLAN ACLs).

Disposition: **lossy**.  Reason: hash-format incompatibility (re-
keying required) + RBAC collapse from named-accprofile-string to
two-role model.
