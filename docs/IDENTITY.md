# Netcanon — Brand & Identity

Source-of-truth for project identity surfaces (taglines, descriptions,
GitHub Topics, logo direction).  When something below changes, update
both this doc and the place it gets surfaced (PyPI metadata, README
header, GitHub repo settings).

This is the deliverable from Phase 2 of
[`docs/RELEASE_PLAN.md`](RELEASE_PLAN.md).

---

## Tagline

> **Multi-vendor network config translator with a verifiable cross-vendor audit.**

Used in:

- [`pyproject.toml`](../pyproject.toml) `description` field (PyPI listing)
- [`README.md`](../README.md) header (above-the-fold)
- GitHub repo About section (extended form below)
- Docker Hub short description (the tagline itself: Docker Hub takes
  100 bytes, too few for the extended form).  The release leg sets it,
  and the overview from [`docker-hub-overview.md`](docker-hub-overview.md),
  at each stable release (`tools/dockerhub_overview.py`); a change to
  either reaches Docker Hub at the next one

The tagline captures action (translate) + scope (multi-vendor) +
differentiator (verifiable audit).  Honesty about the differentiator
is what carries the matrix-honesty discipline into the marketing
surface.

That is the **catalogue** tagline, for listings that describe the
package.  The landing page and its social card use a **display**
tagline written for a visitor rather than a catalogue:

> **netcanon — translate network configs between vendors, with every loss declared**

Used in [`site/index.html`](../site/index.html) (`<title>`,
`og:title`).  The two are kept apart on purpose; a change to either is
made here first.

---

## GitHub repo description (extended)

```
Multi-vendor switch & router config translator — Cisco / Juniper / Arista / Aruba / Dell / MikroTik / VyOS. Cross-mesh audit catches silent translation errors before they ship. Firewall platforms (Fortinet FortiGate, OPNsense) are supported at the L2/L3 layer only — policy, NAT and VPN are out of scope.
```

(Fits comfortably under GitHub's 350-char limit.  Names the vendor
families explicitly so the repo lands in vendor-specific search
results.)

**To set:** GitHub → Repo Settings → "About" → Description.

