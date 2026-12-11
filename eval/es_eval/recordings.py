"""M1.9 deliverable 11: the CI slice and the recordings ``eval-replay`` replays (spec Part 10 §10.12 "Slice" and
"Recordings"; §10.14's Voyage line "CI recordings"; M1.10 builds ``baseline.json`` and ``plans.json`` from them with
no paid call; D-M1.9-9; ADR-037).

- :func:`select_gs_t`, :func:`select_gs_k` and :func:`slice_documents` choose the slice (pure, seeded): 20 GS-T
  queries stratified across styles, tags and splits, 100 GS-K queries (half each mode, dev and test in proportion),
  the GS-T queries' judged pools, each GS-K anchor with its group's canonical member, and 500 random distractors, at
  most 1,800 documents, dev and test only (the reserve stays unread, §10.7).
- ``es-eval ci-slice select`` writes the slice manifest ``eval/fixtures/ci/slice.json``: item ids and ``url_key``s,
  no text. A GS-K ``rare-keywords`` query is kept as the positions of its 3 words in the anchor's headline, so the
  replay rebuilds the same query from the materialized headline without S1's frequencies (§10.6: queries are computed,
  never written).
- ``es-eval ci-slice db`` clones S1 into a slice database and deletes every other document with the product's one
  deleter (``purge_documents``), so the legs below run over the slice's documents only, as the replay's will.
- ``es-eval ci-slice record`` on that database: each slice document's vector from S1 (the stored ``halfvec``, keyed by
  the strict-replay key of the input the embed stage builds, ``sha256(model, dims, "document", input)``, its token
  count checked against the one Voyage reported); each query's vector (keyed with ``"query"``); two passes of the
  shipped pipeline over the CI queries, whose ranked ids must agree; and the rerank scores of the superset, the union
  of both legs' top 200 a query (``sha256(model, query, rerank text)``). Vectors are float16 (§10.12). Voyage is
  reached only through :class:`es_eval.variants.CachingVoyage`, so a score or vector already paid for is reused.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import random
import subprocess
import zipfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from es.clock import Clock
from es_eval import golden, searchruns, writerside

__all__ = [
    "CI_GS_K",
    "CI_GS_T",
    "DISTRACTORS",
    "MAX_DOCUMENTS",
    "document_coverage",
    "select_gs_k",
    "select_gs_t",
    "slice_documents",
    "style_quotas",
]

CI_GS_T = 20  # §10.12 "Slice": 20 GS-T queries, stratified across tags
CI_GS_K = 100
DISTRACTORS = 500
MAX_DOCUMENTS = 1_800  # §10.12: at most 1,800 documents (10 minutes at 3 requests a second)
SPLITS = ("dev", "test")
STYLE_SHARES = {"style:keyword": 35, "style:entity": 35, "style:question": 30, "style:agent": 20}  # §10.7 "GS-T styles"
CATEGORY_TAGS = ("time-sensitive", "rare-identifier", "deep-detail", "local", "broad")  # §10.7 "Tag minimums"
CATEGORY_FLOOR = 3  # each category tag on at least 3 of the 20


def _largest_remainder(shares: Mapping[str, float], total: int) -> dict[str, int]:
    whole = sum(shares.values())
    exact = {k: total * v / whole for k, v in shares.items()}
    out = {k: int(v) for k, v in exact.items()}
    for k in sorted(exact, key=lambda k: (-(exact[k] - out[k]), k))[: total - sum(out.values())]:
        out[k] += 1
    return out


def style_quotas(total: int = CI_GS_T) -> dict[str, int]:
    """§10.7's style shares scaled to the slice: 6, 6, 5 and 3 of 20."""
    return _largest_remainder(STYLE_SHARES, total)


def _style(item: Mapping[str, Any]) -> str:
    return next((t for t in item["tags"] if t.startswith("style:")), "style:none")


def select_gs_t(items: Sequence[Mapping[str, Any]], seed: int, total: int = CI_GS_T) -> list[str]:
    """``total`` dev and test items: §10.7's style shares, the splits in proportion, and each category tag at least
    :data:`CATEGORY_FLOOR` times where the set holds that many. Greedy over a seeded order: each pick fills an open
    style and split quota and, among those, covers the most categories still under their floor."""
    pool = [i for i in items if i["split"] in SPLITS]
    order = sorted(pool, key=lambda i: str(i["item_id"]))
    random.Random(seed).shuffle(order)  # noqa: S311 -- a seeded draw, not a secret
    styles = style_quotas(total)
    splits = _largest_remainder(Counter(str(i["split"]) for i in pool), total)
    floors = {t: min(CATEGORY_FLOOR, sum(t in i["tags"] for i in pool)) for t in CATEGORY_TAGS}
    chosen: list[Mapping[str, Any]] = []
    while len(chosen) < total:
        open_ = [i for i in order if i not in chosen and styles.get(_style(i), 0) > 0 and splits[str(i["split"])] > 0]
        if not open_:  # a style or split the set cannot fill: relax to any remaining item
            open_ = [i for i in order if i not in chosen]
        if not open_:
            break
        have = Counter(t for i in chosen for t in i["tags"])

        def gain(item: Mapping[str, Any], have: Counter[str] = have) -> int:
            return sum(1 for t in CATEGORY_TAGS if t in item["tags"] and have[t] < floors[t])

        best = max(open_, key=gain)  # max keeps the first of the seeded order among equals
        chosen.append(best)
        styles[_style(best)] = styles.get(_style(best), 0) - 1
        splits[str(best["split"])] -= 1
    return sorted(str(i["item_id"]) for i in chosen)


