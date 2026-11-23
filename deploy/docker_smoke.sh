#!/usr/bin/env bash
# Build the image and check init -> install -> migrate -> run -> /health in a
# fresh volume.
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE="${IMAGE:-tgzr.orgs.org:smoke}"
VOL="tgzr-smoke-$$"
NAME="tgzr-smoke-$$"
PORT="${PORT:-18080}"
PACKAGES_DIR="$(realpath "${TGZR_PACKAGES_DIR:-..}")"   # the folder of package checkouts (D42)
# Under $HOME, not /tmp: Docker Desktop only shares some host paths.
mkdir -p "${XDG_CACHE_HOME:-$HOME/.cache}"
MODULE_WHEELS="$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/tgzr-smoke.XXXXXX")"
cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true; docker volume rm "$VOL" >/dev/null 2>&1 || true
  rm -rf "$MODULE_WHEELS"
}
trap cleanup EXIT

./scripts/docker_build.sh "$IMAGE"

# The first-party modules are sibling repos (D41). The smoke test installs
# tgzr.orgs.modules.directory from a wheel built here, mounted read-only on every run
# (the org project keeps the path source).
uv build --quiet --wheel --out-dir "$MODULE_WHEELS" "$PACKAGES_DIR/tgzr.orgs.modules.directory"
WHEEL="$(basename "$(ls "$MODULE_WHEELS"/tgzr_orgs_modules_directory-*.whl)")"
MOUNT=(-v "$MODULE_WHEELS:/wheels:ro")

docker volume create "$VOL" >/dev/null
docker run --rm -v "$VOL:/org" "$IMAGE" init --organization "Smoke Test" --allow-local-modules
docker run --rm -v "$VOL:/org" "${MOUNT[@]}" "$IMAGE" modules install "/wheels/$WHEEL"
docker run --rm -v "$VOL:/org" "${MOUNT[@]}" "$IMAGE" migrate
docker run -d --name "$NAME" -p "127.0.0.1:$PORT:8080" -v "$VOL:/org" "${MOUNT[@]}" \
  -e TGZR_ORG_ADMIN_EMAIL=smoke-admin@example.com "$IMAGE" run >/dev/null
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fsS "http://127.0.0.1:$PORT/health" || { echo "--- container logs ---"; docker logs "$NAME" 2>&1 | tail -40; exit 1; }; echo
curl -fsS "http://127.0.0.1:$PORT/info" | python3 -c "import json,sys; i=json.load(sys.stdin); print('modules:', [(m['namespace'], m['version']) for m in i['modules']], 'org', i['version']); assert 'directory' in [m['namespace'] for m in i['modules']]"
# The bootstrap admin (D52) is invited at start.
docker exec "$NAME" tgzr-org-entrypoint members list | tee /dev/stderr | grep -q "invited   smoke-admin@example.com"
docker run --rm -v "$VOL:/org" "${MOUNT[@]}" "$IMAGE" backup
echo "docker smoke test OK"
