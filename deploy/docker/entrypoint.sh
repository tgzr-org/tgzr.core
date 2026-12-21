#!/bin/sh
# tgzr.orgs.org container entrypoint. Usage: <init ...|run ...|any tgzr.orgs.org command>
#
# - init: creates the org project in /org (see init_org).
# - First start: with no org project in /org and TGZR_ORG_NAME set, creates it
#   (init --organization "$TGZR_ORG_NAME" $TGZR_ORG_INIT_ARGS) and migrates.
# - Upgrade: when this image's tgzr.orgs.org version (/opt/tgzr-org-version)
#   differs from the org project's pin, re-pins it, re-locks the org's own
#   packages and migrates.
set -eu

cmd="${1:-run}"
BOOT=/opt/venv/bin/tgzr.orgs.org
IMAGE_VERSION="$(cat /opt/tgzr-org-version 2>/dev/null || true)"
ORG_PACKAGES="tgzr.orgs.org tgzr.orgs.connect tgzr.libs.nice tgzr.libs.package_management"
PENDING=/org/.tgzr/migrate-pending

# Creates /org/pyproject.toml (the org's packages pinned to this image's wheels,
# or to the index it was built from, at this image's version), .env, secrets/,
# data/. Local modules stay refused unless the caller passes
# --allow-local-modules (D22, D43). Always with the s3 extra, so BLOB_STORE=s3
# needs only settings (V3-D47).
init_org() {
  set -- ${IMAGE_VERSION:+--org-version "$IMAGE_VERSION"} --s3 "$@"
  if [ -d /opt/wheels ]; then
    "$BOOT" init /org --wheels-dir /opt/wheels "$@"
  else
    "$BOOT" init /org --org-index "$TGZR_ORG_INDEX" "$@"
  fi
}

if [ "$cmd" = "init" ]; then
  shift
  init_org "$@"
  exit 0
fi

if [ ! -f /org/pyproject.toml ]; then
  if [ -z "${TGZR_ORG_NAME:-}" ]; then
    echo "No org project in /org. Set TGZR_ORG_NAME to create one on the first start, or create it with:" >&2
    echo "  docker run --rm -it -v <volume>:/org <image> init --organization \"Name\"" >&2
    exit 2
  fi
  echo "No org project in /org: creating \"$TGZR_ORG_NAME\" (TGZR_ORG_NAME)."
  # TGZR_ORG_INIT_ARGS is split on spaces on purpose (e.g. "--admin-ui --db postgres").
  # shellcheck disable=SC2086
  init_org --organization "$TGZR_ORG_NAME" ${TGZR_ORG_INIT_ARGS:-}
  mkdir -p /org/.tgzr && touch "$PENDING"
fi

if [ -n "$IMAGE_VERSION" ]; then
  changed="$("$BOOT" pin-org-version /org "$IMAGE_VERSION")"
  if [ -n "$changed" ]; then
    echo "Upgrading the org to this image's tgzr.orgs.org: $changed"
    mkdir -p /org/.tgzr && touch "$PENDING"
    upgrade=""
    for p in $ORG_PACKAGES; do upgrade="$upgrade --upgrade-package $p"; done
    # shellcheck disable=SC2086
    uv lock --project /org --quiet $upgrade
  fi
fi

# Install exactly what the lockfile pins.
uv sync --project /org --quiet

# After a first init or an upgrade; the marker stays until migrate succeeds.
if [ -f "$PENDING" ]; then
  uv run --project /org --no-sync tgzr.orgs.org migrate
  rm -f "$PENDING"
fi

if [ "$cmd" = "run" ]; then
  shift || true
  exec uv run --project /org --no-sync tgzr.orgs.org run --host 0.0.0.0 --port "${TGZR_ORG_PORT:-8080}" "$@"
fi
exec uv run --project /org --no-sync tgzr.orgs.org "$@"
