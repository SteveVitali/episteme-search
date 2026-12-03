"""Evaluation text stores on the 97-day per-copy cache (spec Part 10 §10.6; Part 11 §11.4.4; Q-57; REQ-D3-02).

Article text that evaluation re-materializes (S1's records, the CI cache, labeling payloads) is a copy: it lives
outside the repository, in M0.5's ``CopyCache``, and each copy lives at most 97 days from its own fetch. A read of an
older copy is refused; ``es-eval cache purge`` deletes every such copy. Nothing here fetches.
"""

from __future__ import annotations

from pathlib import Path

from es.clock import SYSTEM_CLOCK, Clock
from es.ops.copy_cache import CopyCache, default_cache_dir

__all__ = ["STORE_NAME", "text_store"]

STORE_NAME = "eval-text"


def text_store(directory: Path | None = None, clock: Clock = SYSTEM_CLOCK) -> CopyCache:
    """The evaluation text store: ``$XDG_CACHE_HOME/episteme-search/eval-text`` unless ``directory`` is given; a
    directory inside a git working tree is refused (``CacheInsideRepositoryError``)."""
    return CopyCache(directory or default_cache_dir(STORE_NAME), clock)
