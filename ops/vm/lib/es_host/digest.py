"""The digest-reference rule (Part 09 §9.9, `es-deploy` step 1; REQ-D1-18): an image reference is accepted only
as a digest in the project's ``es`` repository.

``es-deploy`` (M4c.4b) calls ``check_reference`` on the ``app`` and ``db`` references before it pulls anything; a
refusal stops the release at step 1. A reference is ``<region>-docker.pkg.dev/<project>/es/<image>@sha256:<64 hex>``,
where the prefix is exactly the registry the caller names. Refused: a tag (alone, or beside a digest), another
registry, another project or repository, a nested image path and a malformed digest.
"""

from __future__ import annotations

import re

__all__ = ["ReferenceRefused", "check_reference", "pinned"]

_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_IMAGE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
_REGISTRY = re.compile(r"[a-z0-9-]+-docker\.pkg\.dev/[a-z][a-z0-9-]{4,28}[a-z0-9]/es")


class ReferenceRefused(ValueError):
    """The reference is not a digest in the project's ``es`` repository; the message says which rule failed."""


def check_reference(reference: str, registry: str) -> str:
    """Return ``reference`` if it is ``<registry>/<image>@sha256:<64 lowercase hex>``; raise ``ReferenceRefused``."""
    if not _REGISTRY.fullmatch(registry):
        raise ReferenceRefused(f"{registry!r} is not a project's es repository path")
    name, at, digest = reference.partition("@")
    if not at:
        raise ReferenceRefused("no digest: a tag or a bare name is refused")
    if not _DIGEST.fullmatch(digest):
        raise ReferenceRefused("malformed digest: sha256 and 64 lowercase hex characters")
    path, slash, image = name.rpartition("/")
    if ":" in image:
        raise ReferenceRefused("a tag beside the digest is refused")
    if path != registry:
        raise ReferenceRefused("outside the project's es repository")
    if not slash or not _IMAGE.fullmatch(image):
        raise ReferenceRefused("malformed image name")
    return reference


def pinned(registry: str, image: str, digest: str) -> str:
    """The checked reference of ``image`` at ``digest`` (es-deploy's arguments are digests: §9.9 step 3)."""
    return check_reference(f"{registry}/{image}@{digest}", registry)
