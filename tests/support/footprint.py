"""The MCP footprint of Part 07 §7.11 (REQ-C5-26; M4a.6, ADR-066): the o200k proxy, offline, and the committed fixture.

``o200k()`` is tiktoken's ``o200k_base`` encoding loaded from ``data/tokenizers/o200k_base`` (both hashes checked):
tiktoken's cache is seeded from the committed file, so tiktoken finds it there and never downloads it (§11.4.3).

``build_fixture()`` makes the committed fixture ``tests/fixtures/mcp/footprint_search.json``: 40 ``search_news``
pages of 10 hits each, synthetic (``capture_kind: stand-in``; no publisher text, I-6), deterministic from a seed, with
the variety a real page has: titles of 6 to 16 words, 0 to 4 authors, sections, syndicated copies, opted-out cards,
cached summaries on some hits, and a notice on some pages. ``python -m tests.support.footprint`` rewrites the file;
``tests/contract/test_mcp_footprint.py`` checks the committed copy against a rebuild.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import random
import tempfile
import uuid
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Any

__all__ = ["FIXTURE", "build_fixture", "fixture_text", "mean_and_p95", "o200k", "read_fixture", "tokens"]

ROOT = Path(__file__).resolve().parents[2]
ENCODING_GZ = ROOT / "data" / "tokenizers" / "o200k_base" / "o200k_base.tiktoken.gz"
GZ_SHA256 = "d6e1076513d1ebd773d00f4595efb2751aa27573d5e42adf4c9d7b603d2792db"
RAW_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"  # tiktoken's own expected_hash
_BLOB = "https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"  # tiktoken's cache key source
FIXTURE = ROOT / "tests" / "fixtures" / "mcp" / "footprint_search.json"


@cache
def o200k() -> Any:
    """tiktoken's ``o200k_base``, from the committed file only."""
    packed = ENCODING_GZ.read_bytes()
    if hashlib.sha256(packed).hexdigest() != GZ_SHA256:
        raise RuntimeError(f"{ENCODING_GZ} is not the committed file")
    raw = gzip.decompress(packed)
    if hashlib.sha256(raw).hexdigest() != RAW_SHA256:
        raise RuntimeError(f"{ENCODING_GZ} does not hold o200k_base")
    import tiktoken

    with tempfile.TemporaryDirectory(prefix="es-o200k-") as cache_dir:
        (Path(cache_dir) / hashlib.sha1(_BLOB.encode()).hexdigest()).write_bytes(raw)  # noqa: S324 -- tiktoken's key
        before = os.environ.get("TIKTOKEN_CACHE_DIR")
        os.environ["TIKTOKEN_CACHE_DIR"] = cache_dir
        try:
            return tiktoken.get_encoding("o200k_base")
        finally:
            if before is None:
                del os.environ["TIKTOKEN_CACHE_DIR"]
            else:
                os.environ["TIKTOKEN_CACHE_DIR"] = before


def tokens(text: str) -> int:
    return len(o200k().encode(text, disallowed_special=()))


def mean_and_p95(values: Sequence[int]) -> tuple[float, int]:
    """The mean, and the 95th percentile by nearest rank."""
    ordered = sorted(values)
    return sum(ordered) / len(ordered), ordered[math.ceil(0.95 * len(ordered)) - 1]


# ---- the fixture ---------------------------------------------------------------------------------------------------

SEED = 20261222
PAGES, HITS = 40, 10
_WORDS = (
    "council", "board", "county", "state", "city", "school", "district", "budget", "vote", "plan", "report",
    "says", "new", "years", "after", "first", "court", "judge", "police", "officials", "residents", "water",
    "power", "storm", "weather", "housing", "rent", "transit", "bus", "rail", "ferry", "harbor", "bridge",
    "road", "repairs", "hospital", "health", "clinic", "workers", "union", "strike", "pay", "contract",
    "election", "mayor", "governor", "senate", "bill", "law", "tax", "fees", "fire", "crews", "wildfire",
    "flood", "season", "farm", "prices", "market", "jobs", "company", "plant", "opens", "closes", "review",
    "audit", "funding", "grant", "library", "park", "museum", "festival", "team", "coach", "game", "win",
    "loss", "season", "playoff", "record", "against", "amid", "over", "under", "federal", "agency", "rule",
    "permit", "project", "delay", "costs", "rise", "fall",
)  # fmt: skip
_OUTLETS = tuple(
    (f"Synthetic {name}", f"{slug}.example")
    for name, slug in (
        ("Valley Ledger", "valleyledger"), ("Harbor Times", "harbortimes"), ("County Courier", "countycourier"),
        ("Metro Daily", "metrodaily"), ("Lakeside Herald", "lakesideherald"), ("Prairie Post", "prairiepost"),
        ("Capital Report", "capitalreport"), ("Coastal Observer", "coastalobserver"), ("River City News", "rivercity"),
        ("Summit Tribune", "summittribune"), ("Delta Gazette", "deltagazette"), ("Northern Star", "northernstar"),
    )
)  # fmt: skip
_SECTIONS = ("Local", "Politics", "Business", "Sports", "Education", "Weather", "Health", "Transportation", None)
_NAMES = ("Ana", "Bo", "Cy", "Dee", "Eli", "Fay", "Gus", "Hal", "Ivy", "Jo", "Kai", "Lu", "Max", "Ned", "Ola", "Pia")
_LAST = ("Ruiz", "Chen", "Diaz", "Ng", "Okafor", "Smith", "Haddad", "Kowalski", "Nguyen", "Larsen", "Moreau", "Ibe")
_MODEL = "claude-opus-5-5"


