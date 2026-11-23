#!/usr/bin/env bash
# Build the tgzr.orgs.org image (spec D32): first the wheels of tgzr.orgs.org,
# tgzr.orgs.connect, tgzr.libs.nice and tgzr.libs.package_management, on the host where each checkout has its .git (hatch-vcs
# takes the versions from the tags), then the image, which installs them.
#
#   scripts/docker_build.sh [IMAGE]     (default: tgzr.orgs.org:latest)
#
# TGZR_PACKAGES_DIR: the folder of package checkouts (default: ..).
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE="${1:-${IMAGE:-tgzr.orgs.org:latest}}"
PACKAGES_DIR="$(realpath "${TGZR_PACKAGES_DIR:-..}")"
WHEELS=build/docker-wheels
rm -rf "$WHEELS" && mkdir -p "$WHEELS"
for pkg in tgzr.orgs.org tgzr.orgs.connect tgzr.libs.nice tgzr.libs.package_management; do
  uv build --quiet --wheel --out-dir "$WHEELS" "$PACKAGES_DIR/$pkg"
done
docker build -q -f docker/Dockerfile.wheels -t "$IMAGE" .
