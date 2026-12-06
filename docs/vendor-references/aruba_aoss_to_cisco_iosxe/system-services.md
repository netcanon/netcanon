# System services — AOS-S source to OpenConfig NETCONF target

<!-- aoss-management-plane -->
> **Update 2026-11-13 — AOS-S reads and writes its management plane.**  This page was measured when the aruba_aoss parser read each `ip dns server-address` and `sntp server` line whatever its priority and whether or not the switch polled the server, and read no `ip dns domain-name`, `ntp server` or `logging` line, and when its renderer wrote every resolver and time server at priority 1 with no `sntp unicast`.  It now reads the domain, the resolvers by priority, the time servers the switch polls and up to six syslog servers, and writes each in the form the switch takes (a resolver or time server given by a name or after the third, and a syslog server that is no IPv4 address or after the sixth, left out under a `; review:` line, the job `partial`); the four keys are measured again: `domain` unsupported (dropped on 1, both sides empty on 6 of 7 cells); `dns_servers` unsupported (dropped on 3, both sides empty on 4 of 7 cells); `ntp_servers` unsupported (dropped on 3, both sides empty on 4 of 7 cells); `syslog_servers` unsupported (dropped on 2, both sides empty on 5 of 7 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/aruba_aoss__cisco_iosxe.yaml` holds the current one.

Source: [openconfig-system YANG schema docs](https://openconfig.net/projects/models/schemadocs/yangdoc/openconfig-system.html)
Retrieved: 2026-05-01

Source: [Aruba ArubaOS-Switch 16.11 Management and Configuration Guide for 2930F/2930M/3810/5400R](https://www.arubanetworks.com/techdocs/AOS-S/16.10/MCG/2930F-3810-5400/index.htm)
Retrieved: 2026-05-01

## OpenConfig system model — what would survive if wired

The `openconfig-system` YANG model defines a `<system>` top-level
container with these subtrees:

* `<system><config><hostname>` — single string
* `<system><dns><servers>` — list of DNS server addresses
* `<system><ntp><servers>` — list of NTP server addresses + auth
* `<system><clock><config><timezone-name>` — IANA tz database ident
* `<system><logging><remote-servers>` — list of syslog destinations

The aruba_aoss parser populates the corresponding canonical fields:

* `intent.hostname` from `hostname "<name>"` (quoted)
* `intent.dns_servers` from `ip dns server-address priority N <addr>`
* `intent.ntp_servers` from `sntp server priority N <addr>` (note:
  AOS-S uses SNTP; canonical normalises both)
* `intent.timezone` from `time timezone <minutes>`, a zone that is
  one offset all year only
* `intent.syslog_servers` from `logging <addr>`

## What the cisco_iosxe target render actually emits

Nothing.  The render path walks `intent.interfaces` only.  No
`<system>` element appears in the output.

The CapabilityMatrix declares `/system/hostname`, `/system/dns-server`,
and `/system/ntp-server` under `supported` to keep cross-codec mesh
translations from classifying these paths as `unsupported` on the
target side, but the render is aspirational.

## Direction-specific detail

AOS-S source carries SNTP not NTP — even if the cisco_iosxe render
were wired, the protocol distinction would already be erased on the
canonical layer (both vendors collapse to a `list[str]` of server
addresses).  This loss happens at parse time, upstream of the
render-side wire-up gap.

For timezone, the gap is on the render side.  The AOS-S codec reads an offset of whole hours with no `time
daylight-time-rule` beside it as the tz database's fixed zone of
that offset (`-480` is `Etc/GMT+8`); an offset kept with a
daylight-time rule is a row and no zone.  The
cisco_iosxe codec declares `/system/timezone` unsupported and
writes no zone.

## Disposition

| Field | Disposition | Reason |
|---|---|---|
| `hostname` | unsupported | target render gap |
| `domain` | not_applicable | AOS-S parser doesn't populate |
| `dns_servers` | unsupported | target render gap |
| `ntp_servers` | unsupported | target render gap (also SNTP/NTP collapse upstream) |
| `timezone` | unsupported | target render gap |
| `syslog_servers` | unsupported | target render gap |