def _uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=7))


def _sentence(rng: random.Random, low: int, high: int) -> str:
    words = [rng.choice(_WORDS) for _ in range(rng.randint(low, high))]
    return " ".join(words).capitalize()


def _hit(rng: random.Random, rank: int, at: str) -> dict[str, Any]:
    name, domain = rng.choice(_OUTLETS)
    source_id = f"src_{uuid.UUID(hashlib.md5(domain.encode()).hexdigest(), version=7)}"  # noqa: S324 -- an id
    document_id = f"doc_{_uuid(rng)}"
    title = _sentence(rng, 6, 16)
    section = rng.choice(_SECTIONS)
    slug = "-".join(title.lower().split()[:8])
    url = f"https://www.{domain}/{(section or 'news').lower()}/2026/05/{rng.randint(1, 28):02d}/{slug}"
    deny = rng.random() < 0.05
    summarized = not deny and rng.random() < 0.2
    copies = rng.choice((1, 1, 1, 2, 3, 5))
    provenance: dict[str, Any] = {
        "source_id": source_id,
        "source_version": None,
        "derivation": "extracted",
        "method_kind": "deterministic",
        "derived_from": [],
        "citation_verdict": None,
        "retrieved_at": at,
    }
    summary = None
    if summarized:
        text = ". ".join(_sentence(rng, 10, 22) for _ in range(rng.randint(2, 3))) + ", the outlet reports."
        summary = {"text": text, "generated_at": at, "ai_generated": True, "model": _MODEL,
                   "provenance": {"source_id": None, "source_version": None, "derivation": "generated",
                                  "method_kind": "llm", "derived_from": [{"logical_id": document_id}],
                                  "citation_verdict": None, "retrieved_at": at}}  # fmt: skip
    return {
        "document_id": document_id, "url": url, "title": title,
        "source": {"source_id": source_id, "name": name, "domain": domain},
        "published_at": at, "published_at_basis": "metadata", "crawled_at": at,
        "authors": [f"{rng.choice(_NAMES)} {rng.choice(_LAST)}" for _ in range(rng.choice((0, 1, 1, 2, 3, 4)))],
        "section": section, "language": "en", "publisher_blurb": None, "summary": summary,
        "summary_status": "ai_input_denied" if deny else ("available" if summarized else "not_generated"),
        "syndication": {"group_id": f"grp_{_uuid(rng)}", "copy_count": copies} if copies > 1 else None,
        "rights": {"ai_input": "deny" if deny else "allow"}, "provenance": provenance,
        "rank": rank, "score": round(1 - rank / 40 - rng.random() / 100, 4),
    }  # fmt: skip


def build_fixture() -> list[dict[str, Any]]:
    """The fixture's pages: each a ``search_news`` body (EP-01's 200) of ``HITS`` hits."""
    rng = random.Random(SEED)  # noqa: S311 -- fixture text, not a secret
    pages = []
    for p in range(PAGES):
        at = f"2026-05-{p % 28 + 1:02d}T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}Z"
        edges = [
            {"node": _hit(rng, r, at), "cursor": f"djFzOj{_uuid(rng).replace('-', '')}"} for r in range(1, HITS + 1)
        ]
        notices = []
        if rng.random() < 0.2:
            notices.append({"code": "rerank-skipped", "message": "Reranking was skipped; results are in fused order."})
        pages.append({
            "edges": edges,
            "page_info": {"has_next_page": True, "has_previous_page": False, "start_cursor": edges[0]["cursor"],
                          "end_cursor": edges[-1]["cursor"]},
            "read_model_watermark": 1000 + p,
            "freshness": {"ingested_through": at, "window_start": "2026-02-01T00:00:00Z"},
            "notices": notices,
            "search": {"retrieval": rng.choice(("hybrid", "hybrid", "lexical")), "sort": "relevance",
                       "total_results": rng.randint(10, 100), "expires_at": at},
        })  # fmt: skip
    return pages


def fixture_text(pages: list[dict[str, Any]]) -> str:
    """The file: a header line, then one page a line (compact JSON), so a diff names the pages that changed."""
    head = json.dumps({"capture_kind": "stand-in", "seed": SEED, "pages": len(pages)})
    lines = [json.dumps(page, ensure_ascii=False, separators=(",", ":"), sort_keys=True) for page in pages]
    return "\n".join([head, *lines]) + "\n"


def read_fixture(path: Path = FIXTURE) -> list[dict[str, Any]]:
    head, *lines = path.read_text(encoding="utf-8").splitlines()
    if json.loads(head)["capture_kind"] != "stand-in":
        raise RuntimeError("the footprint fixture is synthetic")
    return [json.loads(line) for line in lines]


if __name__ == "__main__":
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(fixture_text(build_fixture()), encoding="utf-8")
    print(f"wrote {FIXTURE.relative_to(ROOT)}")
