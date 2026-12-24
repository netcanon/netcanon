#!/usr/bin/env bash
#
# Regenerate ``requirements.lock`` -- the hash-pinned dependency manifest for
# the shipped Docker image (audit e5b77d7 finding #5: "no pinned/hash-locked
# dependency manifest for shipped artifacts").
#
# The lock is resolved with uv for the deploy platform, which uv can target
# without running on it: CPython <minor> on linux/amd64, with the glibc of the
# Debian release the base image is built on.  Both are read from BASE below,
# the digest-pinned base image of the Dockerfile's FROM lines (a test holds the
# two equal), so a base bump moves the lock's target with it.  A lock resolved
# for another OS/Python would carry the wrong wheels and break
# ``pip --require-hashes`` in the Dockerfile.
#
# The source is ``requirements.in``: pyproject's [project.dependencies],
# verbatim and in order.  ``tests/unit/test_requirements_lock.py`` holds the
# two equal, and this script refuses to lock a stale one.  The lock's header is
# uv's own and names the command, which is how Renovate's pip-compile manager
# re-runs it.
#
# The PyPI sdist/wheel deliberately does NOT use this lock: that artifact is a
# *library*, and a library must keep pyproject's version *ranges* so downstream
# resolvers can co-install it.  The lock constrains the *application* (the
# container), which is the thing finding #5 is about.
#
# Run it from a POSIX shell with uv and python3 on PATH (Linux / macOS / WSL):
#   tools/gen_requirements_lock.sh
# then commit the regenerated requirements.lock (and requirements.in, if
# pyproject's dependencies changed: update it first, by hand).  uv reads
# package metadata and hashes from PyPI and installs nothing, and --no-build
# runs no package's code: a dependency that publishes no wheel to read
# metadata from stops the script instead of being built.
set -euo pipefail

# Keep this digest in lock-step with the FROM lines in Dockerfile.
BASE="python:3.14.7-slim-bookworm@sha256:9ab8d9c8514b44f90cf0029dd42fdd7e9e211e639c8b995304cc04568dee900f"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

tag="${BASE#python:}"
tag="${tag%%@*}"           # 3.14.7-slim-bookworm
version="${tag%%-*}"       # 3.14.7
python="${version%.*}"     # 3.14
case "$tag" in
  *-bookworm) glibc="2_36" ;;
  *)
    echo "gen_requirements_lock: no glibc known for the Debian release of $tag; add it here" >&2
    exit 1
    ;;
esac

# requirements.in must be pyproject's dependencies, verbatim and in order.
python3 - pyproject.toml requirements.in <<'PY'
import sys
import tomllib

deps = tomllib.load(open(sys.argv[1], "rb"))["project"]["dependencies"]
lines = [ln.strip() for ln in open(sys.argv[2], encoding="utf-8") if ln.strip() and not ln.lstrip().startswith("#")]
if lines != deps:
    sys.exit("gen_requirements_lock: requirements.in is not pyproject's [project.dependencies]; update it first")
PY

# The user's own uv configuration is not read (UV_NO_CONFIG).  Options given
# through the environment (UV_NO_CONFIG, UV_CACHE_DIR) stay out of the header,
# so it names nothing of the machine that ran it.
UV_NO_CONFIG=1 uv pip compile --quiet --no-build --generate-hashes \
  --python-version "$python" --python-platform "x86_64-manylinux_$glibc" \
  --output-file requirements.lock requirements.in

echo "wrote $ROOT/requirements.lock (CPython $python, x86_64-manylinux_$glibc)"
