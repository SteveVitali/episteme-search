"""FakeVoyage, the recording convention and the real-client rule (spec §11.4.5; REQ-E1-06; M0.8 AC 11)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from es.config.settings import Settings
from es.sources.ccnews.client import ClientDisabledError, client_from_settings
from es.vendors.factory import RealClientRefusedError, require_real_client
from es.vendors.voyage import (
    DIMENSION,
    MODEL,
    VoyageBadRequestError,
    VoyageRateLimitedError,
    VoyageServerError,
    VoyageTimeoutError,
    voyage_client,
)
from es.worker.queue import PermanentJobError, RetryableJobError, error_code
from tests.fakes.voyage import FakeVoyage, UnrecordedCallError, cosine, project, replay_key

ARGS: dict[str, Any] = {
    "model": MODEL,
    "input_type": "document",
    "output_dimension": DIMENSION,
    "output_dtype": "float",
}
SETTINGS = Settings("postgresql://es_owner@127.0.0.1/es", mode="production", ccnews_contact_url="https://x.example/c")


def test_projection_is_deterministic_and_overlap_raises_the_cosine() -> None:
    fake = FakeVoyage()
    a, b, c = fake.embed(["harbor ferry dock opens", "harbor ferry dock closes", "school board budget"], **ARGS).vectors
    assert len(a) == DIMENSION and a == project("harbor ferry dock opens")
    assert cosine(a, b) > cosine(a, c) and abs(cosine(a, a) - 1) < 1e-9
    assert FakeVoyage().embed(["harbor ferry dock opens"], **ARGS).vectors[0] == a


def test_usage_is_the_model_tokenizers_count_and_every_call_is_recorded_before_it_answers() -> None:
    fake = FakeVoyage()
    fake.fail_next("timeout")
    with pytest.raises(VoyageTimeoutError):
        fake.embed(["zqbody0000000001 first"], **ARGS)
    result = fake.embed(["one two three", "four"], **ARGS)
    assert result.total_tokens == sum(fake.tokenizer.counts(["one two three", "four"])) == sum(fake.token_counts[1:])
    assert fake.saw("zqbody0000000001") and [c.operation for c in fake.calls] == ["embed", "embed"]
    assert fake.embedded_texts == ["zqbody0000000001 first", "one two three", "four"]


def test_replay_is_strict_and_a_miss_fails_unrecorded_call() -> None:
    vector = tuple([0.0] * (DIMENSION - 1) + [1.0])
    fake = FakeVoyage(mode="replay", recordings={replay_key(MODEL, DIMENSION, "document", "known"): vector})
    assert fake.embed(["known"], **ARGS).vectors == (vector,)
    with pytest.raises(UnrecordedCallError) as miss:
        fake.embed(["unknown"], **ARGS)
    assert error_code(miss.value).endswith(":unrecorded-call") and isinstance(miss.value, PermanentJobError)


@pytest.mark.parametrize(
    ("fault", "error", "retryable"),
    [
        ("timeout", VoyageTimeoutError, True),
        ("429", VoyageRateLimitedError, True),
        ("5xx", VoyageServerError, True),
        ("400", VoyageBadRequestError, False),
    ],
)
def test_the_faults(fault: str, error: type[Exception], retryable: bool) -> None:
    fake = FakeVoyage()
    fake.fail_next(fault)
    with pytest.raises(error) as raised:
        fake.embed(["text"], **ARGS)
    assert isinstance(raised.value, RetryableJobError if retryable else PermanentJobError)
    assert fake.embed(["text"], **ARGS).vectors  # one fault, then answers
    with pytest.raises(ValueError, match="unknown faults"):
        fake.fail_next("teapot")


def test_rerank_scores_by_lexical_overlap_and_is_recorded() -> None:
    fake = FakeVoyage()
    assert fake.rerank("harbor ferry", ["the harbor ferry", "the harbor", "a school"], model="rerank-2.5-lite") == [
        1.0,
        0.5,
        0.0,
    ]
    assert fake.calls_to("rerank")[0].inputs["documents"][2] == "a school"


def test_a_real_client_in_a_test_fails() -> None:
    """``ES_MODE=test`` is set for the whole session (tests/conftest.py), so even production settings are refused."""
    with pytest.raises(RealClientRefusedError, match="ES_MODE=test"):
        require_real_client(SETTINGS, service="voyage", secret_file=None)
    with pytest.raises(RealClientRefusedError):
        voyage_client(SETTINGS)
    with pytest.raises(ClientDisabledError):
        client_from_settings(SETTINGS)


def test_the_rule_needs_both_a_production_mode_and_the_secret_file(tmp_path: Path) -> None:
    secret = tmp_path / "es-voyage"
    prod = {"ES_MODE": "production"}
    with pytest.raises(RealClientRefusedError, match="secret file"):
        require_real_client(SETTINGS, service="voyage", secret_file=secret, environ=prod)
    secret.write_text("not read")
    require_real_client(SETTINGS, service="voyage", secret_file=secret, environ=prod)
    for mode in ("test", "drill"):
        with pytest.raises(RealClientRefusedError):
            require_real_client(SETTINGS, service="voyage", secret_file=secret, environ={"ES_MODE": mode})
        with pytest.raises(RealClientRefusedError):
            require_real_client(
                Settings(SETTINGS.database_url, mode=mode), service="v", secret_file=secret, environ=prod
            )


def test_past_the_rule_the_real_voyage_client_is_not_built_in_this_build(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ES_MODE", "production")
    with pytest.raises(RealClientRefusedError, match=r"M1\.5"):
        voyage_client(SETTINGS)
