# Local users: MikroTik RouterOS versus OPNsense

<!-- a-command-with-its-menus-path -->
> **Update 2026-12-03 — a command written with its menu's path is read.**  RouterOS runs a line that begins with a menu's path and goes on with a command (`/system identity set name=…`, `/user add …`) as that command in that menu, and `export terse` prints every line that way; the parser read such a line as a line of the menu above it, or not at all.  It reads it now, and one committed cell, a provisioning script written in that form, gains its hostname and its one local account, whose `add` line carries its password as typed.  Measured on this pair after the change: that account does not arrive either: OPNsense takes a password into its config only as a hash, so it is a review comment in its place that says so.  No account arrives from this source: 0 of 4 on 2 cells.  Any statement below that every source record's password is empty, that this cell's hostname is empty, or that no account arrives from this source describes the parser before this change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/mikrotik_routeros__opnsense.yaml`.

<!-- an-account-with-no-password -->
> **Update 2026-11-04 — an account with no password is no longer written.**  Up to this change the OPNsense render wrote an account whose source holds no password (an empty secret, or a tag with nothing after it) as a `<user>` element with no `<password>`.  It now writes one review comment IN PLACE of the account, inside `<system>`, `<!--user "<name>" - review: no password for this account was read from the source, and an account written for OPNsense without one could log in with none; it is left out: add it on the device with a password, or as an account for remote (RADIUS or TACACS+) login-->`, and the job carries one warning naming each such account.  A RouterOS `/user` export holds no passwords, so every account from this source is such a line.  Measured on this pair: **3** such accounts across 1 cell (the synthetic kitchen sink).  All 3 used to arrive, and none does now: `local_users` in/out over the 1 cell that populates users goes from **3 / 3** to **3 / 0**.  Any statement below that such an account is written, arrives without a password, or renders `nopassword` describes the render before this change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/mikrotik_routeros__opnsense.yaml`.

## MikroTik RouterOS

Source: [User — RouterOS](https://help.mikrotik.com/docs/spaces/ROS/pages/8978504/User)

Retrieved: 2026-04-30

```
/user
add group=full name=admin
add group=write name=operator
add group=read name=auditor

/user group
add name=custom-noc policy=read,write,sniff,test,!sensitive
```

RouterOS models local users with named groups.  Built-in groups are
``full`` (admin), ``write`` (limited admin), and ``read`` (read-only);
operators can add custom groups under ``/user group`` with explicit
policy lists.

**Critical gap**: RouterOS ``/export`` does NOT include hashed
passwords.  ``/user export`` emits the ``add group=full name=admin``
line WITHOUT a password attribute.  Passwords are stored encrypted
inside ``user.dat`` (a vendor-private binary file under ``/rw/disk/
nova/store/`` or RAM-only on devices without flash) which is not
serialised to text.  Cross-vendor migration of user accounts cannot
preserve password material — operators MUST re-set passwords on the
target post-migration.

## OPNsense

Source: [OPNsense Users manual](https://docs.opnsense.org/manual/users.html)

Retrieved: 2026-04-30

```xml
<system>
  <group>
    <name>admins</name>
    <description>System Administrators</description>
    <scope>system</scope>
    <gid>1999</gid>
    <member>0</member>
    <member>2000</member>
    <priv>page-all</priv>
  </group>
  <user>
    <name>netops</name>
    <descr>Network Operations</descr>
    <scope>user</scope>
    <groupname>admins</groupname>
    <password>$2b$10$fakeAJhashNetopsAccountPlaceholderObviouslySynthetic000</password>
    <uid>2000</uid>
  </user>
</system>
```

OPNsense stores user accounts inside ``<system>/<user>`` blocks.
Each user has a ``<groupname>`` reference into a ``<system>/<group>``
block (groups carry GID + member UID list + privilege strings).

Password material is normally **bcrypt** (``$2a$`` / ``$2b$`` / ``$2y$``),
verified with PHP ``password_verify()``; real OPNsense HA configs also store
SHA-512 crypt (``$6$``), which netcanon accepts since #462.  Cisco type-9 /
type-8 / type-5 wrappers, Aruba SHA-1 hex and ``$1$`` MD5-crypt are still not
re-used.

## Cross-vendor mapping

Canonical surface:

```
CanonicalLocalUser(name, privilege_level, hashed_password, role)
```

### name

Round-trips cleanly.  Username is opaque text on both vendors.

### privilege_level / role

RouterOS named groups (``full`` / ``write`` / ``read`` / custom)
collapse to OPNsense's binary admin / non-admin model:

- RouterOS ``full`` → OPNsense ``<groupname>admins</groupname>``
  (privilege 15 equivalent)
- RouterOS ``write`` → OPNsense ``<groupname>admins</groupname>``
  with banner (closest analogue; OPNsense has no "limited admin")
- RouterOS ``read`` → OPNsense ``<groupname>users</groupname>``
  (privilege 1 equivalent)
- Custom RouterOS groups → OPNsense ``<groupname>users</groupname>``
  with banner; operator must define matching OPNsense privilege
  strings under ``<system>/<group>/<priv>`` post-migration.

### hashed_password

RouterOS ``/export`` does not surface hashed passwords (see above).
``CanonicalLocalUser.hashed_password`` arrives EMPTY after a
RouterOS parse.  OPNsense render therefore emits the user record
without a ``<password>`` element — OPNsense will refuse login until
the operator sets a password manually post-migration.

This is the structural blocker on this direction: even though
OPNsense bcrypt is well-documented, the source side carries no
password material to convert.

### Disposition

| Field | Disposition |
|---|---|
| `local_users[].name` | good |
| `local_users[].privilege_level` | lossy (RouterOS named groups → OPNsense binary admin/user) |
| `local_users[].role` | lossy (custom groups collapse with banner) |
| `local_users[].hashed_password` | unsupported (RouterOS source carries no password material) |
