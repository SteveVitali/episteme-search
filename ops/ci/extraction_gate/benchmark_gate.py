"""The extraction benchmark gate per config_id (RS3.11 D2; REQ-EXTRACT-34, REQ-EVAL-58, REQ-EXTRACT-50; ADR-0523 d3).

    benchmark_gate.py --bench DIR --out DIR [--committed DIR]

For every config_id in configs.json, the image's own `extractor.extract` runs over the pinned benchmark's pages (each
with its ground-truth url, as the processor passes the canonical url) and the benchmark's own evaluate.py scores the
bodies (its bootstrap seeded from gate.json). PASS needs mean F1 >= mean_f1_floor AND at most
max_share_below_page_floor of the pages under page_f1_floor (gate.json; fixed before any run). One P7 GateResult per
config_id (com.episteme.eval.GateResult's JSON, `parameter_id` = the config_id) is written to --out and printed, with
the benchmark commit, the extractor version and the JSON-LD/OpenGraph field-agreement diagnostic in its notes. With
--committed, each declared config_id also needs exactly one committed result recording the same measurement.
Exit 0: every config passes (and matches) · 1: a floor or a match fails · 2: an error. CI runs it in the image with
networking disabled (ci.yml extraction-gate), after fetch_benchmark.sh.
"""
import argparse
import gzip
import hashlib
import json
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

from lxml import html as lxml_html

sys.path.insert(0, os.environ.get("APP_DIR", "/app"))
import extractor  # noqa: E402  (the image's own code, as it serves)

GATE = json.loads((Path(__file__).resolve().parent / "gate.json").read_text(encoding="utf-8"))
FIELDS = ("title", "author", "date")
MEASURED = ("gate_id", "gate_version", "golden_set_version", "metric_name_version", "model_version_under_test",
            "value", "verdict", "parameter_id")


def page_f1(evaluate, tp, fp, fn):
    p, r = evaluate.precision_score(tp, fp, fn), evaluate.recall_score(tp, fp, fn)
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


def verdict(mean_f1, share_below):
    ok = mean_f1 >= GATE["mean_f1_floor"] and share_below <= GATE["max_share_below_page_floor"]
    return "PASS" if ok else "FAIL"


def declared(html):
    """{field: [values]} a page declares in JSON-LD (an *Article object) and OpenGraph/meta tags."""
    try:
        tree = lxml_html.fromstring(html)
    except (ValueError, lxml_html.etree.ParserError):
        return {f: [] for f in FIELDS}
    meta = lambda attr, name: tree.xpath(f"//meta[@{attr}='{name}']/@content")  # noqa: E731
    out = {"title": meta("property", "og:title"), "author": meta("name", "author") + meta("property", "article:author"),
           "date": meta("property", "article:published_time")}
    for raw in tree.xpath("//script[@type='application/ld+json']/text()"):
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        objs = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for obj in (o for o in objs if isinstance(o, dict) and "Article" in str(o.get("@type", ""))):
            authors = obj.get("author") if isinstance(obj.get("author"), list) else [obj.get("author")]
            out["title"].append(obj.get("headline"))
            out["date"].append(obj.get("datePublished"))
            out["author"] += [a.get("name") if isinstance(a, dict) else a for a in authors]
    return {f: [v for v in vs if isinstance(v, str) and v.strip()] for f, vs in out.items()}


def agreement(field, extracted, values):
    """F16's field_agreement vocabulary for one field: agree · disagree · single_source (one side only) · absent."""
    if not values or not extracted:
        return "single_source" if values or extracted else "absent"
    norm = lambda s: " ".join(s.split()).casefold()  # noqa: E731
    got = norm(extracted)
    same = (lambda v: norm(v)[:10] == got[:10]) if field == "date" else (lambda v: norm(v) in got or got in norm(v))
    return "agree" if any(same(v) for v in values) else "disagree"


def measure(config_id, bench, evaluate, truth):
    pred = {}
    diag = {f: dict.fromkeys(("agree", "disagree", "single_source", "absent"), 0) for f in FIELDS}
    for page in sorted((bench / "html").glob("*.html.gz")):
        key = page.name.split(".")[0]
        html = gzip.open(page, "rt", encoding="utf8").read()
        result = extractor.extract({"html": html, "url": truth[key].get("url"), "config_id": config_id})
        pred[key] = {"articleBody": result["text"] or ""}
        values = declared(html)
        for f in FIELDS:
            diag[f][agreement(f, result[f], values[f])] += 1
    random.seed(GATE["bootstrap"]["seed"])
    metrics = evaluate.evaluate(truth, pred, GATE["bootstrap"]["samples"])
    below = sum(page_f1(evaluate, *t) < GATE["page_f1_floor"] for t in metrics["tp_fp_fns"])
    return metrics, below, len(pred), diag