def select_gs_k(items: Sequence[Mapping[str, Any]], seed: int, total: int = CI_GS_K) -> list[str]:
    """``total`` dev and test items, half each mode (``headline`` and ``rare-keywords``), each mode's dev and test in
    the set's proportion, seeded."""
    pool = [i for i in items if i["split"] in SPLITS]
    modes = sorted({str(i["labels"]["mode"]) for i in pool})
    per_mode = _largest_remainder(dict.fromkeys(modes, 1), total)
    rng = random.Random(seed)  # noqa: S311 -- a seeded draw, not a secret
    chosen: list[str] = []
    for mode in modes:
        of_mode = sorted((i for i in pool if i["labels"]["mode"] == mode), key=lambda i: str(i["item_id"]))
        by_split = _largest_remainder(Counter(str(i["split"]) for i in of_mode), per_mode[mode])
        for split in sorted(by_split):
            candidates = [str(i["item_id"]) for i in of_mode if i["split"] == split]
            chosen += rng.sample(candidates, min(by_split[split], len(candidates)))
    return sorted(chosen)


def slice_documents(
    *,
    gs_t: Iterable[str],
    pools: Mapping[str, Mapping[str, Any]],
    gs_k: Sequence[Mapping[str, Any]],
    canonical_of: Mapping[str, str],
    candidates: Sequence[str],
    seed: int,
    distractors: int = DISTRACTORS,
    limit: int = MAX_DOCUMENTS,
) -> dict[str, list[str]]:
    """The slice's documents by role (a document keeps its first role: pool, known item, distractor).

    - ``pool``: each GS-T query's judged pool, its copies, and its denied and unreadable members (they are corpus
      documents the legs can return; the replay's invariants read them).
    - ``known_item``: each GS-K anchor and its syndication group's canonical member (S1's groups average about 33
      members, so the whole groups would pass the limit; the anchor is the item's target).
    - ``distractor``: ``distractors`` documents drawn with ``seed`` from ``candidates`` (listable, embedded, not
      already in the slice).

    ``candidates`` and every member must be documents the replay can materialize and embed from the recordings."""
    roles: dict[str, list[str]] = {"pool": [], "known_item": [], "distractor": []}
    seen: set[str] = set()

    def add(role: str, keys: Iterable[str]) -> None:
        for key in keys:
            if key not in seen:
                seen.add(key)
                roles[role].append(key)

    for q in sorted(gs_t):
        p = pools[q]
        add("pool", sorted(set(p["judge"]) | set(p["copies"]) | set(p["denied"]) | set(p.get("unreadable", ()))))
    for item in sorted(gs_k, key=lambda i: str(i["item_id"])):
        anchor = str(item["anchors"][0])
        add("known_item", [anchor] + ([canonical_of[anchor]] if anchor in canonical_of else []))
    free = sorted(k for k in set(candidates) if k not in seen)
    add("distractor", random.Random(seed).sample(free, min(distractors, len(free))))  # noqa: S311 -- seeded
    total = sum(len(v) for v in roles.values())
    if total > limit:
        raise ValueError(f"the slice holds {total} documents, past §10.12's {limit}")
    return {role: sorted(keys) for role, keys in roles.items()}


# ---- the commands (``es-eval ci-slice …``; the database and Voyage parts run on the build machine) -------------------

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "eval" / "fixtures" / "ci"
SLICE = FIXTURES / "slice.json"
VECTORS = FIXTURES / "vectors.npz"
RERANK = FIXTURES / "rerank.json"
REPORT = REPO / "eval" / "reports" / "m1.9-ci-recordings.json"
MANIFEST = REPO / "eval" / "manifests" / "s1.jsonl"
SUPERSET_TOP = 200  # §10.12 "Search": the rerank-score superset over the top 200 of both legs
RERANK_CHUNK = 100  # documents a rerank call while recording (the scores are per pair)
_CANDIDATES = """
SELECT d.url_key FROM listable_documents d JOIN search_docs s USING (document_id)
 WHERE s.space_id IS NOT NULL AND d.ingest_seq <= %s
"""
_ANCHOR_TITLES = "SELECT url_key, title FROM listable_documents WHERE url_key = ANY (%s)"
_PURGE = "SELECT purge_documents(%s::uuid[])"
_PURGE_CHUNK = 2_000


