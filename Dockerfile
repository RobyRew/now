# syntax=docker/dockerfile:1.10
# ─────────────────────────────────────────────────────────────────────────────
# Website — Node 26 builds the static Astro pages (type check included). The
# output is the same for every platform, so it is built once, on the builder's.
# ─────────────────────────────────────────────────────────────────────────────
FROM --platform=$BUILDPLATFORM node:26-alpine AS site
WORKDIR /site

COPY site/package.json site/package-lock.json ./
# --ignore-scripts: nothing here needs an install script, and with scripts npm
# "prepares" the git dependencies @robyrew/ui and @robyrew/web-config.
RUN npm ci --ignore-scripts --no-audit --no-fund

COPY site/ ./
RUN npm run build

# ─────────────────────────────────────────────────────────────────────────────
# Runtime — Python 3.15 on Debian trixie, one uvicorn worker, non-root.
# ─────────────────────────────────────────────────────────────────────────────
FROM python:3.15-slim-trixie AS runtime
WORKDIR /app

# XDG_CACHE_HOME: SpotAPI keeps its persisted-query hash cache there, and the app user has no home directory.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data \
    STATIC_DIR=/app/site/dist \
    PORT=8080 \
    XDG_CACHE_HOME=/data/cache

RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

# Every package pinned with its hashes; wheels only (all of them ship one for
# CPython 3.15 on amd64 and arm64), so nothing is compiled here.
COPY requirements.txt ./
RUN pip install --require-hashes --only-binary=:all: --no-deps -r requirements.txt

COPY now/ ./now/
COPY --from=site /site/dist ./site/dist

# `docker exec -it now now add`
RUN printf '#!/bin/sh\nexec python -m now "$@"\n' > /usr/local/bin/now && chmod 755 /usr/local/bin/now

# The accounts live here. Without a volume of your own (-v now-data:/data) Docker
# makes an unnamed one, which is lost when the container is removed.
RUN mkdir -p /data && chown app:app /data
VOLUME /data

USER app
EXPOSE 8080

# No healthcheck in the image: on a small server, exec probes that got killed
# leaked pids and kernel memory (2026-09). GET /healthz answers "ok".
HEALTHCHECK NONE

CMD ["now"]
