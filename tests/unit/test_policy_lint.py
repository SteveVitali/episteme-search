"""The ``policy-writer`` and ``blurb-default`` lint rows (``tests/lint/policy.py``; spec §11.5.3; REQ-E1-17,
REQ-B1-16; M1.3 AC-6): a planted writer of ``policy_config`` outside the audited path, the seed and ``es-restore``
fails; the shipped default must keep the blurb switch off."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tests.lint import harness
from tests.lint.policy import POLICY_WRITERS, check_blurb_default, check_policy_writer
from tests.support.pins import REPO_ROOT


def _plant(root: Path, rel: str, body: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return root


def test_both_rows_are_rules_of_the_harness_and_the_tree_is_clean() -> None:
    assert {"policy-writer", "blurb-default"} <= {r.id for r in harness.RULES}
    assert check_policy_writer(REPO_ROOT) == [] and check_blurb_default(REPO_ROOT) == []


@pytest.mark.parametrize(
    ("rel", "source"),
    [
        ("es/api/x.py", 'await conn.execute("UPDATE policy_config SET value = %s WHERE key = %s", v)\n'),
        ("es/worker/x.py", 'SQL = """\nINSERT INTO policy_config (key, value) VALUES (%s, %s)\n"""\n'),
        ("es/ops/x.py", 'conn.execute("delete from public.policy_config")\n'),
        ("es/ops/y.py", 'conn.execute("TRUNCATE TABLE policy_config")\n'),
        ("es/db/migrations/0099_x.sql", "UPDATE ONLY policy_config SET value = '1';\n"),
        ("ops/fix.sh", "psql -c \"update policy_config set value='true'\"\n"),
        ("es/ops/z.py", 'sql.SQL("UPDATE {} SET value = %s").format(sql.Identifier("policy_config"))\n'),
        ("config/x.toml", 'hook = "MERGE INTO policy_config USING x ON true"\n'),
        (
            "es/api/z.py",
            'SQL = """\nINSERT INTO\n    policy_config (key, value)\nVALUES (%s, %s)\n"""\n',
        ),  # verb and table split
        ("es/ops/w.py", 'q = sql.Identifier("public", "policy_config")\n'),
    ],
)
def test_a_planted_writer_outside_the_allowed_paths_fails(tmp_path: Path, rel: str, source: str) -> None:
    found = check_policy_writer(_plant(tmp_path, rel, source))
    assert [(v.path, v.rule) for v in found] == [(rel, "policy-writer")]


@pytest.mark.parametrize("rel", sorted(POLICY_WRITERS))
def test_the_audited_path_the_seed_and_es_restore_may_write(tmp_path: Path, rel: str) -> None:
    assert check_policy_writer(_plant(tmp_path, rel, 'conn.execute("UPDATE policy_config SET value = 1")\n')) == []


@pytest.mark.parametrize(
    ("rel", "source"),
    [
        ("es/api/x.py", 'conn.execute("SELECT value FROM policy_config WHERE key = %s", k)\n'),
        ("tests/db/x.py", 'conn.execute("UPDATE policy_config SET value = 1")\n'),  # tests set fixtures directly
        ("es/api/y.py", "# the policy_config row is updated by es.ops.policy only\n"),
    ],
)
def test_a_read_a_test_fixture_or_prose_is_not_a_writer(tmp_path: Path, rel: str, source: str) -> None:
    assert check_policy_writer(_plant(tmp_path, rel, source)) == []


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("display_publisher_description = true\n", "must ship false"),
        ("blurb_cap_chars = 300\n", "must ship false"),  # missing
        ('display_publisher_description = "false"\n', "must ship false"),
        ("display_publisher_description = \n", "unreadable"),
    ],
)
def test_the_blurb_default_fails_unless_it_ships_false(tmp_path: Path, body: str, message: str) -> None:
    found = check_blurb_default(_plant(tmp_path, "config/policy_defaults.toml", body))
    assert len(found) == 1 and found[0].rule == "blurb-default" and message in found[0].message


def test_the_blurb_default_passes_when_false(tmp_path: Path) -> None:
    assert (
        check_blurb_default(_plant(tmp_path, "config/policy_defaults.toml", "display_publisher_description = false\n"))
        == []
    )