def add_commands(commands: Any) -> None:
    ci = commands.add_parser("ci-slice", help="the CI slice and the recordings eval-replay replays (§10.12; M1.9)")
    steps = ci.add_subparsers(dest="step", required=True)
    sel = steps.add_parser("select", help="choose the slice and write its manifest (no text)")
    sel.add_argument("--gs-t", type=Path, default=REPO / "eval" / "golden" / "gs-t.jsonl")
    sel.add_argument("--gs-k", type=Path, default=REPO / "eval" / "golden" / "gs-k.jsonl")
    sel.add_argument("--pools", required=True, type=Path, help="GS-T's frozen pools (outside git)")
    sel.add_argument("--ndoc", required=True, type=Path, help="`es-eval ndoc` (GS-K's rare keywords, as pass 4)")
    sel.add_argument("--dsn", required=True)
    sel.add_argument("--manifest", type=Path, default=MANIFEST)
    sel.add_argument("--seed", required=True, type=int)
    sel.add_argument("--out", type=Path, default=SLICE)
    db = steps.add_parser("db", help="clone S1 and delete every document outside the slice (purge_documents)")
    db.add_argument("--dsn", required=True, help="S1's database (the template; no other session may be connected)")
    db.add_argument("--target", required=True, help="the slice database's name")
    db.add_argument("--slice", type=Path, default=SLICE)
    rec = steps.add_parser("record", help="vectors, two pipeline passes and the rerank superset (Voyage; paid)")
    rec.add_argument("--dsn", required=True, help="the slice database (owner)")
    rec.add_argument("--dsn-api", required=True, help="the slice database (the API role)")
    rec.add_argument("--slice", type=Path, default=SLICE)
    rec.add_argument("--gs-t", type=Path, default=REPO / "eval" / "golden" / "gs-t.jsonl")
    rec.add_argument("--env-file", required=True, type=Path)
    rec.add_argument("--cache", required=True, type=Path, help="the vectors and rerank scores (outside git)")
    rec.add_argument("--check-embed", type=int, default=64, help="documents re-embedded to check the stored vectors")
    rec.add_argument("--prior-cache", nargs="*", type=Path, default=[],
                     help="caches paid before: what this recording added is counted against them")  # fmt: skip
    rec.add_argument("--vectors", type=Path, default=VECTORS)
    rec.add_argument("--rerank", type=Path, default=RERANK)
    rec.add_argument("--report", type=Path, default=REPORT)
    ver = steps.add_parser("verify", help="every slice document's vector is recorded, as stored (no vendor call)")
    ver.add_argument("--dsn", required=True, help="the slice database (owner)")
    ver.add_argument("--slice", type=Path, default=SLICE)
    ver.add_argument("--vectors", type=Path, default=VECTORS)
    ver.add_argument("--report", type=Path, default=REPORT)


def _read_items(path: Path) -> list[Mapping[str, Any]]:
    return list(golden.read_golden_file(path).items)


def _select(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- reads S1: M1.9's run
    from es_eval import gaterun, s1  # noqa: PLC0415

    header, _rows = s1.read_manifest(args.manifest)
    watermark = int(header["read_model_watermark"])
    gs_t_items, gs_k_items = _read_items(args.gs_t), _read_items(args.gs_k)
    t_ids = select_gs_t(gs_t_items, args.seed)
    k_ids = set(select_gs_k(gs_k_items, args.seed))
    k_items = sorted((i for i in gs_k_items if i["item_id"] in k_ids), key=lambda i: str(i["item_id"]))
    pools = json.loads(args.pools.read_text(encoding="utf-8"))
    ndoc = {str(k): int(v) for k, v in json.loads(args.ndoc.read_text(encoding="utf-8")).items()}
    anchors = [str(i["anchors"][0]) for i in k_items]
    with psycopg.connect(args.dsn, autocommit=True) as conn:  # read-only
        canonical_of = {str(a): str(c) for a, c in conn.execute(writerside.CANONICAL, [anchors]).fetchall()}
        candidates = [str(r[0]) for r in conn.execute(_CANDIDATES, [watermark]).fetchall()]
        titles: dict[str, str] = dict(conn.execute(gaterun._TITLES, [anchors, watermark]).fetchall())
        k_rows = []
        for item in k_items:
            mode = str(item["labels"]["mode"])
            row = {"item_id": item["item_id"], "split": item["split"], "mode": mode, "anchor": item["anchors"][0],
                   "query_words": None}  # fmt: skip
            if mode == "rare-keywords":
                tokens = conn.execute(gaterun._LEXEMES, [titles[item["anchors"][0]]]).fetchall()
                row["query_words"] = gaterun.rare_keyword_positions(tokens, ndoc)
                rebuilt = gaterun.keywords_at(_split_words(str(titles[item["anchors"][0]])), row["query_words"])
                if rebuilt != gaterun.rare_keywords(tokens, ndoc):
                    raise SystemExit(f"ci-slice: {item['item_id']}'s words do not rebuild from a whitespace split")
            k_rows.append(row)
    listable = set(candidates)
    documents = slice_documents(gs_t=t_ids, pools=pools, gs_k=k_items, canonical_of=canonical_of,
                                candidates=candidates, seed=args.seed)  # fmt: skip
    unembedded = sorted(k for keys in documents.values() for k in keys if k not in listable)
    t_by_id = {str(i["item_id"]): i for i in gs_t_items}
    out = {
        "banner": golden.BANNER,
        "what": "the CI slice of §10.12 (search part): items and url_keys only; the text is materialized from S1's "
        "manifest by the replay and never committed",
        "snapshot": "S1", "manifest_sha256": searchruns.file_sha256(args.manifest), "watermark": watermark,
        "seed": args.seed, "selected_at": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "gs_t_sha256": searchruns.file_sha256(args.gs_t), "gs_k_sha256": searchruns.file_sha256(args.gs_k),
        "gs_t": [{"item_id": q, "split": t_by_id[q]["split"], "tags": list(t_by_id[q]["tags"])} for q in t_ids],
        "gs_k": k_rows,
        "documents": documents,
        "counts": {**{r: len(v) for r, v in documents.items()}, "total": sum(len(v) for v in documents.values())},
        "not_embedded": unembedded,
    }  # fmt: skip
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"ci-slice select: GS-T {len(t_ids)}, GS-K {len(k_rows)}, documents {out['counts']}; "
          f"not listable or not embedded: {len(unembedded)}")  # fmt: skip
    return 0 if not unembedded else 1


