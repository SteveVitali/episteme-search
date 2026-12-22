"""The digest-reference rule `es-deploy` calls at its step 1 (Part 09 §9.9; REQ-D1-18; M4c.1 AC-3)."""

from __future__ import annotations

import pytest
from es_host.digest import ReferenceRefused, check_reference, pinned

REGISTRY = "us-central1-docker.pkg.dev/es-mock-project/es"
DIGEST = "sha256:" + "0123456789abcdef" * 4


@pytest.mark.parametrize("image", ["app", "db"])
def test_a_digest_in_the_projects_es_repository_is_accepted(image: str) -> None:
    ref = f"{REGISTRY}/{image}@{DIGEST}"
    assert check_reference(ref, REGISTRY) == ref
    assert pinned(REGISTRY, image, DIGEST) == ref


@pytest.mark.parametrize(
    ("reference", "rule"),
    [
        (f"{REGISTRY}/app:latest", "no digest"),
        (f"{REGISTRY}/app", "no digest"),
        (f"{REGISTRY}/app:v1@{DIGEST}", "tag beside"),
        (f"docker.io/library/app@{DIGEST}", "outside"),
        (f"ghcr.io/example/es/app@{DIGEST}", "outside"),
        (f"europe-west1-docker.pkg.dev/es-mock-project/es/app@{DIGEST}", "outside"),
        (f"us-central1-docker.pkg.dev/another-project/es/app@{DIGEST}", "outside"),
        (f"us-central1-docker.pkg.dev/es-mock-project/other/app@{DIGEST}", "outside"),
        (f"{REGISTRY}/nested/app@{DIGEST}", "outside"),
        (f"{REGISTRY}/app@sha256:{'0' * 63}", "malformed digest"),
        (f"{REGISTRY}/app@sha256:{'A' * 64}", "malformed digest"),
        (f"{REGISTRY}/app@sha512:{'0' * 128}", "malformed digest"),
        (f"{REGISTRY}/app@{DIGEST}\n", "malformed digest"),
        (f"{REGISTRY}/App@{DIGEST}", "malformed image"),
    ],
)
def test_a_tag_a_foreign_registry_another_repository_or_a_malformed_digest_is_refused(
    reference: str, rule: str
) -> None:
    with pytest.raises(ReferenceRefused, match=rule):
        check_reference(reference, REGISTRY)


def test_the_registry_itself_must_be_a_projects_es_repository() -> None:
    with pytest.raises(ReferenceRefused, match="es repository path"):
        check_reference(f"docker.io/library/app@{DIGEST}", "docker.io/library")
