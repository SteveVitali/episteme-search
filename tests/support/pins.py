"""Readers for the pins that live in exactly one file (spec §11.4.2: "read from that file so there is one pin")."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DB_DOCKERFILE = "docker/db/Dockerfile"
_FROM = re.compile(r"^FROM\s+(?P<image>\S+)", re.MULTILINE)
_DIGEST = re.compile(r"@(?P<digest>sha256:[0-9a-f]{64})$")


def from_images(dockerfile: Path) -> list[str]:
    """Every image a Dockerfile's FROM lines name, in order."""
    return [m.group("image") for m in _FROM.finditer(dockerfile.read_text(encoding="utf-8"))]


def db_base_image(root: Path = REPO_ROOT) -> str:
    """The db base image reference, ``name:tag@sha256:...``, from docker/db/Dockerfile's single FROM line."""
    images = from_images(root / DB_DOCKERFILE)
    if len(images) != 1:
        raise ValueError(f"{DB_DOCKERFILE} must have exactly one FROM line, found {len(images)}")
    return images[0]


def db_base_digest(root: Path = REPO_ROOT) -> str:
    match = _DIGEST.search(db_base_image(root))
    if not match:
        raise ValueError(f"{DB_DOCKERFILE} must pin its base image by sha256 digest")
    return match.group("digest")
