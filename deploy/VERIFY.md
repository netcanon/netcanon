# VERIFY.md — verifying the netcanon public demo's claims

This file is the runbook for verifying every claim made in the demo whitepaper
(live at `/whitepaper` on the demo host; source at `docs/DEMO_WHITEPAPER.md`).
Each proof below is a copy-paste command sequence, not a description. If a
command's output does not match the "expected" line, the claim is broken — file
an issue.

Proofs are tagged with one of two tiers:

- **[V] Visitor-verifiable** — runnable from your own browser or machine,
  trusting nothing served by us. These stand on their own.
- **[O] Operator-attested** — require SSH access to the demo host. Visitors
  cannot run them against production, but every [O] proof is **locally
  reproducible**: the demo stack is built from this repo and pinned by digest,
  so you can `docker run` the identical images on your own machine and execute
  every [O] row yourself.

One honest caveat up front: **no hosted demo can remotely prove its own
runtime**. A server can always lie about what it is running. The [V] proofs
narrow what a lying server could get away with; the [O] proofs plus digest
pinning let you reconstruct the exact stack independently. The ultimate proof
is running netcanon locally — it is a single container.

---

## Reproducibility & signatures

### `make verify` — pin comparison

From `deploy/` in this repo:

```bash
cd deploy/
make verify
```

This prints the pinned image digests (from `demo.env`) and the SHA-256 of the
compose file. Compare them, byte for byte, against the reproducibility block in
the whitepaper. If they match, the repo you are reading is the recipe for the
stack the whitepaper describes. (This attests the *recipe*; proof 7 below
covers what it does and does not say about the live host.)

### Cosign — netcanon instance image, releases up to 0.7.7 (GHCR)

The netcanon images on GHCR, the releases up to 0.7.7, are signed keyless via
Sigstore, using GitHub Actions OIDC. Releases from 0.8.0 on, the one
`deploy/demo.env.example` pins among them, are on the GitLab registry only:
verify those with the next section. Resolve the digest, then verify against
the digest — never against a mutable tag:

```bash
# Resolve the immutable digest for the pinned release
DIGEST=$(docker buildx imagetools inspect ghcr.io/netcanon/netcanon:X.Y.Z \
  --format '{{json .Manifest}}' | jq -r .digest)

cosign verify ghcr.io/netcanon/netcanon@sha256:${DIGEST#sha256:} \
    --certificate-identity 'https://github.com/netcanon/netcanon/.github/workflows/docker-publish.yml@refs/tags/vX.Y.Z' \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Notes:

- Replace `vX.Y.Z` with the exact release tag of the image you verify (for a
  bundle, the one its `deploy/demo.env` pins in `NETCANON_INSTANCE_IMAGE`),
  and `X.Y.Z` with the same tag without its `v`: the registry's tags carry
  none.
- Verify the **digest**, not the tag. Tags are mutable; digests are not.
- `--certificate-identity` is the **full pinned signer identity** — the exact
  workflow file at the exact tag ref — not a regexp. It must match
  byte-for-byte. A passing verification means: this exact image was built by
  that exact GitHub Actions workflow, at that exact tag, in the public
  `netcanon/netcanon` repo, and signed via Sigstore's transparency log.

### Cosign — the same image from the GitLab.com release leg

A release from 0.8.0 on is cut by the GitLab.com leg ([`.gitlab-ci.yml`](../.gitlab-ci.yml),
which publishes only while that project's `RELEASE_LEG` variable is `on`), and
built, pushed and signed there, under GitLab.com's OIDC identity:

```bash
DIGEST=$(docker buildx imagetools inspect registry.gitlab.com/netcanon/netcanon:X.Y.Z \
  --format '{{json .Manifest}}' | jq -r .digest)

