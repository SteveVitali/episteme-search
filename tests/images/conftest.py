"""Fixtures for the image tests (marker `image`): a db started from the built db image, and the built app image.

The `images` workflow and `make up` set the variables; without them these tests fail rather than skip, because
they run only when selected with `-m image`.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import psycopg
import pytest

from tests.support.netguard import require_loopback_dsn


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        pytest.fail(f"{name} is not set: the image tests run against a built image (make up; the images workflow)")
    return value


@pytest.fixture(scope="session")
def db_dsn() -> str:
    return require_loopback_dsn(_required("ES_TEST_DSN"))


# Named apart from the database harness's `db` (a migrated clone per test), which these tests never use.
@pytest.fixture
def image_db(db_dsn: str) -> Iterator[psycopg.Connection[tuple[object, ...]]]:
    with psycopg.connect(db_dsn, autocommit=True, connect_timeout=10) as conn:
        yield conn


@pytest.fixture(scope="session")
def app_image() -> str:
    return _required("ES_APP_IMAGE")