**Website** (the About section's link): `https://netcanon.net`, the
landing page.  It links the demo above the fold; the demo links back
only in its footer, so the landing page is the better first stop.

---

## GitHub Topics

To set on the repo (the list below; GitHub allows up to 20):

```
network-automation
network-configuration
cisco
juniper
fortinet
aruba
arista
dell
mikrotik
opnsense
vyos
nxos
iosxr
aoscx
vendor-translation
config-migration
python
fastapi
```

These mirror the `keywords` field in [`pyproject.toml`](../pyproject.toml).
When a new vendor codec ships, add its topic here AND in
`pyproject.toml`.

**To set:** GitHub → Repo page → "About" gear icon → "Topics" field.

---

## Logo design brief

### Brand essence

Netcanon is a multi-vendor network config translator built on a
canonical-intermediate-language architecture and a matrix-honesty
discipline.  The differentiator is verifiable accuracy: every field's
translation is declared as supported, lossy, or unsupported with a
cited reason, and a cross-mesh audit catches silent errors.

### Audience

Network engineers — skeptical of automation, value clarity over
flash, familiar with vendor logos like Cisco / Juniper / Aruba.  The
visual register should match other operator tools (Wireshark, NAPALM,
Batfish) — clean, geometric, no ornamentation.

### Concept directions

**A. Mosaic cell (recommended).**  3×3 or 4×4 grid of squares with
one square highlighted in an accent color.  Reads as "every cell
tested" + visualises the cross-mesh audit.  Geometric,
brand-defensible, scales to favicon size.

**B. N letterform.**  Capital "N" with the diagonal stroke styled as
a translation arrow (chevron, dashed line, or "→" motif).  Compact
and favicon-friendly.

**C. Network constellation.**  Multiple nodes (one per vendor family)
connected by lines.  Storytelling-heavy; doesn't scale well below
~64×64.

### Visual constraints

- **Color.**  Operator-tool aesthetic: deep slate (`#1e2a35`) or dark
  teal (`#0f3a3a`) primary.  Single warm accent (`#f59e0b` amber or
  `#d97706` rust).  No gradients.
- **Typography.**  Geometric sans for the wordmark — Inter, JetBrains
  Mono, or Fira Code.  Uppercase "NETCANON" gives the right weight.
- **Simplicity.**  Must work as a 16×16 favicon.  Single-color
  (monochrome) variant must be legible.
- **No clichés.**  No globes, no padlocks, no swooshes, no lightning
  bolts, no ".io"-style abstract shapes.

### Deliverables (when commissioned)

- SVG primary logo (wordmark + icon)
- SVG icon-only mark (favicon / repo avatar / social cards)
- PNG raster exports at 16 / 32 / 64 / 128 / 256 / 512 px
- Color + monochrome variants
- Hex color codes documented here once finalised

### Status

**Not yet commissioned.**  This brief is the design spec for whoever
commissions the work — operator self-design, designer-for-hire, or
AI-generated.

A starter Midjourney prompt for Direction A:

> *"minimalist 4×4 grid mosaic logo, one cell highlighted in amber,
> dark slate background, geometric, vector, network engineering
> aesthetic, no gradients, flat"*

---

## Distribution surfaces

The project ships through the channels below.  Update this section if
a new distribution path is added (or any of the URLs change):

| Channel | URL / namespace | Provenance |
|---|---|---|
| GHCR (signed; releases up to 0.7.7) | `ghcr.io/netcanon/netcanon` | cosign keyless signature + syft SBOM attestation, GitHub OIDC |
| Docker Hub (mirror) | `docker.io/netcanon/netcanon` | Same image bytes, a copy of the signed GitLab.com registry's digest (up to 0.7.7, of GHCR's); no signature / attestation there.  Its short description and overview are set from this repository at each release of the GitLab.com leg that moves `latest` (`dockerhub-overview`) |
| PyPI | `pip install netcanon` | Trusted Publishing via OIDC; no long-lived API token |
| GitLab.com registry (signed; 0.8.0 and later) | `registry.gitlab.com/netcanon/netcanon`; release files in that project's generic package registry | Built and signed there (`.gitlab-ci.yml`, on a dedicated project runner): cosign keyless under GitLab.com OIDC + syft SBOM attestation; publishes to the same PyPI project; no MSI until there is a Windows release runner |
| GitLab.com registry, `third-party/` (not ours) | `registry.gitlab.com/netcanon/netcanon/third-party/docker-socket-proxy`, `registry.gitlab.com/netcanon/netcanon/third-party/caddy` | Copies of the linux/amd64 images the demo stack runs, made digest for digest from upstream by the `demo-bundle` job at a demo tag and read back against that digest; not signed by this project; the signed demo bundle pins each by its digest, which is the upstream image's |

The GitLab.com group `netcanon` is the project's own, as the names
above are.  Releases are published from there alone, while that
project's `RELEASE_LEG` variable is `on`; GitHub holds a mirror of the
repository and publishes nothing.

All distribution surfaces share the `netcanon` name (GHCR org,
Docker Hub user, GitHub org, GitLab.com group, PyPI project).  Easy mnemonic for
operators.

## Front doors

Where a visitor first meets the project.  Each links the others:

| Surface | URL | Served from |
|---|---|---|
| Landing page | `https://netcanon.net` | [`site/`](../site/), served by GitLab Pages from the GitLab.com project [`netcanon/site`](https://gitlab.com/netcanon/site), which holds a copy of it.  The GitLab.com product pipeline checks the page at a tag (its `site-check` job) and deploys nothing |
| Live demo | `https://demo.netcanon.net` | [`frontend/`](../frontend/) and [`demo/warden/`](../demo/warden/), shipped in a demo bundle (the `demo-bundle` job of `.gitlab-ci.yml`); a change reaches it at the next demo deploy |
| Source | `https://gitlab.com/netcanon/netcanon` | this repository; About text and topics as above |
| Mirror | `https://github.com/netcanon/netcanon` | a read-only copy of this repository, from which nothing is published; issues and merge requests are on GitLab.com |

## See also

- [`docs/COMPARISON.md`](COMPARISON.md) — positioning vs adjacent
  tools (Batfish, Capirca, NAPALM, etc.)
- [`docs/CAPABILITIES.md`](CAPABILITIES.md) — operator-facing
  capabilities and Tier-3 boundary
- [`docs/RELEASE_PLAN.md`](RELEASE_PLAN.md) — Phase 2 of which this
  doc is the deliverable
- [`README.md`](../README.md) — where the tagline lands
- [`../SECURITY.md`](../SECURITY.md) — supply-chain integrity story
  for the GHCR-vs-Docker-Hub distinction
