"""§11.5.1 on every registered endpoint: the header, envelope, fuzz and preflight tests (spec Part 01 §1.3.1, §1.4.2,
§1.5.3, §1.6; REQ-B1-09, REQ-B1-12, REQ-B1-13). They iterate the production registry, so every endpoint a later ticket
registers inherits them. Moved here from M1.1a's ``tests/unit/test_api_endpoints.py``; since M1.6b each call carries the
entry's required parameters (``valid_params``) and runs over a test database (``db_app``: EP-01 and EP-07 read it).
"""

from __future__ import annotations

from typing import Any

import jsonschema
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from es.api.envelope import envelope_violations
from es.api.registry import EndpointEntry
from es.shell.leaks import CREDENTIAL_PARAMS
from tests.support.api import (
    assert_problem,
    client,
    data_headers_hold,
    db_app,
    registered,
    rest_registered,
    url,
    valid_body,
    valid_params,
)
from tests.support.database import Database


@pytest.mark.parametrize("entry", rest_registered(), ids=lambda e: e.ep_id)
def test_headers_per_registered_endpoint(entry: EndpointEntry, db: Database) -> None:
    response = client(db_app(db.dsn)).request(
        entry.method, url(entry), params=valid_params(entry), json=valid_body(entry)
    )
    assert response.status_code == entry.success_status
    data_headers_hold(entry, response.headers)


@pytest.mark.parametrize("entry", [e for e in rest_registered() if e.response_model], ids=lambda e: e.ep_id)
def test_envelope_schema_per_registered_endpoint(entry: EndpointEntry, db: Database) -> None:
    body = (
        client(db_app(db.dsn))
        .request(entry.method, url(entry), params=valid_params(entry), json=valid_body(entry))
        .json()
    )
    assert entry.response_model is not None
    jsonschema.Draft202012Validator(entry.response_model.model_json_schema(mode="serialization")).validate(body)
    entry.response_model.model_validate(body)
    assert envelope_violations(entry.envelope, entry.carries_documents, body) == []


# A credential-named parameter (``key``, ``token``, ...) is step 2's leak refusal, not step 8's invalid-request: the
# leak suite (tests/db/test_leaks.py, tests/contract/test_shell_refusals.py) owns it, so the fuzz leaves them out.
_NAMES = st.text(st.characters(codec="ascii", categories=["L", "N"]), min_size=1, max_size=12).filter(
    lambda name: name.lower() not in CREDENTIAL_PARAMS
)
_VALUES = st.text(st.characters(codec="utf-8", exclude_categories=["Cs"]), max_size=40)


@pytest.mark.parametrize("entry", rest_registered(), ids=lambda e: e.ep_id)
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.tuples(_NAMES, _VALUES), max_size=6))
def test_fuzzed_parameters_per_registered_endpoint(
    entry: EndpointEntry, db: Database, params: list[tuple[str, Any]]
) -> None:
    params = [*valid_params(entry).items(), *params]  # an entry's required parameters, then the fuzz
    response = client(db_app(db.dsn)).request(entry.method, url(entry), params=params, json=valid_body(entry))
    query = entry.request_model.model_fields.get("query")
    declared = set(getattr(query.annotation, "model_fields", {})) if query is not None else set()
    if response.status_code == entry.success_status:
        assert {name for name, _ in params} <= declared
        return
    body = assert_problem(response, "invalid-request")
    listed = {p["name"] for p in body["invalid_params"]}
    assert {name for name, _ in params} - declared <= listed  # every unknown parameter is named
    assert listed <= {name for name, _ in params} | declared


@pytest.mark.parametrize("entry", registered(), ids=lambda e: e.ep_id)
def test_a_preflight_gets_no_cors_headers(entry: EndpointEntry) -> None:
    response = client().options(
        url(entry), headers={"Origin": "https://evil.example", "Access-Control-Request-Method": entry.method}
    )
    assert "access-control-allow-origin" not in response.headers
    assert_problem(response, "method-not-allowed")
    assert entry.method in response.headers["allow"]
