# Netcanon

Multi-vendor network config translator with a verifiable cross-vendor audit.

Netcanon translates switch and router configurations between vendors —
Cisco, Juniper, Arista, Aruba, Dell, MikroTik and VyOS — through one
shared model, and says what it could not carry rather than dropping it
quietly.  Firewall platforms (Fortinet FortiGate, OPNsense) are
translated at the L2/L3 layer only; policy, NAT and VPN are out of
scope.

- **Try it without installing:** <https://demo.netcanon.net>
- **Project page:** <https://netcanon.net>
- **Source, documentation and issues:** <https://gitlab.com/netcanon/netcanon>

## This is a mirror

The image here is the project's own image, digest for digest, copied
from `registry.gitlab.com/netcanon/netcanon`.  Only that registry's copy
is signed (Sigstore cosign, keyless) and carries an SBOM attestation;
Docker Hub holds neither.  To verify what you run, pull from the signed
registry by digest: the `cosign verify` command is in the project's
security document, "Supply-Chain Integrity" —
<https://gitlab.com/netcanon/netcanon/-/blob/main/SECURITY.md>.

## Run it

See a translation without starting a server:

```bash
docker run --rm --entrypoint netcanon netcanon/netcanon:latest demo --pair cisco__junos
```

Start the web app on your own machine:

```bash
docker run --rm -p 8000:8000 -e NETCANON_ALLOW_INSECURE_BIND=1 netcanon/netcanon:latest
# -> http://127.0.0.1:8000        (UI)
# -> http://127.0.0.1:8000/docs   (API)
```

The container refuses to start on a public bind unless you set an API
key (`-e NETCANON_API_KEY=...`, which gates `/api/v1`) or opt out with
`-e NETCANON_ALLOW_INSECURE_BIND=1`, as above.  The opt-out is for a try
on your own machine.  The key does not cover the web UI, so anything
other hosts can reach needs a reverse proxy that authenticates the whole
site.  The full command — volumes for backups and data, and the key that
encrypts stored device credentials — is in the README's Install section:
<https://gitlab.com/netcanon/netcanon#install>.

## Tags

- `latest` — the stable release with the highest version; a later fix
  to an older line does not move it
- `X.Y` — the highest release of that minor line
- `X.Y.Z` — one release; a pre-release (`X.Y.Z-rcN`) has its own tag
  and moves neither of the others

The image is built for linux/amd64 only.

## Licence

MIT — <https://gitlab.com/netcanon/netcanon/-/blob/main/LICENSE>.
Security issues: see the security document above, "Reporting a
Vulnerability".
