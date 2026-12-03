"""`es/config` settings and the policy defaults file (spec Part 03 §3.2.4; §11.3; invariant I-8)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from es.config.policy import NEVER_SEEDED, POLICY_DEFAULTS, PolicyDefaultsError, load_policy_defaults
from es.config.settings import Settings, SettingsError
from tests.support.pins import REPO_ROOT

SPEC = (REPO_ROOT / "docs" / "episteme-search-spec.md").read_text(encoding="utf-8")


# ---- settings -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "dsn", ["postgresql://es_owner@db:5432/es", "host=127.0.0.1 port=55432 dbname=es user=es_owner"]
)
def test_the_database_url_is_read_from_the_environment(dsn: str) -> None:
    assert Settings.from_env({"ES_DATABASE_URL": dsn}).database_url == dsn


@pytest.mark.parametrize(
    ("environ", "message"),
    [
        ({}, "ES_DATABASE_URL is not set"),
        ({"ES_DATABASE_URL": "  "}, "ES_DATABASE_URL is not set"),
        ({"ES_DATABASE_URL": "postgresql://es_owner:hunter2@db/es"}, "carries a password"),
        ({"ES_DATABASE_URL": "host=db password=hunter2"}, "carries a password"),
        ({"ES_DATABASE_URL": "host=db port"}, "not a valid libpq DSN"),
    ],
)
def test_a_missing_or_secret_bearing_database_url_is_refused(environ: dict[str, str], message: str) -> None:
    with pytest.raises(SettingsError, match=message) as caught:
        Settings.from_env(environ)
    assert "hunter2" not in str(caught.value)


# ---- policy defaults ----------------------------------------------------------------------------------------------


def test_window_days_is_seeded_with_section_3_2_4s_value() -> None:
    section = SPEC.split("### 3.2.4 Policy defaults and volatile state", 1)[1].split("## 3.3", 1)[0]
    match = re.search(r"^\| `window_days` \| (\d+) \|", section, re.MULTILINE)
    assert match
    assert load_policy_defaults()["window_days"] == int(match.group(1))


def test_the_defaults_file_never_seeds_the_opt_out() -> None:
    assert {"voyage_training_opt_out_at"} == NEVER_SEEDED
    assert not NEVER_SEEDED & set(load_policy_defaults(POLICY_DEFAULTS))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('voyage_training_opt_out_at = "2026-12-01T00:00:00Z"\n', "never seeded"),
        ("[window]\ndays = 90\n", "is a table"),
        ('"Window-Days" = 90\n', "not a policy key"),
    ],
)
def test_the_loader_refuses_what_the_seed_may_not_write(tmp_path: Path, text: str, message: str) -> None:
    path = tmp_path / "policy_defaults.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(PolicyDefaultsError, match=message):
        load_policy_defaults(path)


def test_scalars_and_arrays_load(tmp_path: Path) -> None:
    path = tmp_path / "policy_defaults.toml"
    path.write_text('a = 1\nb = "x"\nc = [1, 2]\nd = false\n', encoding="utf-8")
    assert load_policy_defaults(path) == {"a": 1, "b": "x", "c": [1, 2], "d": False}