cosign verify registry.gitlab.com/netcanon/netcanon@sha256:${DIGEST#sha256:} \
    --certificate-identity 'https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/vX.Y.Z' \
    --certificate-oidc-issuer https://gitlab.com
```

Notes:

- The identity is the pipeline **file** at the exact tag. The double slash is
  GitLab's: the project path, then the file.
- The `netcanon` group on GitLab.com is the project's own, so no one else can
  sign under that path. Releases from 0.8.0 on are cut there; an earlier
  tag verifies only against the GitHub identity above.
- Each leg built its own image, so the two digests differ. Verify a GHCR digest
  against the GitHub identity and a `registry.gitlab.com` digest against the
  GitLab one — each exactly, never a regexp that spans both.

### Cosign — demo stack images (live from the first `demo-v<semver>` tag)

The warden and the create-body authz shim are both Trusted Computing Base, and
both are built, signed, SBOM-attested and provenance-attested by the release
pipeline. A demo release made on GitHub, before releases moved to GitLab.com,
was signed by its workflow file there (since removed) at the exact demo tag:

```bash
# Digests come from the bundle's demo.env; verify each against its tag identity.
cosign verify ghcr.io/netcanon/netcanon-demo-warden@sha256:<digest> \
    --certificate-identity 'https://github.com/netcanon/netcanon/.github/workflows/demo-publish.yml@refs/tags/demo-v0.1.0' \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com

cosign verify ghcr.io/netcanon/netcanon-demo-warden-shim@sha256:<digest> \
    --certificate-identity 'https://github.com/netcanon/netcanon/.github/workflows/demo-publish.yml@refs/tags/demo-v0.1.0' \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Notes:

- Replace `demo-v0.1.0` with the demo tag the running bundle came from, and each
  `<digest>` with the value in that bundle's `demo.env`.
- This is a **second, separate** signer identity from the product image's
  (`docker-publish.yml@refs/tags/vX.Y.Z`). Two artifacts, two identities, two
  verify commands. Never widen either regexp to cover both.
- From the GitLab.com release leg the images are on its registry, and one
  pipeline file signs both kinds of release; the tag tells them apart
  (`refs/tags/demo-v…` here, `refs/tags/v…` for the product):

  ```bash
  cosign verify registry.gitlab.com/netcanon/netcanon/netcanon-demo-warden@sha256:<digest> \
      --certificate-identity 'https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/demo-v0.1.0' \
      --certificate-oidc-issuer https://gitlab.com

  cosign verify registry.gitlab.com/netcanon/netcanon/netcanon-demo-warden-shim@sha256:<digest> \
      --certificate-identity 'https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/demo-v0.1.0' \
      --certificate-oidc-issuer https://gitlab.com
  ```
- Demo tags are `demo-v<major>.<minor>.<patch>`. The release pipeline starts for
  no other shape (its `workflow: rules`), because a tag like `demo-v1-rc1` would
  produce a signature no identity above can match.
- **Status:** live. Demo releases have been cut and published, so the signatures
  above are real and verifiable today — Gate 4 (verifying a published bundle with
  the operator's own cosign commands before deploying it) has been run. Use the
  tag the running bundle came from; `deploy/demo.env` on the host records the
  digests actually deployed, and `make verify` prints them.

### Verify the deploy bundle itself

`SHA256SUMS` in each demo release is signed with `cosign sign-blob`, so the
bundle is not a mutable, unsigned link in the chain:

```bash
cosign verify-blob SHA256SUMS \
    --bundle SHA256SUMS.cosign.bundle \
    --certificate-identity 'https://github.com/netcanon/netcanon/.github/workflows/demo-publish.yml@refs/tags/demo-v0.1.0' \
    --certificate-oidc-issuer https://token.actions.githubusercontent.com

sha256sum -c SHA256SUMS      # then confirm every asset matches
```

A bundle from the GitLab.com release leg is signed by its pipeline file at the
demo tag (`make verify-bundle` tries both identities, each exactly, and names the
one that verified):

```bash
cosign verify-blob SHA256SUMS \
    --bundle SHA256SUMS.cosign.bundle \
    --certificate-identity 'https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/demo-v0.1.0' \
    --certificate-oidc-issuer https://gitlab.com
```

---

## Live proofs

### 1. Canary forensics — pasted configs leave no trace (claims 2, 3, 4) [O]

Start a session, paste a config containing a unique canary
(`CANARY-$(openssl rand -hex 8)`), translate it, end the session. Then sweep
the entire host:

```bash
CANARY="CANARY-$(openssl rand -hex 8)"
echo "$CANARY"   # paste a config containing this string into a session, translate, end session

docker ps -a | grep <instance-id>
# expected: no output — the container is gone, not stopped

grep -r CANARY- / --binary-files=text --exclude-dir={proc,sys,dev}
# expected: zero hits anywhere on the filesystem

journalctl | grep CANARY-
# expected: zero hits in any journal

# NOTE: naive grep is OOM-killed on a large device — it buffers unbounded on
# binary data with no newlines. Bound the line length first:
LC_ALL=C tr -c '[:print:]' '
' < /dev/sda | LC_ALL=C grep -c CANARY-
# expected: zero hits — raw block-device sweep, catches deleted-but-unallocated blocks too
#
# Run the canary through WITHOUT saving any response to host disk. A harness that
# writes the canary to /tmp will find its own files and read as a claim violation.
```

Also run the same sweep **before** the TTL expires, while the session is still
alive: the canary must appear nowhere on disk even for a live session (it lives
only in tmpfs and process memory).

Error-path variant: repeat the full sweep after each of (a) an oversized
request body, (b) a malformed body, (c) a mid-stream client kill, (d) a forced
500 — each with its own distinct `CANARY-` value. Error paths must be as clean
as the happy path.

- expected: every sweep, on every path, returns zero hits.

### 2. Mount proof — read-only rootfs, tmpfs-only writes (claim 2) [O]

During a live session:

```bash
docker inspect <id> | jq '.[0].HostConfig.ReadonlyRootfs, .[0].Mounts'
# expected: true, and every mount is tmpfs — no bind mounts, no volumes

docker diff <id>
# expected: only paths under the tmpfs mounts — nothing on the container's root layer changed
```

### 3. Swap proof — session data cannot be paged to disk (claim 5) [O]

```bash
swapon --show
# expected: empty — the host has no swap at all

docker inspect <id> | jq '.[0].HostConfig.Memory, .[0].HostConfig.MemorySwap'
# expected: two equal non-zero numbers — Memory == MemorySwap means zero swap allowance even if swap existed
```

### 4. Egress + segmentation — instances can reach nothing (claim 6) [O]

```bash
docker network inspect demo-int | jq '.[0].Internal'
# expected: true — the instance network has no route out
```

From inside an instance's network namespace (via `nsenter -t <pid> -n` or a
probe container attached to `demo-int`), attempt four connections:

```bash
# 1. the internet
timeout 3 bash -c 'cat < /dev/null > /dev/tcp/1.1.1.1/443'; echo "exit=$?"
# 2. a sibling instance's IP
timeout 3 bash -c 'cat < /dev/null > /dev/tcp/<sibling-ip>/8000'; echo "exit=$?"
# 3. the warden API port
timeout 3 bash -c 'cat < /dev/null > /dev/tcp/<warden-ip>/<api-port>'; echo "exit=$?"
# 4. the socket-proxy
timeout 3 bash -c 'cat < /dev/null > /dev/tcp/<socket-proxy-ip>/2375'; echo "exit=$?"
# expected: all four fail (non-zero exit / timeout)
```

The nftables policy is directional: warden→instance **ALLOW**,
instance→instance **DENY**, instance→warden **DENY**. The socket-proxy is
unreachable *by construction* — it sits only on the `warden-sock` network,
which no instance is ever attached to.

### 5. Isolation — sessions are distinct and unforgeable (claim 1) [V then O]

[V] part, from your own browser: open two browser profiles (or one normal + one
private window) and start a session in each. Each page header shows a
**distinct instance-id chip** — that is the `instance_id`, not the routing
token. End session A (or wait out its TTL). Session A's `nc_route` cookie is
now dead: every further request from profile A returns **404**, while profile B
continues working untouched.

[O] part, confirming the mechanism:

```bash
docker ps --filter label=demo.instance
# expected: one container per active session, each with its own id
```

Routing is by the `HttpOnly` `nc_route` cookie — page JavaScript cannot read or
forge it, so one session cannot craft its way into another's instance.

- expected: distinct chips; dead session → 404s; live session unaffected.

### 6. Capacity — global cap, per-IP cap, slot reclaim SLO (claim 8) [O, per-IP part V]

```bash
# script mints MAX_ACTIVE (14) sessions, then attempts one more
./scripts/mint_sessions.sh 15
# expected: sessions 1-14 succeed; mint 15 first reclaims the longest-idle
#           session that has never translated, else returns 503; UI shows the busy state
```

[V] per-IP part, from your own machine: open 3 concurrent sessions from one IP.

- expected: the 3rd is refused (per-IP cap is 2) — you can watch the refusal
  yourself in the browser.

Capacity SLO: close a tab (the beacon path fires on unload) and watch the slot.

- expected: the closed tab's slot is freed within **≤ 90 s**.

### 7. Reproducibility — the repo is the recipe (claim 9) [V]

```bash
cd deploy/
make verify
# expected: printed image digests + compose sha256 match the whitepaper's reproducibility block exactly
```

Honest scope note: this attests **the repo**, not the live host. It proves the
published recipe matches the published claims; it cannot remotely prove the
host is running that recipe (see the caveat in the intro).

### 8. Page cleanliness — the page itself stores and leaks nothing (claim 10) [V]

In your browser's devtools on the demo page:

```text
Application tab -> Cookies / Local Storage / Session Storage
# expected: the page sets no cookies and no localStorage/sessionStorage

Network tab (reload the page)
# expected: no third-party requests — every request goes to the demo origin

View source
# expected: self-contained — no external script/style/font origins
```

The only cookie present is the warden's `HttpOnly` routing cookie (`nc_route`),
which is set by the server, unreadable by page JS, and disclosed in the
whitepaper's "What we do see" section.

### 9. Framing — the instance is embeddable only by us (claim 2) [O]

With a live session rendered in the demo page's iframe: the instance renders
(not a blank frame), and the proxied response carries the rewritten headers.
Check via curl through the warden, or in devtools → Network → the iframe
document's response headers:

```bash
# a cookie-routed instance page (the warden proxies /migrate to your instance)
curl -sD - -o /dev/null --cookie 'nc_route=<token>' https://<demo-host>/migrate
# expected: NO X-Frame-Options header, and CSP contains: frame-ancestors 'self'
```

The warden strips `X-Frame-Options` and rewrites `Content-Security-Policy`
`frame-ancestors` to `'self'` — so the instance frames on the demo page but
nowhere else.

### 10. Volume reap — no orphaned storage (claim 2) [O]

After a full session lifecycle (create → use → destroy):

```bash
docker volume ls
# expected: no anonymous volume attributable to the instance — nothing to reap because nothing was created
```

### 11. TTL independence — cleanup survives warden death (claim 3) [O]

Two independent mechanisms, neither relying on the warden's in-memory session
dict:

```bash
# (a) startup label-sweep: create a demo-labeled instance, then kill and restart the warden
docker kill demo-warden && docker start demo-warden
docker ps -a --filter label=demo.instance
# expected: the pre-restart instance is force-removed on warden startup — the warden adopts nothing

# (b) host systemd timer: stop the warden entirely, let a demo.*-labeled container
#     exceed the backstop ceiling (HARD_TTL + POOL_MAX_AGE + 120s slack = 1320s).
#     The slack guarantees this creation-age sweep can never fire inside a live
#     session's assignment-relative 900s window.
systemctl list-timers | grep demo-ttl-backstop     # sweep cadence: 60s
docker ps -a --filter label=demo.instance
# expected: once creation age exceeds 1320s, the timer force-removes it (within one
#           60s sweep) with the warden still stopped
```

The **age comparison** inside that script is covered by the smoke suite and no
longer depends on anyone sitting through the 1320 s wait: `test_the_backstop_
discriminates_by_age_at_its_real_ceiling` runs the unmodified script at its real
ceiling against one container labelled older than it and one younger, and
`test_the_created_at_label_is_epoch_seconds_matching_real_creation` checks the
warden's `demo.created_at` against the container's true creation time.

That pair covers what a ceiling-forced-to-0 test cannot: at a ceiling of 0 there
is no such thing as a "fresh" container, so a script that had lost its age
comparison entirely — or a label in the wrong units — would still remove
everything and look correct. What remains genuinely host-only is the wall-clock
half above: a real container ageing past 1320 s while the warden is stopped.

### 12. Core-dump proof — crashes leave no memory image on disk (claim 5) [O]

Crash a process inside a live instance:

```bash
docker exec <id> sh -c 'kill -SIGSEGV <worker-pid>'

ls -la /var/crash /var/lib/systemd/coredump /var/lib/apport/coredump 2>/dev/null
# expected: nothing new appears in any of them
```

Why: `kernel.core_pattern` discards cores, `systemd-coredump` is configured
`Storage=none` / `ProcessSizeMax=0`, and apport is neutered. A crashing worker
whose memory contains a pasted config cannot write that memory to disk.

### 13. Fernet key never on disk (claim 7) [O]

Run this from the host using the **raw host docker socket** — not the warden's
proxied path, whose allowlist forbids `exec` by design:

```bash
docker exec <id> sh -c 'ls -la /app/data/.fernet_key'
# expected: "No such file or directory" — the key file does not exist

docker exec <id> printenv NETCANON_FERNET_KEY
# expected: set — a per-instance random key, injected as env at create time
```

Belt and braces: `/app/data` is tmpfs regardless (proof 2), so even if the
file had existed, it would never have touched disk.

### 14. A paste cannot ask the instance for more than it holds [O]

An instance runs with `NETCANON_CONFIG_LIMITS=small`.  An image built before
netcanon had config limits **ignores that variable and says nothing**, so the
variable in `docker inspect` proves nothing: this proof is by behaviour.  From
the host, against one freshly assigned instance (raw host docker socket, as in
proof 13; `<ip>` is the instance's address on `demo-int`, `<key>` its
`NETCANON_API_KEY`):

```bash
IP=<ip> KEY=<key> python3 - <<'PY'
import json, os, urllib.request

def ask(source, text):
    body = json.dumps({"source": source, "target": "cisco_iosxe_cli", "raw_text": text}).encode()
    req = urllib.request.Request(
        f"http://{os.environ['IP']}:8000/api/v1/migration/plan", data=body,
        headers={"Authorization": "Bearer " + os.environ["KEY"], "Content-Type": "application/json"})
    job = json.load(urllib.request.urlopen(req, timeout=30))
    print(job["status"], (job.get("refusal") or {}).get("limit"))

# one AOS-S line of 800 ranges of 1,001 ports
ask("aruba_aoss", 'hostname "T"\nvlan 10\n   tagged '
    + ",".join(f"{1 + i * 1001}-{(i + 1) * 1001}" for i in range(800)) + "\n   exit\n")
# 1,000 Arista trunks that each allow VLANs 2-4000
ask("arista_eos", "hostname T\n!\n" + "".join(
    f"interface Ethernet{n}\n   switchport mode trunk\n   switchport trunk allowed vlan 2-4000\n!\n"
    for n in range(1, 1001)))
# 1,000 trunks that allow every VLAN, and 1,000 VLANs
ask("cisco_nxos", "hostname T\n" + "".join(f"vlan {v}\n  name V{v}\n" for v in range(2, 1002)) + "".join(
    f"interface Ethernet{p // 48 + 1}/{p % 48 + 1}\n  switchport\n  switchport mode trunk\n"
    "  switchport trunk allowed vlan all\n" for p in range(1000)))
# a real shape: 48 trunks that leave one VLAN out, ten VLANs declared
ask("cisco_iosxe_cli", "hostname T\n!\n" + "".join(f"vlan {v}\n name V{v}\n!\n" for v in range(10, 20)) + "".join(
    f"interface GigabitEthernet1/0/{n}\n switchport mode trunk\n switchport trunk allowed vlan 1-99,101-4094\n!\n"
    for n in range(1, 49)) + "end\n")
PY
# expected, in this order:
#   failed ports
#   failed vlan_ids
#   failed vlan_ids
#   completed None

docker exec <id> cat /sys/fs/cgroup/memory.events   # expected: oom_kill 0
docker inspect -f '{{.State.Status}} {{.State.OOMKilled}}' <id>   # expected: running false
```

An image without the limits is killed by the first of these, or answers
`completed` or `partial` to it (the release before the limits, given the
same variable, was killed by the first and, started again, by the second:
`exited true`).  Measured with the limits, in a container with an
instance's own, each sent five times: the three are refused in 0.05 seconds
or less with the instance at 86–94 MB of the 268 that 256 MiB are, and the
fourth is translated.

### 15. Pastes at once take turns, and do not add up [O]

Every limit of proof 14 is for one request.  Two of the largest requests
`small` admits, at once, ended an instance that either of them fitted in;
so under `small` an instance works on one request that reads config text at
a time, and a second waits its turn.  An image built before that runs them
together, and says nothing: by behaviour again, against one freshly
assigned instance (`<ip>` and `<key>` as in proof 14).  Three at once, of
the text that reaches every limit of `small`, in a body the proxy would
take:

```bash
IP=<ip> KEY=<key> python3 - <<'PY'
import json, os, threading, urllib.request

# every limit of `small` at once: 256 trunks that allow every VLAN, 193 VLANs
# (and VLAN 1, which a trunk that states no native VLAN carries untagged),
# 2,244 one-line interfaces, and static routes up to the proxy's two megabytes
text = "hostname T\n!\n" + "".join(f"vlan {v}\n name V{v}\n!\n" for v in range(2, 195)) + "".join(
    f"interface GigabitEthernet{i // 48 + 1}/0/{i % 48 + 1}\n switchport mode trunk\n"
    " switchport trunk allowed vlan all\n!\n" for i in range(256)) + "".join(
    f"interface Gi{i + 100}\n" for i in range(2244)) + "".join(
    f"ip route 10.{a >> 16}.{a >> 8 & 255}.{a & 255} 255.255.255.255 192.0.2.1\n"
    for a in range(1, 38001)) + "end\n"
body = json.dumps({"source": "cisco_iosxe_cli", "target": "opnsense", "raw_text": text}).encode()
said = []

def ask():
    req = urllib.request.Request(
        f"http://{os.environ['IP']}:8000/api/v1/migration/plan", data=body,
        headers={"Authorization": "Bearer " + os.environ["KEY"], "Content-Type": "application/json"})
    resp = urllib.request.urlopen(req, timeout=30)
    said.append(resp.headers["X-Netcanon-Job-Status"])
    resp.read()

threads = [threading.Thread(target=ask) for _ in range(3)]
for t in threads: t.start()
for t in threads: t.join()
print(len(body) < 2_000_000, sorted(said))
PY
# expected:
#   True ['partial', 'partial', 'partial']

docker exec <id> cat /sys/fs/cgroup/memory.events   # expected: oom_kill 0
docker inspect -f '{{.State.Status}} {{.State.OOMKilled}}' <id>   # expected: running false
```

(`partial`: the target reports what it cannot carry, which is this text's
answer whoever sends it.)  An image without the turns loses all three
connections and is `exited true`: measured, both for the release before
the limits and for an image with the limits of proof 14 and no turns.
Measured with them, in a container with an instance's own limits and the
two-megabyte text of the budget's table: the three
are answered one after the other in 6 to 8 seconds, with the
instance at 189 MB of its 268 the first time and at 233 MB after
30 such rounds, by when it had stopped rising.

### 16. A burst of pastes is turned away before it is read [O]

Proof 15 sends three at once, which is as many as an instance takes: one
at work and two waiting.  A request's body is memory before the request
can ask for its turn, and bodies that arrived together used to add up
however few of the requests were let work: twelve at once could end an
instance, and twenty did.  So an instance counts a request that reads
config text when its HEADERS arrive, and one that finds the three places
taken is answered 503 at once, its body unread.  An image built before
that reads every body first.  Twenty at once, of the request of proof 15
(`<ip>` and `<key>` as in proof 14):

```bash
IP=<ip> KEY=<key> python3 - <<'PY'
import json, os, threading, time, urllib.error, urllib.request

text = "hostname T\n!\n" + "".join(f"vlan {v}\n name V{v}\n!\n" for v in range(2, 195)) + "".join(
    f"interface GigabitEthernet{i // 48 + 1}/0/{i % 48 + 1}\n switchport mode trunk\n"
    " switchport trunk allowed vlan all\n!\n" for i in range(256)) + "".join(
    f"interface Gi{i + 100}\n" for i in range(2244)) + "".join(
    f"ip route 10.{a >> 16}.{a >> 8 & 255}.{a & 255} 255.255.255.255 192.0.2.1\n"
    for a in range(1, 38001)) + "end\n"
body = json.dumps({"source": "cisco_iosxe_cli", "target": "opnsense", "raw_text": text}).encode()
served, refused, other = [], [], []

def ask():
    req = urllib.request.Request(
        f"http://{os.environ['IP']}:8000/api/v1/migration/plan", data=body,
        headers={"Authorization": "Bearer " + os.environ["KEY"], "Content-Type": "application/json"})
    try:
        resp = urllib.request.urlopen(req, timeout=30)
        resp.read()
        (served if resp.headers["X-Netcanon-Job-Status"] == "partial" else other).append(time.monotonic())
    except urllib.error.HTTPError as err:
        words = json.load(err).get("detail", "")
        busy = err.code == 503 and err.headers.get("Retry-After") and words.startswith(
            "Refused: the server works on one config at a time")
        (refused if busy else other).append(time.monotonic())
    except OSError:
        other.append(time.monotonic())

threads = [threading.Thread(target=ask) for _ in range(20)]
for t in threads: t.start()
for t in threads: t.join()
print(len(served), len(refused), len(other), max(refused, default=0) < min(served, default=0))
PY
# expected:
#   3 17 0 True

docker exec <id> cat /sys/fs/cgroup/memory.events   # expected: oom_kill 0
docker inspect -f '{{.State.Status}} {{.State.OOMKilled}}' <id>   # expected: running false
```

Three are translated in turn; seventeen are told, in words, that the server
was busy and to send the request again -- each of them before the first
translation came back (the last `True`).  Measured in a container with an
instance's limits, 44 such bursts one after the other: the instance was at
185 MB of its 268 after the first and at 237 after the last, by when it had
stopped rising; the seventeen came back inside 0.05 seconds in 34 of the
bursts and inside 2.1 seconds in the others, which ran while the machine
was busy with other work.  The image before this, which reads every body
first: 266 MB after the first burst, at its limit after the second, and
killed in the fourth (`exited true`).

### 17. An answer nobody reads is let go [O]

The answer to the request of proof 15 is 16 MB (36 MB until OPNsense
wrote static routes, when each route of the text was listed as lost),
and an instance keeps a
request's turn until its answer has gone out.  A client that never reads
would keep both for as long as it kept its connection; so the turn was
taken back at the request's deadline -- and the answer stayed, and four
such answers, each sent just before the last one's deadline, ended an
instance.  At the deadline of a request (20 seconds from its arrival) an
answer that has not gone out is now abandoned: no more of it is sent, what
was held for it is let go, and the connection is closed.  By behaviour
(`<ip>` and `<key>` as in proof 14); it takes a minute and a half:

```bash
IP=<ip> KEY=<key> python3 - <<'PY'
import json, os, socket, time, urllib.request

N, GAP = int(os.environ.get("N", "4")), float(os.environ.get("GAP", "19.5"))
HOST, KEY = os.environ["IP"], os.environ["KEY"]

def plan(text, target):
    return json.dumps({"source": "cisco_iosxe_cli", "target": target, "raw_text": text}).encode()

text = "hostname T\n!\n" + "".join(f"vlan {v}\n name V{v}\n!\n" for v in range(2, 195)) + "".join(
    f"interface GigabitEthernet{i // 48 + 1}/0/{i % 48 + 1}\n switchport mode trunk\n"
    " switchport trunk allowed vlan all\n!\n" for i in range(256)) + "".join(
    f"interface Gi{i + 100}\n" for i in range(2244)) + "".join(
    f"ip route 10.{a >> 16}.{a >> 8 & 255}.{a & 255} 255.255.255.255 192.0.2.1\n"
    for a in range(1, 38001)) + "end\n"
body = plan(text, "opnsense")
head = (f"POST /api/v1/migration/plan HTTP/1.1\r\nHost: {HOST}:8000\r\nAuthorization: Bearer {KEY}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode()

unread = []
for _ in range(N):                      # N of the largest answers, never read,
    sock = socket.socket()              # each sent just before the last one's deadline
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
    sock.settimeout(60)
    sock.connect((HOST, 8000))
    sock.sendall(head + body)
    unread.append(sock)
    time.sleep(GAP)

def ask(path, data=None):
    req = urllib.request.Request(f"http://{HOST}:8000{path}", data=data, headers={
        "Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=60))

small = ask("/api/v1/migration/plan", plan("hostname A\n", "juniper_junos"))["status"]
alive = ask("/health")["status"] == "ok"

cut = []
for sock in unread:                     # read at last: part of an answer, and the end
    data = b""
    while True:
        try:
            piece = sock.recv(1 << 20)
        except OSError:                 # ended by the system, after what it had sent
            break
        if not piece:
            break
        data += piece
    top, _, rest = data.partition(b"\r\n\r\n")
    length = int([line.split(b":")[1] for line in top.split(b"\r\n") if line.lower().startswith(b"content-length")][0])
    cut.append(top.startswith(b"HTTP/1.1 200") and len(rest) < length)
print(alive, small, all(cut))
PY
# expected:
#   True completed True

docker exec <id> cat /sys/fs/cgroup/memory.events   # expected: oom_kill 0
docker inspect -f '{{.State.Status}} {{.State.OOMKilled}}' <id>   # expected: running false
```

(`N` and `GAP` can be set in the environment; the defaults are the proof.
The last `True`: each of the answers was cut short of the length it
declared.  A server's log has a line for every answer it abandons, with
byte counts; an instance keeps no log, so there is nothing to count
there.)  Measured in a container with an instance's limits and the text
of the budget's table, whose answer is 38 MB: the image before this was at
172, 215 and 254 MB of its 268 after the first three and was killed at the
fourth (`exited true`); with it, eight in a row left the instance at 186 MB
and forty at 198 in one run and 206 in another, alive.  A client that reads
is not cut: an answer has the
request's 20 seconds to be read in, and the largest there is, read at a
megabyte a second, is not read in that time -- which is the price of
this, and is said to operators in `SECURITY.md`.  The instance's part is
to stop sending and let the answer go; the connection itself is ended by
the system, which the image's entry point asks for on the socket it
listens on.

---

## Pre-launch gate

The demo does not go (or stay) live on faith:

- **All CI tests green**, and
- **Proofs 1–17 executed on the production host**, with their raw output
  committed to `VERIFY_RESULTS_<date>.md`,
- **re-run on every image-digest bump** — a new pin means a fresh full pass.

Freshness note: this file describes the verification **mechanism**; the live
`/whitepaper` reproducibility block describes the **exact bundle currently
running**. When they disagree, the live block is the fresher of the two —
and `make verify` is how you check it.
