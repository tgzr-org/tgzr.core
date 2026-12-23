# tgzr.orgs.org image: installs a released tgzr.orgs.org from the package
# index (spec: distributed as a Docker image). Published for every release as
# ghcr.io/tgzr-org/tgzr-org:<version> by .github/workflows/image.yml, and deployed
# on CapRover with `caprover deploy -i <image>` (docs/deployment.md). For
# unreleased code, see docker/Dockerfile.wheels.
#
# The org project (pyproject.toml, uv.lock, .env, secrets/, data/, the
# environment with installed modules) lives in the /org volume, so module
# installs and upgrades persist and stay pinned by the lockfile:
#
#   docker build -t tgzr.orgs.org [--build-arg TGZR_ORG_VERSION=0.300] deploy/
#   docker volume create acme-org
#   docker run -d -p 127.0.0.1:8080:8080 -v acme-org:/org -e TGZR_ORG_NAME="Acme" tgzr.orgs.org
#
# With TGZR_ORG_NAME set, the first start creates the org project (init, from
# this index, pinned to this image's version) and migrates it. Rebuilding with
# another version upgrades the org on the next start (docker/entrypoint.sh).
# TLS is terminated by a reverse proxy in front (docs/deployment.md).
FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.9.29 /uv /uvx /usr/local/bin/

# The index everything is installed from (the org's own packages and their
# dependencies), and the tgzr.orgs.org version (empty: the latest there).
ARG TGZR_ORG_INDEX=https://pi.public.tgzr.net/tgzr/beta
ARG TGZR_ORG_VERSION=

ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_CACHE_DIR=/org/.uv-cache \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TGZR_ORG_INDEX=${TGZR_ORG_INDEX}

# The index's list of tgzr.orgs.org files: when a new version is uploaded, this
# page changes and invalidates Docker's cache of the install below, so a
# rebuild without TGZR_ORG_VERSION gets the new latest.
ADD ${TGZR_ORG_INDEX}/+simple/tgzr-orgs-org/ /opt/tgzr-org-index.html
COPY docker/entrypoint.sh /usr/local/bin/tgzr-org-entrypoint

# Bootstrap environment used for 'init' and 'pin-org-version' (outside the
# /org project). /opt/tgzr-org-version is the version the org project follows.
RUN UV_CACHE_DIR=/tmp/uv-cache uv venv /opt/venv \
 && UV_CACHE_DIR=/tmp/uv-cache uv pip install --python /opt/venv/bin/python --index-url "$TGZR_ORG_INDEX" \
      "tgzr.orgs.org${TGZR_ORG_VERSION:+==$TGZR_ORG_VERSION}" \
 && /opt/venv/bin/python -c "import importlib.metadata as m; print(m.version('tgzr.orgs.org'))" > /opt/tgzr-org-version \
 && rm -rf /tmp/uv-cache \
 && chmod 0755 /usr/local/bin/tgzr-org-entrypoint \
 && useradd --create-home --uid 10001 org \
 && mkdir /org && chown org:org /org

USER org
WORKDIR /org
VOLUME ["/org"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s \
  CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health').status == 200 else 1)"
ENTRYPOINT ["tgzr-org-entrypoint"]
CMD ["run"]
