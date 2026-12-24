"""Pulumi's entry: ``pulumi up`` in ``ops/infra/`` with the operator's credentials (Part 09 §9.1; HUMAN-H18).

Run from a checkout after ``make sync`` (``uv sync --locked --extra dev --extra ops``, which installs ``pip`` for
``toolchain: pip``); ``Pulumi.yaml`` points the runtime at that environment. RB-1 step 1 gives the first run.
The repository root is put on the path for ``es.config.quotas`` (the budget amount), ``ops/infra`` for the program.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

import pulumi  # noqa: E402
from es_infra import build  # noqa: E402
from es_infra.settings import settings_from  # noqa: E402

build(settings_from(pulumi.Config().get))
