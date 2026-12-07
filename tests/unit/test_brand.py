"""The deployment's public names (OSS.1; spec §1.2.1, §1.7, Appendix D.2): ``config/brand.toml``, its one reader, and
the builders that take them (the OpenAPI document, the problem renderer, the deprecation headers, the application)."""

from __future__ import annotations

import re
import tomllib
from dataclasses import fields, replace
from pathlib import Path

import pytest

from es.api.app import create_app
from es.api.openapi import SERVER_URL
from es.api.problems import PROBLEM_TYPE_PREFIX, ProblemError, render_problem
from es.api.versioning import VERSIONS_URL, deprecation_headers, negotiate
from es.clock import FakeClock
from es.config.brand import BRAND, BRAND_FILE, Brand, BrandConfigError, load_brand, parse_brand
from tests.support.api import FIXTURE_VERSIONS, NOW, client
from tests.support.pins import REPO_ROOT

# A brand of other values: every builder must follow it, so a public name hard-coded again fails here.
OTHER = Brand(
    public_base_url="https://api.other.test",
    registrable_domain="other.test",
    api_title="Other search",
    api_description="Another deployment of the API.",
    problem_type_base="https://other.test/errors/",
)
_, N_1, _ = FIXTURE_VERSIONS


def _write(tmp_path: Path, data: dict[str, str]) -> Path:
    path = tmp_path / "brand.toml"
    path.write_text("".join(f'{k} = "{v}"\n' for k, v in data.items()), encoding="utf-8")
    return path


def _committed() -> dict[str, str]:
    return tomllib.loads(BRAND_FILE.read_text(encoding="utf-8"))


def test_the_committed_file_loads_and_the_module_names_are_bound_to_it() -> None:
    brand = load_brand()
    assert brand == BRAND
    assert set(_committed()) == {f.name for f in fields(Brand)}
    assert brand.public_base_url == SERVER_URL
    assert brand.problem_type_base == PROBLEM_TYPE_PREFIX
    assert VERSIONS_URL == brand.public_base_url + "/v1/versions" == brand.versions_url


def test_the_host_and_the_problem_base_are_the_spec_s_reserved_strings() -> None:
    """Appendix D.2's "Product and hosts" row reserves both; the file may not drift from the spec."""
    spec = (REPO_ROOT / "docs" / "episteme-search-spec.md").read_text(encoding="utf-8")
    rows = [line for line in spec.splitlines() if line.startswith("| Product and hosts |")]
    assert len(rows) == 1
    reserved = re.findall(r"`([^`]+)`", rows[0])
    host = BRAND.public_base_url.removeprefix("https://")
    assert host in reserved
    assert BRAND.problem_type_base in reserved
    assert host == BRAND.registrable_domain or host.endswith("." + BRAND.registrable_domain)


def test_a_valid_file_loads(tmp_path: Path) -> None:
    data = {f.name: getattr(OTHER, f.name) for f in fields(Brand)}
    assert load_brand(_write(tmp_path, data)) == OTHER


@pytest.mark.parametrize("key", [f.name for f in fields(Brand)])
def test_a_missing_key_is_refused_by_name(tmp_path: Path, key: str) -> None:
    data = {k: v for k, v in _committed().items() if k != key}
    with pytest.raises(BrandConfigError, match=rf"brand\.{key} is missing"):
        load_brand(_write(tmp_path, data))


def test_an_unknown_key_is_refused(tmp_path: Path) -> None:
    with pytest.raises(BrandConfigError, match=r"brand\.cors_origin is not a known key"):
        parse_brand({**_committed(), "cors_origin": "https://x.test"})


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("public_base_url", "http://api.other.test"),
        ("public_base_url", "api.other.test"),
        ("problem_type_base", "http://other.test/errors/"),
        ("problem_type_base", "ftp://other.test/errors/"),
    ],
)
def test_a_url_that_is_not_https_is_refused(key: str, value: str) -> None:
    with pytest.raises(BrandConfigError, match=rf"brand\.{key} is an https:// URL"):
        replace(OTHER, **{key: value})


def test_a_problem_base_without_its_trailing_slash_is_refused() -> None:
    with pytest.raises(BrandConfigError, match=r"brand\.problem_type_base ends with '/'"):
        replace(OTHER, problem_type_base="https://other.test/errors")


@pytest.mark.parametrize("value", ["https://api.other.test/", "https://api.other.test/v1"])
def test_the_base_url_is_an_origin(value: str) -> None:
    with pytest.raises(BrandConfigError, match="origin without a path"):
        replace(OTHER, public_base_url=value)


@pytest.mark.parametrize("value", ["https://other.test", "Other.test", "localhost", "other.test:443"])
def test_the_registrable_domain_is_a_bare_lower_case_name(value: str) -> None:
    with pytest.raises(BrandConfigError, match="registrable_domain"):
        replace(OTHER, registrable_domain=value)


@pytest.mark.parametrize("key", ["api_title", "api_description"])
def test_an_empty_name_is_refused(key: str) -> None:
    with pytest.raises(BrandConfigError, match=rf"brand\.{key} is a non-empty string"):
        replace(OTHER, **{key: " "})


def test_a_malformed_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "brand.toml"
    path.write_text("public_base_url = ", encoding="utf-8")
    with pytest.raises(BrandConfigError, match=r"brand\.toml"):
        load_brand(path)


def test_the_problem_renderer_follows_the_brand() -> None:
    error = ProblemError("not-found", "Nothing here.")
    body = render_problem(error, instance="/v1/x", request_id="0" * 32, api_version="2026-11-20", brand=OTHER)
    assert body["type"] == "https://other.test/errors/not-found"


def test_the_deprecation_link_follows_the_brand() -> None:
    assert deprecation_headers(N_1, OTHER)["Link"].startswith("<https://api.other.test/v1/versions>;")
    resolution = negotiate(N_1.version, FIXTURE_VERSIONS, NOW.date(), OTHER)
    assert resolution.headers["Link"].startswith("<https://api.other.test/v1/versions>;")


def test_the_application_follows_the_brand_end_to_end() -> None:
    app = create_app(clock=FakeClock(NOW), versions=FIXTURE_VERSIONS, brand=OTHER)
    assert app.title == "Other search"
    doc = app.openapi()
    assert doc["servers"] == [{"url": "https://api.other.test"}]
    assert doc["info"]["title"] == "Other search"
    assert doc["info"]["description"] == "Another deployment of the API."
    with client(app) as c:
        missing = c.get("/v1/no-such-path")
        assert missing.json()["type"] == "https://other.test/errors/not-found"
        outside = c.get("/no-such-path")  # a routing refusal outside /v1 (the HTTPException handler)
        assert outside.json()["type"] == "https://other.test/errors/not-found"
        deprecated = c.get("/v1/versions", headers={"Episteme-Api-Version": N_1.version})
        assert deprecated.headers["link"].startswith("<https://api.other.test/v1/versions>;")


def test_the_default_application_serves_the_committed_brand() -> None:
    app = create_app(clock=FakeClock(NOW), versions=FIXTURE_VERSIONS)
    assert app.title == BRAND.api_title
    assert app.openapi()["servers"] == [{"url": BRAND.public_base_url}]
