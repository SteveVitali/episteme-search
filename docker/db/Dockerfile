# syntax=docker/dockerfile:1
# The db image (spec Part 03 §3.1). This FROM line is the one pin of the base digest: every test, workflow or
# fixture that needs the db base image reads it from here (spec §11.4.2; tests/support/pins.py).
# Build from the repository root: docker build -f docker/db/Dockerfile .
FROM pgvector/pgvector:0.8.7-pg18-trixie@sha256:ab49524d18df7200b74ac9a475e1db6297fc1eb57da4c214c63d10ecc4b754fa

COPY ops/postgresql.conf /etc/postgresql/postgresql.conf

CMD ["postgres", "-c", "config_file=/etc/postgresql/postgresql.conf"]
