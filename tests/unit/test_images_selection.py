"""The `images` job's two pytest steps run what they must (spec §11.4.2, §11.4.3, §11.6; REQ-E1-09; M4c.2a AC-1, AC-2):
the db step the default selection under ``tests/db``, the same ids as ``make pytest``'s, and the image step every test
that carries the ``image`` mark. A file of its own: it is one long test, and a file is what a worker takes."""

from __future__ import annotations

from tests.support import selection
from tests.support.pins import REPO_ROOT


def test_the_images_job_s_steps_collect_their_selections_each_test_once() -> None:
    assert selection.check_images(REPO_ROOT) == []
