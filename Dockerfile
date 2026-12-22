# syntax=docker/dockerfile:1
# The app image (spec Part 03 §3.1): one image per release serves migrate, api, worker and extract.
# It holds the product dependency set, es/ and config/ (the files es/config reads; §9.9 lists config/ among a
# release's contents); eval/, tests/ and ops/infra/ never enter it (spec §11.3, REQ-E1-02), and neither do the
# evaluation SDKs (no extras are installed). Base images are pinned by digest.

FROM ghcr.io/astral-sh/uv:0.12.6@sha256:88bc6eb1ccd4b82efd0e1b530caffabddf50dc2bf612e66c14ea25b8ee8a4d3d AS uv

FROM python:3.14-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock .python-version ./
# --locked: the lock must match pyproject.toml; --no-build: wheels only, every one hash-checked from uv.lock.
RUN uv sync --locked --no-build --no-dev --no-install-project

# The docs build (Part 08 §8.9; M4b.3): docs/site/, the OpenAPI document and CHANGELOG.md rendered at build time into
# one file the api serves; only that file enters the image, never docs/.
FROM python:3.14-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS site
COPY --from=deps /opt/venv /opt/venv
WORKDIR /src
COPY es/ /src/es/
COPY config/ /src/config/
COPY data/ /src/data/
COPY docs/site/ /src/docs/site/
COPY CHANGELOG.md /src/
RUN /opt/venv/bin/python -m es.console.site build --out /site/site.json

FROM python:3.14-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604
RUN groupadd --system --gid 10001 es && useradd --system --uid 10001 --gid es --no-create-home es
COPY --from=deps /opt/venv /opt/venv
WORKDIR /app
COPY es/ /app/es/
COPY config/ /app/config/
COPY data/ /app/data/
COPY legal/ /app/legal/
COPY --from=site /site/ /app/build/site/
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER es
# No CMD: each Compose service names its own command (compose.yaml, compose.prod.yaml).