def gate_result(config_id, metrics, below, pages, diag, run_id, now):
    bench, params = GATE["benchmark"], extractor.CONFIGS[config_id]
    share = below / pages
    notes = {"benchmark": f"{bench['repo']}@{bench['commit']}", "benchmark_files_sha256": bench["files_sha256"],
             "scored_by": "the benchmark's own evaluate.py at that commit", "pages": pages,
             "pages_below_page_floor": below, "share_below_page_floor": share,
             **{k: GATE[k] for k in ("mean_f1_floor", "page_f1_floor", "max_share_below_page_floor", "bootstrap")},
             "precision": metrics["precision"], "recall": metrics["recall"], "f1_bootstrap_sd": metrics["f1_std"],
             "config_params": params,
             "config_params_sha256": hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest(),
             "field_agreement": {"diagnostic": "JSON-LD/OpenGraph vs the sidecar's metadata; never gating", **diag}}
    version = extractor.EXTRACTOR_VERSION
    return {"gate_id": GATE["gate_id"], "gate_version": GATE["gate_version"],
            "golden_set_version": GATE["golden_set_version"], "metric_name_version": GATE["metric_name_version"],
            "model_version_under_test": version, "value": metrics["f1"], "verdict": verdict(metrics["f1"], share),
            "evaluated_at": now, "run_id": run_id, "evaluator": "ci", "notes": json.dumps(notes, sort_keys=True),
            "provenance": {"method": "extraction_benchmark_gate", "retrieved_at": now, "source_id": None,
                           "source_version": None, "model_version": version, "prompt_version": None,
                           "tool_version": f"article-extraction-benchmark/evaluate.py@{bench['commit']}",
                           "run_id": run_id, "agent": "sidecar/extraction/benchmark_gate.py", "derived_from": []},
            "parameter_id": config_id}


def measured(record):
    """The fields a re-run must reproduce: all but the run's identity and the diagnostic (htmldate may read the clock)."""
    notes = {k: v for k, v in json.loads(record.get("notes") or "{}").items() if k != "field_agreement"}
    return {**{k: record.get(k) for k in MEASURED}, "notes": notes}


def mismatches(results, committed_dir):
    """Why the committed GateResults do not record this run's measurement: per declared config_id, and any committed
    result for a config_id that is not declared (it could otherwise bind with no CI run behind it)."""
    committed = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(committed_dir).glob("*.json"))]
    declared_ids = {r["parameter_id"] for r in results}
    out = [f"{c.get('parameter_id')}: a committed GateResult for an undeclared config_id"
           for c in committed if c.get("parameter_id") not in declared_ids]
    for r in results:
        same = [c for c in committed if c.get("parameter_id") == r["parameter_id"]]
        if len(same) != 1:
            out.append(f"{r['parameter_id']}: {len(same)} committed GateResults (need exactly one)")
        else:
            got, want = measured(same[0]), measured(r)
            out += [f"{r['parameter_id']}: committed {k} differs" for k in want if got[k] != want[k]]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bench", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--committed", type=Path)
    a = ap.parse_args(argv)
    sys.path.insert(0, str(a.bench))
    import evaluate  # the benchmark's own scorer, from the fetched, hash-checked commit
    truth = json.loads((a.bench / "ground-truth.json").read_text(encoding="utf-8"))
    clock = datetime.now(timezone.utc)
    now, stamp = clock.strftime("%Y-%m-%dT%H:%M:%SZ"), clock.strftime("%Y%m%dT%H%M%SZ")
    run = os.environ.get("GITHUB_RUN_ID")
    results = []
    for config_id in sorted(extractor.CONFIGS):
        run_id = (f"gh-{run}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}" if run else f"local-{stamp}") + f"-{config_id}"
        metrics, below, pages, diag = measure(config_id, a.bench, evaluate, truth)
        r = gate_result(config_id, metrics, below, pages, diag, run_id, now)
        (a.out / f"{run_id}.json").write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8")
        print(f"{config_id}: {r['verdict']} mean F1 {r['value']:.4f} (floor {GATE['mean_f1_floor']}), "
              f"{below}/{pages} pages below {GATE['page_f1_floor']} (ceiling {GATE['max_share_below_page_floor']:.0%})")
        print(json.dumps(r))
        results.append(r)
    problems = [f"{r['parameter_id']}: FAIL" for r in results if r["verdict"] != "PASS"]
    problems += mismatches(results, a.committed) if a.committed else []
    for p in problems:
        print(f"extraction-gate: {p}", file=sys.stderr)
    return 1 if problems or not results else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:  # an error is exit 2, never a pass
        print(f"extraction-gate: error: {e!r}", file=sys.stderr)
        sys.exit(2)