def _split_words(title: str) -> dict[int, str]:
    """The headline's words as ``regexp_split_to_array(btrim(title), '\\s+')`` numbers them (1-based)."""
    return dict(enumerate(title.strip(" ").split(), start=1))


def _slice_keys(slice_file: Mapping[str, Any]) -> list[str]:
    return sorted({k for keys in slice_file["documents"].values() for k in keys})


def _db(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- clones S1: M1.9's run
    keep = _slice_keys(json.loads(args.slice.read_text(encoding="utf-8")))
    source = conninfo_to_dict(args.dsn)
    admin = make_conninfo(args.dsn, dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [args.target]).fetchone()
        if exists is None:
            conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(args.target), sql.Identifier(str(source["dbname"]))))  # fmt: skip
    with psycopg.connect(make_conninfo(args.dsn, dbname=args.target), autocommit=True) as conn:
        drop = [r[0] for r in conn.execute(writerside.OUTSIDE, [keep]).fetchall()]
        for start in range(0, len(drop), _PURGE_CHUNK):
            with conn.transaction():
                conn.execute(_PURGE, [drop[start : start + _PURGE_CHUNK]])
        left = conn.execute(writerside.LEFT).fetchone()
    print(f"ci-slice db: {args.target} from {source['dbname']}; purged {len(drop)}; left {left} (slice {len(keep)})")
    return 0


@dataclass
class _LegCapture:
    """The ids each leg returned for the current request (both legs' top 200, §10.12)."""

    ids: dict[str, list[UUID]] = field(default_factory=lambda: {"lexical": [], "dense": []})


class _Capturing:
    def __init__(self, inner: Any, capture: _LegCapture, leg: str) -> None:
        self.inner, self.capture, self.leg = inner, capture, leg

    async def retrieve(self, *args: Any, **kwargs: Any) -> Any:
        result = await self.inner.retrieve(*args, **kwargs)
        self.capture.ids[self.leg] = [h.document_id for h in result.hits][:SUPERSET_TOP]
        return result


@dataclass
class _Used:
    """The cache entries a recording run read: exactly what the replay will ask for."""

    vectors: set[str] = field(default_factory=set)
    scores: set[str] = field(default_factory=set)


class ReplayOnly:
    """Voyage answered only from the written recordings; a miss raises, as the replay's strict fake does."""

    def __init__(self, vectors: Mapping[str, Sequence[float]], scores: Mapping[str, float]) -> None:
        self.vectors, self.scores = vectors, scores

    def embed(self, texts: Sequence[str], **kwargs: Any) -> Any:
        from es.vendors.voyage import EmbedResult  # noqa: PLC0415
        from es_eval.variants import embed_key  # noqa: PLC0415

        keys = [embed_key(kwargs["model"], kwargs["output_dimension"], kwargs["input_type"], t) for t in texts]
        missing = [k for k in keys if k not in self.vectors]
        if missing:
            raise KeyError(f"unrecorded-call: {len(missing)} vector(s)")
        return EmbedResult(tuple(tuple(self.vectors[k]) for k in keys), 0)

    def rerank(self, query: str, documents: Sequence[str], **kwargs: Any) -> Any:
        from es.vendors.voyage import RerankResult  # noqa: PLC0415
        from es_eval.variants import rerank_key  # noqa: PLC0415

        keys = [rerank_key(kwargs["model"], query, d) for d in documents]
        missing = [k for k in keys if k not in self.scores]
        if missing:
            raise KeyError(f"unrecorded-call: {len(missing)} rerank score(s)")
        return RerankResult(tuple(self.scores[k] for k in keys), 0)


