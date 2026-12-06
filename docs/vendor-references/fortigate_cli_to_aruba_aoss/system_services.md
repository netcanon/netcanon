# System services: FortiGate FortiOS versus Aruba AOS-S

<!-- aoss-management-plane -->
> **Update 2026-11-13 — AOS-S reads and writes its management plane.**  This page was measured when the aruba_aoss parser read each `ip dns server-address` and `sntp server` line whatever its priority and whether or not the switch polled the server, and read no `ip dns domain-name`, `ntp server` or `logging` line, and when its renderer wrote every resolver and time server at priority 1 with no `sntp unicast`.  It now reads the domain, the resolvers by priority, the time servers the switch polls and up to six syslog servers, and writes each in the form the switch takes (a resolver or time server given by a name or after the third, and a syslog server that is no IPv4 address or after the sixth, left out under a `; review:` line, the job `partial`); the four keys are measured again: `domain` good (preserved on 1, both sides empty on 3 of 4 cells); `dns_servers` good (preserved on 4 of 4 cells); `ntp_servers` lossy (dropped on 1, both sides empty on 3 of 4 cells); `syslog_servers` unsupported (none of the 4 cells states one).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/fortigate_cli__aruba_aoss.yaml` holds the current one.

<!-- fortios-resolver-slots -->
> **Update 2026-11-12 — the FortiGate parser reads the IPv6 resolver slots, and a slot printed as the unspecified address as none.**  It read `set primary` and `set secondary` of `config system dns` only, and read a slot printed as `0.0.0.0` as a resolver.  It now reads `set ip6-primary` and `set ip6-secondary` too -- Fortinet's CLI reference (7.6.6) gives FortiOS these four slots, two IPv4 and two IPv6, and no third of either family -- and a slot printed as `0.0.0.0` or `::` (its default, which a printout of the whole configuration shows) as none.  No measurement of this pair moved: the committed FortiGate inputs state IPv4 resolvers only.  A sentence below that gives FortiOS a third slot is not borne out by that reference.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/fortigate_cli__aruba_aoss.yaml`.

This is the reverse-direction sibling of
[`../aruba_aoss_to_fortigate_cli/system_services.md`](../aruba_aoss_to_fortigate_cli/system_services.md).
The vendor surfaces and source URLs are unchanged; this file flips
the cross-vendor mapping perspective so a FortiGate-source
migration to Aruba AOS-S is the worked direction.

## FortiGate FortiOS CLI

Source: [Fortinet Document Library — FortiGate CLI Reference](https://docs.fortinet.com/document/fortigate/7.4.0/cli-reference/) (FortiOS 7.4 CLI Reference).
Source: [Fortinet Document Library — FortiOS Cookbook](https://docs.fortinet.com/document/fortigate/7.4.0/cookbook/) (timezone numeric-index table).
Retrieved: 2026-04-30

```
config system global
    set hostname "fgt-edge"
    set timezone 04
end
config system dns
    set primary 10.0.0.53
    set secondary 10.0.0.54
    set domain "example.com"
end
config system ntp
    set ntpsync enable
    set type custom
    config ntpserver
        edit 1
            set server "10.0.0.130"
        next
    end
end
config log syslogd setting
    set status enable
    set server "10.0.0.200"
    set facility local6
end
```

## Aruba AOS-S

Source: [Aruba ArubaOS-Switch 16.10 Management and Configuration Guide for 2930F/2930M/3810/5400R](https://www.arubanetworks.com/techdocs/AOS-S/16.10/MCG/2930F-3810-5400/index.htm)
Retrieved: 2026-04-30

```
hostname "fgt-edge"

ip dns server-address priority 1 10.0.0.53
ip dns server-address priority 2 10.0.0.54

sntp unicast
sntp server priority 1 10.0.0.130
time daylight-time-rule continental-us-and-canada
time timezone -480

logging 10.0.0.200
logging facility local6
```

## Cross-vendor mapping (FortiGate -> Aruba)

Canonical surface (same as the forward direction):

```
hostname: str = ""
domain: str = ""
dns_servers: list[str]
ntp_servers: list[str]
timezone: str = ""
syslog_servers: list[str]
```

- **hostname** — `good`.  FortiOS `set hostname` -> Aruba
  `hostname "X"` (re-quoted on render).  FortiOS caps at 35
  characters; AOS-S typically caps at 32 — a 35-char FortiGate
  hostname truncates on Aruba render.
- **domain** — `lossy`.  FortiOS `set domain "example.com"` lands
  in canonical, but the aruba_aoss codec does not currently
  render a separate domain directive.  The value drops on Aruba
  render unless the operator pre-folds it into the hostname
  (`hostname "fgt-edge.example.com"`).
- **dns_servers** — `good`.  FortiOS exposes only primary /
  secondary / hidden tertiary; these all land in the canonical
  list and Aruba renders `ip dns server-address priority N <addr>`
  in canonical-list order.  No truncation in this direction.
- **ntp_servers** — `lossy`.  Address list is preserved.  FortiOS
  uses NTP, Aruba uses SNTP — protocol distinction lost.
  Per-server modifiers drop on round-trip.
- **timezone** — `lossy`.  A FortiOS zone by its name (7.4.2 on)
  that is one offset all year reaches AOS-S as `time timezone
  <minutes>` (`Etc/GMT+8` is `-480`); any other name is a `;
  review:` comment line that holds the job, AOS-S taking an offset
  and a daylight-time rule, not a name.  A numeric index (`set
  timezone 04`, before 7.4.2) is read as no zone.
- **syslog_servers** — `good`.  FortiOS's three syslog backends
  (`syslogd` / `syslogd2` / `syslogd3`) collapse to the canonical
  list which Aruba's `logging <addr>` directive can emit unbounded.
  No truncation in this direction.  Severity / facility tokens not
  modelled.

Reverse-direction observation: most of the lossy-ness on the
forward (Aruba -> FortiGate) direction came from FortiOS's tighter
schemas (3-DNS, 3-syslog, 3-NTP); on FortiGate -> Aruba the bottle-
neck flips to the canonical schema's domain-not-rendered gap and
timezone-format mismatch.

Disposition summary: **good** for hostname / dns_servers / syslog_servers.
**Lossy** for domain (Aruba codec render gap) / ntp_servers (protocol
distinction) / timezone (format mismatch).
