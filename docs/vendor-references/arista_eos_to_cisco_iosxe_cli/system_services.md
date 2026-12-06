# System services (hostname / NTP / DNS / logging / clock): Arista EOS versus Cisco IOS-XE

## Arista EOS

Source: [EOS 4.36.0F — Switch Administration Commands](https://www.arista.com/en/um-eos/eos-switch-administration-commands)
Source: [EOS 4.36.0F — System Clock and Time Protocols](https://www.arista.com/en/um-eos/eos-system-clock-and-time-protocols)
Source: [Arista EOS Central — Configure and Troubleshoot DNS on EOS](https://ipv6-eos.arista.com/configure-and-troubleshoot-dns-on-eos/)
Retrieved: 2026-04-30

```
hostname switch1
ip domain-name example.com
ip name-server 10.0.0.53
ip name-server 10.0.0.54

ntp server 10.0.0.130 iburst
ntp server 10.0.0.131 prefer

clock timezone US/Pacific

logging host 10.0.0.200
logging trap informational
logging facility local6
```

Two notable Arista quirks:

- `ip domain-name` (hyphenated) versus Cisco's `ip domain name` (space).
  Both codecs handle the keyword variation.
- Arista timezone uses zoneinfo names (`US/Pacific`) while Cisco uses
  abbreviated zones (`PST`, with a separate `clock summer-time`
  declaration for DST).  The IOS-XE CLI codec reads an offset as
  the tz database's fixed zone of that offset only where no `clock
  summer-time` is stated (Cisco, Catalyst 9300 System Management
  Configuration Guide, IOS XE 17.12.x), and writes UTC and such a
  zone; any other name onto IOS-XE is a comment line that holds the
  job.
- Arista NTP defaults to `iburst` for faster sync; Cisco does not.

## Cisco IOS-XE

Source: Cisco IOS XE Network Management Configuration Guide — system
services.

```
hostname switch1
ip domain name example.com
ip name-server 10.0.0.53
ip name-server 10.0.0.54

ntp server 10.0.0.130
ntp server 10.0.0.131 prefer

clock timezone PST -8 0
clock summer-time PDT recurring

logging host 10.0.0.200
logging trap informational
logging facility local6
```

## Cross-vendor mapping

The canonical surface is several scalar / list fields on
`CanonicalIntent`:

```
hostname: str = ""
domain: str = ""
dns_servers: list[str] = Field(default_factory=list)
ntp_servers: list[str] = Field(default_factory=list)
timezone: str = ""
syslog_servers: list[str] = Field(default_factory=list)
```

Round-trip is good for hostname / domain / dns_servers /
ntp_servers / syslog_servers.

Timezone is **lossy**: Arista's `clock timezone US/Pacific` and
Cisco's `clock timezone PST -8 0` carry different information
(zoneinfo versus offset+DST).  The tree holds a name of the tz
database.  Arista's zoneinfo names are not tokens Cisco's `clock
timezone` takes, which expects a zone label and an offset: a name
that is one offset all year (`Etc/GMT+5`, UTC) is written as that
offset, and any other reaches IOS-XE as a comment line that holds the
job, never as an offset with other DST behaviour.  An IOS-XE offset
kept with a summer-time rule is read as no zone (a row).

NTP options (`prefer`, `iburst`, `key`, `source`) are dropped: the
canonical model stores `ntp_servers: list[str]` as bare addresses
only.

Disposition for hostname / domain / dns_servers / ntp_servers /
syslog_servers: **good**.

Disposition for timezone: **lossy**.  Reason: zoneinfo (Arista)
versus offset+DST (Cisco) carry different semantics.  Operator-
curated mapping table required for full fidelity.

Disposition for NTP per-server options: **lossy** (truncated to
host-only list).