class _Tracking:
    """A :class:`es_eval.variants.CachingVoyage` that notes every key it answered."""

    def __init__(self, inner: Any, used: _Used) -> None:
        self.inner, self.used = inner, used

    def embed(self, texts: Sequence[str], **kwargs: Any) -> Any:
        from es_eval.variants import embed_key  # noqa: PLC0415

        self.used.vectors.update(embed_key(kwargs["model"], kwargs["output_dimension"], kwargs["input_type"], t)
                                 for t in texts)  # fmt: skip
        return self.inner.embed(texts, **kwargs)

    def rerank(self, query: str, documents: Sequence[str], **kwargs: Any) -> Any:
        from es_eval.variants import rerank_key  # noqa: PLC0415

        self.used.scores.update(rerank_key(kwargs["model"], query, d) for d in documents)
        return self.inner.rerank(query, documents, **kwargs)


CHECK_COSINE = 0.9999  # a fresh embedding of the recorded input against S1's stored halfvec (its rounding only)


def _cached_keys(paths: Sequence[Path]) -> set[str]:
    keys: set[str] = set()
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                keys.add(str(json.loads(line)["key"]))
    return keys


def _commit(root: Path) -> str:
    """HEAD, marked ``+dirty`` while the tree holds uncommitted changes (the recording code lands in the same PR)."""
    status = ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"]
    dirty = subprocess.run(status, capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603
    head = ["git", "-C", str(root), "rev-parse", "HEAD"]
    sha = subprocess.run(head, capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603
    return sha + ("+dirty" if dirty else "")


def halfvec(text: str) -> np.ndarray:
    """A ``halfvec`` column's text form as float16 (the stored precision, §10.12's recording precision)."""
    return np.asarray([float(x) for x in text.strip("[]").split(",")], dtype=np.float16)


def document_inputs(rows: Sequence[Sequence[Any]], tokenizer: Any) -> dict[str, tuple[str, np.ndarray, int, int]]:
    """Each row of :data:`es_eval.writerside.EMBEDDED` as (the input the embed stage sends, the stored vector, the
    input's tokens by the model tokenizer, the tokens Voyage reported) by ``url_key``."""
    from es.ingest.texts import DocumentText, embedding_input  # noqa: PLC0415

    out = {}
    for url_key, title, description, content_class, body, emb, reported in rows:
        fulltext = content_class == "fulltext"
        cut = embedding_input(DocumentText(title, description, body if fulltext else None, not fulltext), tokenizer)
        out[str(url_key)] = (cut.text, halfvec(str(emb)), int(cut.tokens), int(reported))
    return out


def write_vectors(path: Path, vectors: Mapping[str, np.ndarray], kinds: Mapping[str, str]) -> str:
    """The float16 vectors with their replay keys and kinds (``document`` or ``query``), sorted by key, as an ``.npz``
    whose bytes depend only on its content (fixed member times), so a re-run leaves the committed file unchanged;
    returns its sha256."""
    keys = sorted(vectors)
    arrays = {"keys": np.asarray(keys), "kinds": np.asarray([kinds[k] for k in keys]),
              "vectors": np.stack([np.asarray(vectors[k], dtype=np.float16) for k in keys])}  # fmt: skip
    with zipfile.ZipFile(path, "w") as archive:
        for name, array in arrays.items():
            buffer = io.BytesIO()
            np.lib.format.write_array(buffer, array, allow_pickle=False)
            member = zipfile.ZipInfo(f"{name}.npy", date_time=(1980, 1, 1, 0, 0, 0))
            member.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(member, buffer.getvalue())
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_vectors(path: Path) -> dict[str, tuple[float, ...]]:
    """The recordings as FakeVoyage's replay mode reads them (``recordings`` by key)."""
    with np.load(path) as data:
        return {str(k): tuple(float(x) for x in v) for k, v in zip(data["keys"], data["vectors"], strict=True)}


def document_coverage(
    docs: Mapping[str, tuple[str, np.ndarray, int, int]], recorded: Mapping[str, Sequence[float]]
) -> dict[str, Any]:
    """Whether the recordings serve every slice document's vector: each document's replay key (its embedding input,
    :func:`document_inputs`) is recorded with its stored float16 vector. Documents sharing an input (syndicated
    copies) share one key, and S1 embedded each separately, so Voyage's call-to-call variation (ADR-029) gives them
    slightly different vectors: such a twin is served its sibling's vector and counts as covered at cosine
    :data:`CHECK_COSINE` or more. The replay-only pass of ``record`` reads the query vectors and rerank scores; this is
    the check for the document vectors eval-replay loads."""
    from es.vendors.voyage import DIMENSION, MODEL  # noqa: PLC0415
    from es_eval.variants import embed_key  # noqa: PLC0415

    missing: list[str] = []
    differ: list[str] = []
    twins: list[str] = []
    low = 1.0
    for url_key, (text, stored, _tokens, _reported) in sorted(docs.items()):
        key = embed_key(MODEL, DIMENSION, "document", text)
        if key not in recorded:
            missing.append(url_key)
            continue
        served = np.asarray(recorded[key], dtype=np.float16)
        if np.array_equal(served, stored):
            continue
        a, b = served.astype(np.float32), stored.astype(np.float32)
        cosine = float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))
        low = min(low, cosine)
        (twins if cosine >= CHECK_COSINE else differ).append(url_key)
    return {"documents": len(docs), "missing": missing, "differ": differ, "twins": len(twins),
            "twins_min_cosine": round(low, 6), "covered": not missing and not differ}  # fmt: skip


