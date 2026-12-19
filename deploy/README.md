# deploy — netcanon ephemeral demo (demo.netcanon.net)

The production stack + host provisioning for the public demo. Spec:
[`docs/demo-plan/02-deployment.md`](../docs/demo-plan/02-deployment.md). The
warden/shim live in [`demo/warden/`](../demo/warden/).

## Files

| File | Role |
|---|---|
| `docker-compose.yml` | Production stack: caddy + warden + authz-shim + socket-proxy, 3 networks. Image refs are env-interpolated so the file stays digest-free — its in-repo hash **is** the published hash (**I6**). |
| `docker-compose.dev.yml` | Local Gate-1 override — builds warden+shim from source. |
| `Caddyfile` | TLS termination (Let's Encrypt; DNS-only Cloudflare → Caddy is the sole terminator), static landing/whitepaper, reverse-proxy to the warden, 2 MB body cap, no request logs on demo paths. |
| `cloud-init.yaml` | Hardened Ubuntu 24.04: docker, **key-only SSH**, **swap-off + core-dumps-off + journald-volatile** (I2), **fail2ban (SSH)**, unattended-upgrades, host firewall (443/80 + admin-only SSH, ICMPv6 allowed), chrony, `make` + `jq` for the deploy runbook, OOM protection. Clones this repo to `/opt/demo` and installs the TTL-backstop + demo-firewall units from it. |
| `systemd/` | `demo-ttl-backstop.{sh,service,timer}` — the warden-independent hard-TTL backstop (removes any `demo.*` container older than **1320 s** = `HARD_TTL + POOL_MAX_AGE + 120 s slack`, swept every 60 s). |
| `nftables/demo-int.nft` | The demo-int isolation rules (warden→instance ALLOW, instance→instance DENY, instance→warden DENY). |
| `Makefile` | `verify` / `verify-bundle` (Gate 4) / `whitepaper` / `deploy` / `down` + `dev-up` / `dev-down` / `smoke-*`. ⚠️ `drain` is **not implemented** and exits non-zero — the warden has no drain sentinel. |
| `demo.env.example` | Env template (image digests + ACME email). Copy → `demo.env` (**gitignored**; real values never commit). |
| `PINNED_PRODUCT_TAG` | The netcanon release the demo pins, as its `v` tag (the registry's tag is the same without the `v`). Bumped by ordinary PR. |

## Local Gate-1 (needs Docker)

```bash
cd deploy
cp demo.env.example demo.env    # edit: CADDY_IMAGE=caddy:2, ACME_EMAIL=...
                                #       SOCKET_PROXY_IMAGE=ghcr.io/tecnativa/docker-socket-proxy:v0.4.2
                                #       NETCANON_INSTANCE_IMAGE=registry.gitlab.com/netcanon/netcanon:X.Y.Z
                                #       (X.Y.Z: the tag in PINNED_PRODUCT_TAG, without its v)
                                # socket-proxy must be v0.4.0+ — older tags render
                                # haproxy.cfg outside the tmpfs and crash-loop
                                # against the service's read-only rootfs.
docker pull registry.gitlab.com/netcanon/netcanon:X.Y.Z
make dev-up
```

## Provisioning the host (Hetzner console)

Box: **CX23** (2 shared vCPU / 4 GB / 40 GB), **Ubuntu 24.04**, EU region, sized
for `MAX_ACTIVE = 14` ([07](../docs/demo-plan/07-budget.md#sizing)). The demo
launched on a CPX32 (4 vCPU / 8 GB, a cap of 32) and moved for cost. A release's
cap is a constant, and the warden refuses to start on a machine whose memory is
too small for it: deploy a release sized for the box.

**Moving to another box.** Hetzner cannot rescale a server to a plan with a
smaller disk, and the demo keeps nothing on disk, so a move is a fresh server:
provision it as below, deploy, run [VERIFY.md](VERIFY.md), point the DNS
records at the new address, and delete the old server once the records' TTL
has passed. Both run meanwhile; Hetzner bills by the hour.

⚠️ **x86 only.** `demo-publish.yml` builds the warden and shim amd64-only, so a
**CAX (ARM) box will not run them.**

### Create-server wizard

| Section | Setting | Why |
|---|---|---|
| Type | **CX23** | 2 vCPU / 4 GB; the cap of 14 fits with every instance at its measured peak |
| Location | **EU** (Falkenstein / Nuremberg / Helsinki) | EU hosting is itself on-message for a privacy demo |
| Image | **Ubuntu 24.04** | What `cloud-init.yaml` targets |
| Networking | **IPv4 + IPv6** | See the AAAA caveat below |
| SSH keys | **Add your key** | `ssh_pwauth: false` — key-only; you log in as `root` |
| Volumes | **none** | Claim 2 is *zero persistent volumes*; the local disk is already ~100x what is needed |
| Firewalls | **create one** (rules below) | Free, and filters *before* the host — it survives an nftables mistake |
| Backups | **off** | See below |
| Placement groups | **none** | Anti-affinity for multi-server fleets; this is one box |
| Labels | optional | e.g. `project=netcanon-demo`, `env=prod` |
| Cloud config | paste `cloud-init.yaml` **after editing the SSH source** | See below |

**Cloud firewall rules** — inbound only; leave outbound unrestricted (the host
pulls from GHCR and talks to Let's Encrypt):

- TCP **80, 443** from `0.0.0.0/0` + `::/0`
- TCP **22** from **your admin IP only**

**Backups: off — and not only for the ~20 % surcharge.** The host is reproducible
from this repo by design (`make deploy` from a clean clone converging *is* Gate
3's acceptance test), so a snapshot restores nothing the repo does not. It would
also put a provider-held copy of Caddy's TLS private key and `demo.env` at rest.
That is not a claims violation — session data is tmpfs-only and never touches
disk — but it is an extra copy of secrets with no upside. If you ever do enable
it, disclose it in the whitepaper's *What we do see* section.

**Before pasting `cloud-init.yaml`:** replace `203.0.113.0/24` in the
`/etc/nftables.conf` block with your real admin source. That rule is **IPv4-only**
— if you SSH over IPv6 you will be locked out until you uncomment the `ip6 saddr`
line beside it. Hetzner's web console is the way back in either way.

**IPv6 caveat — publish an `A` record only.** Docker's IPv6 is off by default, so
Caddy's published ports bind IPv4. Keep IPv6 on the server (free, useful
outbound), but do **not** add an `AAAA` record yet — it would advertise an
address that never answers.

### First boot — verify before deploying

cloud-init failures do not stop the boot, so check rather than assume:

```bash
ssh root@<ip>
grep -i fatal /var/log/cloud-init-output.log        # expect no output
systemctl is-active demo-ttl-backstop.timer demo-firewall.service
swapon --show                                        # expect empty (I2)
cat /proc/sys/kernel/core_pattern                    # expect |/bin/false, after any reboot too
systemctl is-enabled apport                          # expect disabled: it rewrites core_pattern when it starts
nft list table inet host_fw                          # 80/443 open, SSH pinned
docker --version && docker compose version
```

If the backstop timer or demo-firewall unit is inactive, **stop** — the host is
missing hard-TTL enforcement (I3) or network isolation (I4), both of which the
whitepaper claims.

### DNS

Add **`demo.netcanon.net` → A → `<your IPv4>`, DNS-only (grey cloud)** *before*
`make deploy`. Caddy terminates TLS itself; with the record missing or proxied,
the ACME HTTP-01 challenge fails and Caddy will not serve.

## Deploy (human-pulled, on the host)

No GitHub deploy secret exists; the operator SSHes in and runs this by hand.

**`cosign` is required** — `make deploy` fails closed without it:

```bash
curl -sSLo /usr/local/bin/cosign https://github.com/sigstore/cosign/releases/latest/download/cosign-linux-amd64
chmod +x /usr/local/bin/cosign && cosign version
```

Unpack the release bundle, then:

```bash
make deploy DEMO_TAG=demo-v0.1.0 BUNDLE=./bundle
```

`deploy` depends on `promote`, which depends on `verify-bundle`, so neither the
Gate-4 check nor the promotion can be skipped. Verification first: it
`cosign verify-blob`s `SHA256SUMS` against the **exact** signer identity of
either release leg (`demo-publish.yml@refs/tags/<DEMO_TAG>` on GitHub,
`.gitlab-ci.yml@refs/tags/<DEMO_TAG>` on GitLab.com — which is why the tag has to
be passed in; it is not recoverable from the bundle), then `sha256sum -c` makes that one
signed manifest vouch for every other asset. Only then does it pull the
digest-pinned images and `up -d`.

`promote` is the step that makes the verification mean something: it copies the
**verified** bundle's digests into `deploy/demo.env`, preserving your
`ACME_EMAIL` (the one value the bundle deliberately omits, since it is operator
data rather than a build output). Without it, `deploy` would verify a signed
bundle and then bring up whatever image refs happened to be sitting in
`demo.env` — which is exactly what the first real Gate-4 run caught.

Then `make whitepaper DEMO_TAG=demo-v0.1.0 BUNDLE=./bundle` to stamp the deploy date and
render the copy Caddy serves at `/whitepaper` (CI deliberately leaves that one
value blank — it cannot know when you deploy). Until you run it, `/whitepaper`
serves the committed template, banner and all.

Caddy serves **`deploy/site/`**, not the tracked `frontend/` — `make site`
(run for you by `make deploy`) copies the frontend there, and `make whitepaper`
renders the filled copy into it. `site/` is gitignored, so a deploy leaves the
host's git tree clean and `git status` stays useful for spotting real drift.
Rendering used to overwrite the tracked `frontend/whitepaper.html`, which left
the tree permanently dirty and once blocked a `git checkout` mid-deploy.

⚠️ `make site` copies **into** `site/` rather than replacing it, deliberately:
the directory is bind-mounted into a running Caddy, and deleting it would leave
that mount pointing at a removed inode — Caddy would go on serving a directory
nothing can write to, and every static path would break until the stack was
recreated.

## Traffic stats

The demo keeps no access log (claim 4) and the warden's counters are in-RAM, so
without sampling there is no answer to "how much traffic did this get". A
`demo-stats.timer` writes aggregate totals to `/var/log/demo-stats.jsonl` every
5 minutes — **totals only, no visitor dimension**, disclosed in the whitepaper's
*What we do see*.

```bash
# last sample
tail -1 /var/log/demo-stats.jsonl | jq .

# engagement: minted vs actually used (the ratio is the bounce rate)
jq -r '[.ts, (.warden.sessions_started//0), (.warden.sessions_that_translated//0)] | @tsv' \
  /var/log/demo-stats.jsonl

# sessions and refusals over the file, refusals broken out by cause
jq -r '[.ts, (.warden.sessions_started//0),
        (.warden.refusals_by_reason.rate_limited//0),
        (.warden.refusals_by_reason.capacity//0),
        (.warden.refusals_by_reason.create_failed//0)] | @tsv' /var/log/demo-stats.jsonl

# requests by status code
jq -r '[.ts, .http_requests_total, (.http_by_code|tostring)] | @tsv' /var/log/demo-stats.jsonl
```

Two things to know when reading it:

- **Counters reset.** They are cumulative-since-process-start, so a restart
  zeroes them. `warden_uptime_s` drops at the same moment — treat that as the
  reset marker, exactly like a Prometheus counter.
- **`warden: null` means the demo was unreachable** at that timestamp. That is a
  recorded outage, deliberately distinct from a missing sample (timer not run).

- **Refusals are split by cause**, because the three mean different things:
  `rate_limited` is one visitor being greedy (a **429**, not a 503 at all),
  `capacity` is genuine saturation — the only one that means "the box is too
  small" — and `create_failed` is Docker or the pinned image being broken. A
  create failure still answers `capacity` on the wire, so read the counter, not
  the status code, when deciding whether to resize. (These replaced a single
  `503_count` that summed all three; samples written before 2026-07-27 carry
  the old key and cannot be broken down.)
- **An instance can answer 503 itself**, and that one is none of the three.
  An instance works on one request that reads config text at a time
  (`NETCANON_CONFIG_LIMITS=small`), and answers `503` with `Retry-After`
  and a sentence in two cases.  **At once**, to any request that reads
  config text -- a translation too -- that arrives while three are in
  flight (one at work, two waiting): its body is not read.  And after a
  wait, to a sanitise or detection request that
  waited its whole 20 seconds behind the visitor's other request, or got
  its turn too late to finish (a translation in that case is a `200`
  whose job says the same).  Both are in
  `http_by_code` and in no warden counter.  One more reason to read the
  counters and not the status codes.
- **An instance can close a connection on an answer.**  An answer has the
  request's 20 seconds to be read in; one that has not gone out by then
  is abandoned and its connection closed.  A request whose body has
  not arrived in that time is answered `408`.  Neither is a fault of
  the instance; many of either is a visitor whose client does not read.
  (The server writes a line to its log for each, with byte counts; an
  instance's container keeps no log, so on the demo the sign is the
  client's: an answer shorter than the length it declared.)

## Uptime monitoring

[`.github/workflows/demo-uptime.yml`](../.github/workflows/demo-uptime.yml) runs
**off-host** — a monitor on the box cannot tell you the box is down. Two tiers:

- **Liveness**: `/`, `/whitepaper`, `/healthz` (including a warm-pool
  check, since a 200 with `pool: 0` means the site answers but no visitor can be
  served promptly) plus TLS days-remaining, which is really an ACME-failure
  alarm — you want to hear about a broken renewal *before* expiry. GETs only.
- **Synthetic `mint → translate → end`**, `workflow_dispatch` only. Catches the
  thing liveness cannot: the site answering while the pool is silently broken.
  **Run it after `make deploy`.**

Failures open a single deduped `demo-outage` issue and close it on recovery, so
one incident is one thread rather than one issue per probe. The alert step also
runs on a manual dispatch: alerting is the least-exercised code in any monitor,
so a healthy dispatch proves auth, permissions and the issue lookup work — with
no side effect — rather than leaving the first real execution to an incident.
The issue is a GitHub issue, so the alert job runs only on GitHub; elsewhere
the run's own status is the signal — red when a probe failed.

**The workflow has no schedule: it runs only when started by hand.** It ran
on a 15-minute cron on GitHub, and the repository is no longer run there.
Another forge that holds a copy of the repository runs its workflows on
shared CI runners, where the jobs skip the cron, so the cron there only
started runs that did nothing (about 96 a day). Nothing in this repository
watches the demo on a schedule: for that, use a hosted checker (below).

⚠️⚠️ **GitHub's cron did not run on its cadence — measured on this workflow,
over its first 11 hours, while it had one.** It fired, and every run
succeeded, but GitHub dropped most invocations:

| | configured | actual |
|---|---|---|
| interval | 15 min | **138 min** |
| slots fired | 37 of 37 | **5 of ~37 (14%)** |
| gaps between runs | — | 169 / 129 / 105 / 151 min |

The failure mode is **skipping, not lateness** — when a run does fire it is
punctual, landing 0.1–6.9 min after its slot. GitHub documents this: scheduled
workflows may be delayed under load, and runs may be dropped entirely. A
low-frequency cron sees that as delay (`zizmor.yml` on `17 4 * * 1` has run
189–761 min late every week for two months, because a weekly slot has no
successor to skip to); a 15-minute cron sees it as ~86% of slots silently
vanishing.

So the cadence was **aspirational**: worst-case detection was a couple of
hours, not fifteen minutes. That is a GitHub scheduling property, not a defect
in this workflow — the same file via `workflow_dispatch` completes in ~30 s.

**For outage detection, put a hosted checker on the liveness tier** and keep
this workflow, run by hand, for what a hosted service cannot express: the
synthetic mint → translate → end probe, and the alert plumbing.

### Hosted checker — the configuration to create

Any HTTP checker will do (UptimeRobot, Healthchecks.io, Better Stack…). It needs
an account, so it is set up by hand in that service's console; the settings are
recorded here so the configuration is reviewable in the repo rather than living
only in someone's dashboard.

| # | URL | Check | Interval | Catches |
|---|---|---|---|---|
| 1 | `https://demo.netcanon.net/` | HTTP 200 | 5 min | the box is down, TLS broken, Caddy dead |
| 2 | `https://demo.netcanon.net/healthz` | **alert if keyword `"pool":0` IS PRESENT** | 5 min | warm pool exhausted — answers 200 but cannot serve a visitor promptly |
| 3 | `demo.netcanon.net` | SSL/TLS expiry (usually free, ~14 days' notice) | daily | ACME renewal silently failing |

Monitor 2 is the interesting one: it ports the warm-pool assertion from the
GitHub workflow into the only vocabulary a hosted checker has. `"pool":0` is an
exact substring of the response only when the pool is genuinely empty — verified
against `pool=0/1/4`, and it does **not** collide with the sibling
`pool_recycled` / `pool_refill_failures` keys, because the match requires the
closing quote immediately after `pool`. If `POOL_SIZE` ever changes this keyword
still holds; only renaming the field breaks it.

⛔ **Do not point a checker at `POST /session/new`.** It would mint a real
session on every poll — ~288/day — which both burns instance slots and destroys
`sessions_that_translated` as a measure of human engagement. Session-minting
probes belong on the dispatch-only workflow, for exactly this reason. Stick to
the GETs above.

**No privacy cost.** The checker is a third party polling two endpoints that
already serve public, aggregate, visitor-free data. It sees nothing a visitor
could not `curl` themselves, and nothing that needs disclosing in the
whitepaper's *What we do see* beyond what is already there.

The hosted checker is the only thing that watches the demo on a schedule:
the workflow has none (above). The two compose: the checker sees an outage
within its interval, and a run of the workflow started by hand exercises the
synthetic probe a hosted service cannot express.

⚠️ **The monitor shows up in its own metrics.** Liveness adds ~12 requests/hour
of 200s to the Caddy counters, on top of the sampler's own ~12/hour against
`/healthz`. In quiet hours that is most of the 200s in the series — subtract it
before reading anything into request volume. It mints no session, so the
`sessions_*` counters stay clean; that is deliberate and guarded by
`test_the_scheduled_uptime_probe_mints_no_session`.

## DDoS / abuse posture

- **L7 abuse:** warden per-IP concurrency cap (2) + mint rate limit (≤30/600 s), Caddy 2 MB body cap, fail-closed 503 at `MAX_ACTIVE`, per-instance cpu/mem/pids caps, no egress.
- **SSH:** fail2ban jail (above).
- **Volumetric L3/L4:** ⚠️ **not mitigated** — DNS-only Cloudflare exposes the origin IP and adds no scrubbing; only Hetzner's free network-edge protection applies. A conscious residual of the DNS-only trust-model choice (orange-cloud would fix it but adds Cloudflare to the TCB). The no-log privacy design also limits fail2ban-on-HTTP.

## Status — Gate 1 ✅, Gate 3 ✅ (real host), Gate 4 pending a release

**Gate 1 passed** on Docker Desktop: the stack runs end to end (mint → iframed
`/migrate` with XFO stripped and CSP `frame-ancestors` rewritten → allowlist 404s
→ destroy), instance hardening is verified *as applied by dockerd*, and the
instance network has no egress. `tests/demo/test_live_stack_smoke.py` scripts
those proofs; `tests/demo/load_sanity.py` measures capacity.

**Gate 3 passed** on the CPX32 (Ubuntu 24.04, bare dockerd), 2026-07-26 — the
proofs Docker Desktop structurally cannot run:

- **I4 host nftables** — instance→instance and instance→warden both blocked, and
  warden→instance still reachable, so the ALLOW rule is not over-broad. The two
  denials surface as connect *timeouts* (a silent nftables `drop`), whereas I5
  egress fails immediately with no-route — different signatures for the two
  different mechanisms, which is itself corroboration.
- **I5 no egress** — instances cannot reach `1.1.1.1:443` or `8.8.8.8:53`.
- **`DOCKER-USER` idempotency and survival** — exactly one jump and four rules
  after a `demo-firewall` restart *and* after a full `dockerd` restart. The
  latter matters in production: `unattended-upgrades` bumping `docker.io` would
  otherwise be able to drop I4 silently.
- **Capacity re-measured on the box** — 2420 MiB projected at `MAX_ACTIVE = 32`
  against 7745 MiB total; worked-instance RSS median 72.0 MiB, 28% of the 256 MiB
  per-instance guardrail; fails closed at saturation; swap still empty. Within 2%
  of the Docker Desktop estimate in [07](../docs/demo-plan/07-budget.md#sizing).
  One caveat worth recording: at full saturation `31/32` sessions rendered output
  — a ~3% shortfall at the cap, not reproduced below it.

Gate 3 also caught a release blocker: `demo-publish.yml` pinned a socket-proxy
version that crash-loops under the service's read-only rootfs. Gate 1 had passed
only because it ran an untagged image. See `SOCKET_PROXY_TMPFS_SAFE` in
`tests/demo/test_demo_docs_truth.py`.

**Still unverified — needs a published release (Gate 4):**

- `make deploy`'s signature / `SHA256SUMS` gate.
- The digest-pinned production stack end to end. Gate 3 exercised the
  source-built dev stack, which is the same compose file with `build:` overlaid.

Nothing is deployed. Nothing auto-deploys.