def _verify(args: argparse.Namespace, _clock: Clock) -> int:  # pragma: no cover -- reads the slice database
    from es.ingest.tokenizer import voyage_tokenizer  # noqa: PLC0415

    sliced = json.loads(args.slice.read_text(encoding="utf-8"))
    with psycopg.connect(args.dsn, autocommit=True) as conn:
        docs = document_inputs(conn.execute(writerside.EMBEDDED, [_slice_keys(sliced)]).fetchall(), voyage_tokenizer())
    coverage = document_coverage(docs, read_vectors(args.vectors))
    report = json.loads(args.report.read_text(encoding="utf-8"))
    report["document_vectors"] = {**coverage, "vectors_sha256": searchruns.file_sha256(args.vectors),
                                  "commit": _commit(REPO)}  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"ci-slice verify: {coverage['documents']} documents, {len(coverage['missing'])} missing, "
          f"{len(coverage['differ'])} differ, {coverage['twins']} served a twin's vector "
          f"(min cosine {coverage['twins_min_cosine']})")  # fmt: skip
    return 0 if coverage["covered"] else 1


def _record(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- Voyage: M1.9's run
    return asyncio.run(_record_async(args, clock))


async def _record_async(args: argparse.Namespace, clock: Clock) -> int:  # pragma: no cover -- M1.9's run  # noqa: PLR0915
    from psycopg_pool import AsyncConnectionPool  # noqa: PLC0415

    from es.config.search import SEARCH_FILE, load_search_settings  # noqa: PLC0415
    from es.ingest.texts import rerank_text  # noqa: PLC0415
    from es.ingest.tokenizer import voyage_tokenizer  # noqa: PLC0415
    from es.search.budget import SpendLedger  # noqa: PLC0415
    from es.search.dense import SqlDenseRetriever  # noqa: PLC0415
    from es.search.lexical import SqlLexicalRetriever  # noqa: PLC0415
    from es.search.pipeline import PoolConnections, SearchPipeline, SearchRequest  # noqa: PLC0415
    from es.search.query_embedding import QueryEmbedder, QueryEmbeddingCache  # noqa: PLC0415
    from es.search.rerank import Reranker, read_inputs  # noqa: PLC0415
    from es.vendors.voyage import DIMENSION, MODEL, RERANK_MODEL, OptOutGate  # noqa: PLC0415
    from es_eval import gaterun, s1, writerside  # noqa: PLC0415
    from es_eval.keys import read_environment_file  # noqa: PLC0415
    from es_eval.reference import _outside_git  # noqa: PLC0415
    from es_eval.variants import CachingVoyage, embed_key, rerank_key  # noqa: PLC0415

    started = clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    sliced = json.loads(args.slice.read_text(encoding="utf-8"))
    keep = _slice_keys(sliced)
    tokenizer = voyage_tokenizer()
    with psycopg.connect(args.dsn, autocommit=True) as conn:  # read-only from here; Python work between reads
        opt_out_at = (conn.execute("SELECT value #>> '{}' FROM policy_config WHERE key = "
                                   "'voyage_training_opt_out_at'").fetchone() or [None])[0]  # fmt: skip
        live = {str(r[0]) for r in conn.execute("SELECT url_key FROM listable_documents").fetchall()}
        docs = document_inputs(conn.execute(writerside.EMBEDDED, [keep]).fetchall(), tokenizer)
        anchors = [r["anchor"] for r in sliced["gs_k"]]
        titles: dict[str, str] = dict(conn.execute(_ANCHOR_TITLES, [anchors]).fetchall())
    if live != set(keep) or set(docs) != set(keep):
        raise SystemExit(f"ci-slice record: the database holds {len(live)} listable documents and {len(docs)} vectors "
                         f"for the slice's {len(keep)}")  # fmt: skip
    # The model tokenizer counts a few tokens more than Voyage reports (special tokens), so the counts are reported,
    # not matched; the stored vectors are checked against fresh embeddings below instead.
    token_gap = Counter(n - reported for _t, _v, n, reported in docs.values())
    t_items = {str(i["item_id"]): i for i in _read_items(args.gs_t)}
    queries = [(r["item_id"], str(t_items[r["item_id"]]["text"])) for r in sliced["gs_t"]]
    for r in sliced["gs_k"]:
        title = str(titles[r["anchor"]])
        text = title if r["mode"] == "headline" else gaterun.keywords_at(_split_words(title), r["query_words"])
        queries.append((r["item_id"], text))
    if opt_out_at is None:  # I-4: no Voyage call before the recorded opt-out date
        raise SystemExit("ci-slice record: voyage_training_opt_out_at is unset in the slice database")
    gate = OptOutGate()
    gate.observe(datetime.fromisoformat(str(opt_out_at)))  # the request path observes it too, before each call
    environment = read_environment_file(args.env_file)
    _outside_git(args.cache.parent)
    caching = CachingVoyage(lambda: s1.voyage_eval_client(environment, gate), args.cache)
    prior = _cached_keys(args.prior_cache)
    added_tokens = {"embed": 0, "rerank": 0}  # by the model tokenizer: an upper bound of what Voyage billed
    used = _Used()
    client = _Tracking(caching, used)
    # The stored vectors against fresh embeddings of a few inputs (the recordings' keys must name what S1 embedded).
    sample = sorted(keep)[:: max(1, len(keep) // max(1, args.check_embed))][: args.check_embed]
    added_tokens["embed"] += sum(docs[k][2] for k in sample if embed_key(MODEL, DIMENSION, "document", docs[k][0])
                                 not in prior)  # fmt: skip
    fresh = caching.embed([docs[k][0] for k in sample], model=MODEL, input_type="document",
                          output_dimension=DIMENSION, output_dtype="float")  # fmt: skip
    cosines = []
    for k, v in zip(sample, fresh.vectors, strict=True):
        a, b = np.asarray(v, dtype=np.float64), docs[k][1].astype(np.float64)
        cosines.append(float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))))
    settings = load_search_settings()
    capture = _LegCapture()
    superset: dict[str, set[UUID]] = {}
    passes: list[dict[str, list[str]]] = []
    served: Counter[str] = Counter()
    async with AsyncConnectionPool(args.dsn_api, min_size=2, max_size=2, kwargs={"autocommit": True},
                                   open=False) as pool:  # fmt: skip
        await pool.wait()
        pipe = SearchPipeline(
            PoolConnections(pool),
            QueryEmbedder(lambda: client, gate=gate, cache=QueryEmbeddingCache(max_entries=10_000, ttl_s=86_400.0)),
            Reranker(lambda: client, gate=gate, settings=settings.rerank),
            settings=settings,
            lexical=_Capturing(SqlLexicalRetriever(settings.lexical), capture, "lexical"),
            dense=_Capturing(SqlDenseRetriever(settings.dense), capture, "dense"),
        )
        ledger = SpendLedger()
        texts = dict(queries)
        # The superset first, so the pipeline's own rerank calls below are answered from it.
        for query_id, text in queries:
            capture.ids = {"lexical": [], "dense": []}
            result = await pipe.search(SearchRequest(text, mode="hybrid"))
            await ledger.record(pool.connection, list(result.calls))
            superset[query_id] = set(capture.ids["lexical"]) | set(capture.ids["dense"])
            async with pool.connection() as conn:
                inputs = await read_inputs(conn, sorted(superset[query_id]))
            rendered = sorted({rerank_text(doc, tokenizer) for doc in inputs.values()})
            q_tokens = tokenizer.counts([texts[query_id]])[0]
            new = [n for d, n in zip(rendered, tokenizer.counts(rendered), strict=True)
                   if rerank_key(RERANK_MODEL, texts[query_id], d) not in prior]  # fmt: skip
            added_tokens["rerank"] += sum(q_tokens + n for n in new)
            for start in range(0, len(rendered), RERANK_CHUNK):
                client.rerank(texts[query_id], rendered[start : start + RERANK_CHUNK], model=RERANK_MODEL)
        for _ in range(2):
            ranked: dict[str, list[str]] = {}
            for query_id, text in queries:
                result = await pipe.search(SearchRequest(text, mode="hybrid"))
                await ledger.record(pool.connection, list(result.calls))
                served[f"{result.served}{'+rerank' if result.reranked else ''}"] += 1
                ranked[query_id] = [str(i) for i in result.ids]
            passes.append(ranked)
    vectors: dict[str, np.ndarray] = {}
    for url_key in sorted(docs):  # documents sharing an input share its key: the first url_key's vector is kept
        vectors.setdefault(embed_key(MODEL, DIMENSION, "document", docs[url_key][0]), docs[url_key][1])
    kinds = dict.fromkeys(vectors, "document")
    query_keys = sorted(k for k in used.vectors if k not in vectors)
    missing = [k for k in query_keys if k not in caching.vectors]
    for k in query_keys:
        if k in caching.vectors:
            vectors[k] = np.asarray(caching.vectors[k], dtype=np.float16)
            kinds[k] = "query"
    vectors_sha = write_vectors(args.vectors, vectors, kinds)
    scores = {k: caching.scores[k] for k in sorted(used.scores)}
    body = {"model": RERANK_MODEL, "key": "sha256(model, query, rerank text)", "scores": scores}
    args.rerank.write_text(json.dumps(body, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    identical = passes[0] == passes[1]
    # A third pass answered only from the files just written: the recordings cover every call the search makes.
    replay = ReplayOnly(read_vectors(args.vectors), scores)
    async with AsyncConnectionPool(args.dsn_api, min_size=1, max_size=2, kwargs={"autocommit": True},
                                   open=False) as pool:  # fmt: skip
        await pool.wait()
        replay_pipe = SearchPipeline(
            PoolConnections(pool),
            QueryEmbedder(lambda: replay, gate=gate, cache=QueryEmbeddingCache(max_entries=10_000, ttl_s=86_400.0)),
            Reranker(lambda: replay, gate=gate, settings=settings.rerank),
            settings=settings,
        )
        replayed: dict[str, list[str]] = {}
        replay_served: Counter[str] = Counter()
        for query_id, text in queries:
            result = await replay_pipe.search(SearchRequest(text, mode="hybrid"))
            replay_served[f"{result.served}{'+rerank' if result.reranked else ''}"] += 1
            replayed[query_id] = [str(i) for i in result.ids]
    replay_identical = replayed == passes[0]
    report = {
        "banner": golden.BANNER, "snapshot": "S1", "slice_sha256": searchruns.file_sha256(args.slice),
        "manifest_sha256": sliced["manifest_sha256"], "watermark": sliced["watermark"],
        "voyage_training_opt_out_at": opt_out_at, "started": started,
        "finished": clock.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "provenance": {"embedding_model": MODEL, "dimensions": DIMENSION, "rerank_model": RERANK_MODEL,
                       "input_builder_sha256": {name: searchruns.file_sha256(REPO / "es" / "ingest" / name)
                                                for name in ("texts.py", "embed.py", "tokenizer.py")},
                       "search_config_sha256": searchruns.file_sha256(SEARCH_FILE),
                       "commit": _commit(REPO)},
        "documents": len(keep), "queries": len(queries),
        "vectors": {"documents": sum(1 for v in kinds.values() if v == "document"),
                    "queries": sum(1 for v in kinds.values() if v == "query"), "missing_queries": missing,
                    "dtype": "float16", "sha256": vectors_sha, "file": args.vectors.name},
        "token_check": {"documents": len(docs),
                        "local_minus_reported": {str(k): token_gap[k] for k in sorted(token_gap)},
                        "note": "the model tokenizer counts a few more tokens than Voyage reports; not a text check"},
        "embed_check": {"documents": len(sample), "min_cosine": min(cosines) if cosines else None},
        "rerank": {"pairs": len(scores), "superset_pairs": sum(len(v) for v in superset.values()),
                   "file": args.rerank.name, "sha256": searchruns.file_sha256(args.rerank)},
        "passes": {"identical_ranked_ids": identical, "served": dict(served),
                   "replay_only_identical": replay_identical, "replay_served": dict(replay_served)},
        "voyage": {"this_run": {"calls": caching.calls, "tokens": caching.tokens},
                   "added_over_prior": {"vectors": sum(1 for k in used.vectors if k not in prior),
                                        "scores": sum(1 for k in used.scores if k not in prior),
                                        "tokens_upper_bound": added_tokens,
                                        "usd_upper_bound": round(sum(added_tokens.values()) * 0.02 / 1e6, 4),
                                        "prior_caches": [p.name for p in args.prior_cache]}},
        "where": "vectors, scores and the slice manifest in eval/fixtures/ci (no text); the slice database outside git",
    }  # fmt: skip
    args.report.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"ci-slice record: {len(vectors)} vectors ({len(query_keys)} queries, {len(missing)} missing), "
        f"{len(scores)} rerank scores; two passes identical: {identical}; replay-only identical: {replay_identical}; "
        f"min cosine {report['embed_check']['min_cosine']}; Voyage {caching.calls} calls, {caching.tokens} tokens"
    )
    ok = identical and replay_identical and not missing and bool(cosines) and min(cosines) > CHECK_COSINE
    return 0 if ok else 1


RUN_STEPS = {"select": _select, "db": _db, "record": _record, "verify": _verify}
