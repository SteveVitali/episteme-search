#!/usr/bin/env python3
"""episteme-search capacity and cost worksheet (ledger rows D2 and F3, notes 13_D2 and 18_F3).

Reads assumptions.csv beside this file and writes output.md beside it. Standard library only (Python 3.8+).

    python3 worksheet.py            regenerate output.md
    python3 worksheet.py --check    exit 1 if output.md differs from what the CSV produces (for CI)

Every input lives in assumptions.csv with its unit, evidence class and source. Nothing here is a hidden constant
except unit conversions and the sweep points, which are listed in the output.
"""
import csv
import hashlib
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CSV_PATH = HERE / "assumptions.csv"
OUT_PATH = HERE / "output.md"
FIELDS = ["name", "value", "unit", "evidence", "source", "low", "high", "note"]
CLASSES = ("measured", "documented", "derived", "assumed")
GB = 1e9
GIB = float(2 ** 30)
MIB = float(2 ** 20)
CLAUDE_CHARS_PER_TOKEN = 2.82  # 09_C4 F2 (measured); only sizes request payloads for egress


# ----------------------------------------------------------------------------------------------------------------
# Loading


def load():
    rows = {}
    with CSV_PATH.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != FIELDS:
            raise SystemExit("assumptions.csv header must be: " + ",".join(FIELDS))
        for line, row in enumerate(reader, start=2):
            name = row["name"]
            if name in rows:
                raise SystemExit("duplicate input %r on line %d" % (name, line))
            if row["evidence"] not in CLASSES:
                raise SystemExit("bad evidence class %r on line %d" % (row["evidence"], line))
            if not row["source"]:
                raise SystemExit("input %r has no source" % name)
            rows[name] = {
                "value": float(row["value"]),
                "low": float(row["low"]) if row["low"] else None,
                "high": float(row["high"]) if row["high"] else None,
                "unit": row["unit"],
                "evidence": row["evidence"],
                "source": row["source"],
            }
    return rows


# ----------------------------------------------------------------------------------------------------------------
# Formatting


def usd(x, nd=2):
    return ("-$%s" if x < 0 else "$%s") % format(abs(x), ",.%df" % nd)


def num(x, nd=0):
    return format(x, ",.%df" % nd)


def pct(x, nd=0):
    return format(100.0 * x, ".%df" % nd) + "%"


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


# ----------------------------------------------------------------------------------------------------------------
# The model


def days_per_month(p):
    return p["hours_per_month"] / 24.0


def corpus(p):
    return p["docs_per_day"] * p["window_days"]


def per_doc_items(p):
    """Bytes per document by object, with the cache tier each belongs to (hot, warm, cold)."""
    f = p["full_text_share"]
    t = 1.0 - f
    st_heap = p["search_text_row_base_b"] + f * p["tsv_head_full_b"] + t * 2.0 * p["tsv_head_teaser_b"]
    return [
        ("`documents` heap (metadata)", p["meta_heap_b"], "warm", "06_C1 F1"),
        ("`documents` indexes", p["meta_idx_b"], "hot", "06_C1 F1"),
        ("`document_texts` body (full text only)", f * p["body_text_b"], "cold", "06_C1 F2 x full-text share"),
        ("syndication groups", p["syndication_b"], "cold", "06_C1"),
        ("`search_docs` heap (filters + 1,024-bit code)", p["search_docs_heap_b"], "hot", "13_D2 F1"),
        ("`search_docs` indexes", p["search_docs_idx_b"], "hot", "13_D2 F1"),
        ("`search_text` heap (inline head vector)", st_heap, "hot", "13_D2 F1"),
        ("`search_text` B-trees", p["search_text_btree_b"], "hot", "13_D2 F1"),
        ("GIN on `tsv`", p["gin_tsv_b"], "hot", "07_C2 section 6"),
        ("`tsv` TOAST (full text only)", f * p["tsv_toast_full_b"], "cold", "13_D2 F1 x full-text share"),
        ("`doc_embeddings` (`halfvec(1024)`)", p["doc_emb_b"], "warm", "13_D2 F1"),
    ]


def storage(p):
    n = corpus(p)
    items = per_doc_items(p)
    per_doc = sum(b for _, b, _, _ in items)
    hot_b = sum(b for _, b, t, _ in items if t == "hot")
    meta_heap_b = p["meta_heap_b"]
    corpus_bytes = n * per_doc * p["bloat_factor"]
    dedup = p["docs_per_day"] * p["dedup_keep_days"] * p["dedup_sketch_b"]
    ops_parts = [
        ("`usage_events`", p["calls_per_day"] * p["usage_keep_days"] * p["usage_event_b"]),
        ("`spend_calls`", (p["ask_turns_per_day"] + p["summaries_per_day"]) * p["spend_keep_days"] * p["spend_call_b"]),
        ("`summaries` (cached, kept with the document)", p["summaries_per_day"] * p["window_days"] * p["summary_row_b"]),
        ("`monitors` and `monitor_matches`", p["monitors_total"] * (
            p["monitor_b"] + p["matches_per_monitor_day"] * p["match_keep_days"] * p["monitor_match_b"])),
        ("`search_sets` (UNLOGGED)", (p["search_first_pages_per_day"] + p["similar_first_pages_per_day"])
         / 1440.0 * p["search_set_lifetime_min"] * p["search_set_b"]),
        ("dedup sketches", dedup),
        ("other operational tables", p["ops_other_gb"] * GB),
    ]
    ops = sum(b for _, b in ops_parts)
    wal = p["wal_temp_gb"] * GB
    disk_needed = corpus_bytes + ops + wal
    need_gib = disk_needed / GIB
    provision = max(p["data_disk_min_gb"], math.ceil(need_gib / p["disk_alert_share"] / 10.0) * 10.0)
    hot = n * hot_b
    cache = p["usable_cache_gb"] * GB
    leftover = max(0.0, cache - hot)
    emb_cached = min(1.0, leftover / (n * p["doc_emb_b"])) if n else 1.0
    fixed_ops = ops + wal
    max_docs_cache = p["usable_cache_gb"] * GB / hot_b
    max_docs_disk = (p["data_disk_min_gb"] * GIB * p["disk_alert_share"] - fixed_ops) / (per_doc * p["bloat_factor"])
    return {
        "n": n, "items": items, "per_doc": per_doc, "hot_b": hot_b, "corpus_bytes": corpus_bytes,
        "ops_parts": ops_parts, "ops": ops, "wal": wal, "disk_needed": disk_needed, "need_gib": need_gib,
        "provision_gib": provision, "hot": hot, "warm_meta": n * meta_heap_b,
        "emb_cached": emb_cached, "max_docs_cache": max_docs_cache, "max_docs_disk": max_docs_disk,
        "hot_with_meta": n * (hot_b + meta_heap_b),
    }


def hot_bound(p, meta_idx_warm=False, gin=None, head_words=120.0):
    """Hot bytes per document and the largest corpus whose hot set fits the 8 GB cache, under one lever set."""
    q = dict(p)
    if gin is not None:
        q["gin_tsv_b"] = gin
    q["tsv_head_full_b"] = p["tsv_head_teaser_b"] + (p["tsv_head_full_b"] - p["tsv_head_teaser_b"]) * head_words / 120.0
    hb = storage(q)["hot_b"] - (p["meta_idx_b"] if meta_idx_warm else 0.0)
    return hb, p["usable_cache_gb"] * GB / hb


def ladder(p, gin_low):
    """Q-43: as designed, then C2's three levers, then a shorter window (the VM shape never changes)."""
    cache = p["usable_cache_gb"] * GB
    hb = storage(p)["hot_b"]
    lb = hot_bound(p, True, gin_low, 60.0)[0]
    n = corpus(p)
    if n * hb <= cache:
        step, window, per_doc = "fits as designed", p["window_days"], hb
    elif n * lb <= cache:
        step, window, per_doc = "C2's levers", p["window_days"], lb
    else:
        w = p["hot_target_gb"] * GB / (lb * p["docs_per_day"])
        window = min(p["window_days"], math.floor(w / p["window_step_days"]) * p["window_step_days"])
        step, per_doc = ("levers, then a shorter window" if window >= p["window_floor_days"]
                         else "below the floor: operator"), lb
    return {"step": step, "window": window, "served": p["docs_per_day"] * window,
            "hot": p["docs_per_day"] * window * per_doc, "hb": hb, "lb": lb}


def memory(p):
    parts = [
        ("Kernel, OS, Docker, Ops Agent", p["mem_os_mib"], "06_C1 (assumed)"),
        ("Caddy", p["mem_caddy_mib"], "06_C1 (assumed)"),
        ("API, 2 uvicorn workers", p["mem_api_mib"], "06_C1 F7"),
        ("Worker + extraction child", p["mem_worker_mib"], "06_C1 F7"),
        ("Postgres `shared_buffers`", p["mem_shared_buffers_mib"], "06_C1 D2"),
        ("Postgres backends, autovacuum", p["mem_backends_mib"], "06_C1"),
    ]
    used = sum(m for _, m, _ in parts)
    page_cache = p["mem_total_mib"] - used
    return parts, used, page_cache


def cpu(p, base):
    f = p["vm_cpu_factor"]
    docs_per_file = base["docs_per_day"] / base["files_per_day"]
    files = p["docs_per_day"] / docs_per_file
    allow = p["docs_per_day"] * p["allowlisted_per_admitted"]
    ingest = (files * p["cpu_per_file_s"] + allow * p["cpu_per_allowlisted_ms"] / 1000.0) * f
    db = p["docs_per_day"] * p["db_cpu_ms_per_doc"] / 1000.0 * f
    mon = p["monitors_total"] / 1000.0 * p["monitor_eval_cpu_s_per_1000"] * f
    searches = p["search_first_pages_per_day"] + p["similar_first_pages_per_day"] + p["ask_turns_per_day"]
    search = searches * p["search_cpu_s"]
    reads = max(0.0, p["calls_per_day"] - searches - p["summaries_per_day"]) * p["read_cpu_s"]
    total = ingest + db + mon + search + reads
    capacity = p["vcpus"] * 86400.0
    n = corpus(p)
    files_b = p["backfill_files"] * p["docs_per_day"] / base["docs_per_day"]
    bf_cpu_s = (files_b * p["cpu_per_file_s"] + n * p["allowlisted_per_admitted"] * p["cpu_per_allowlisted_ms"]
                / 1000.0) * f + n * p["db_backfill_ms_per_doc"] / 1000.0 * f
    bf_wall_h = bf_cpu_s / 3600.0 / p["usable_vcpu"]
    bf_tb = files_b * p["file_gb"] / 1000.0
    return {
        "files": files, "allow": allow, "ingest": ingest, "db": db, "monitors": mon, "search": search,
        "reads": reads, "total": total, "util": total / capacity, "bf_files": files_b, "bf_cpu_h": bf_cpu_s / 3600.0,
        "bf_wall_h": bf_wall_h, "bf_tb": bf_tb, "bf_mb_s": bf_tb * 1e6 / (bf_wall_h * 3600.0),
        "search_util": search / capacity,
    }


def embed_tokens_per_doc(p):
    f = p["full_text_share"]
    return f * p["emb_tokens_full"] + (1.0 - f) * p["emb_tokens_teaser"]


def voyage(p, tok_doc=None):
    dpm = days_per_month(p)
    price = p["voyage_usd_per_mtok"] / 1e6
    tok_doc = embed_tokens_per_doc(p) if tok_doc is None else tok_doc
    n = corpus(p)
    bf_tok = n * tok_doc
    free_e = p["voyage_embed_free_mtok"] * 1e6
    bf_paid = max(0.0, bf_tok - free_e)
    embed_tok = p["docs_per_day"] * (1.0 + p["re_embed_share"]) * tok_doc * dpm
    reranked_day = p["search_first_pages_per_day"] * p["voyage_search_share"] + p["ask_turns_per_day"]
    rerank_tok = reranked_day * p["rerank_tokens_per_search"] * dpm
    query_tok = reranked_day * (1.0 - p["query_cache_hit"]) * p["query_emb_tokens"] * dpm
    return {
        "tok_doc": tok_doc, "bf_tok": bf_tok, "bf_paid_tok": bf_paid, "bf_usd": bf_paid * price,
        "bf_list_usd": bf_tok * price, "embed_tok": embed_tok, "embed_usd": embed_tok * price,
        "reranked_day": reranked_day, "rerank_tok": rerank_tok, "rerank_usd": rerank_tok * price,
        "rerank_per_search_usd": p["rerank_tokens_per_search"] * price,
        "query_tok": query_tok, "query_usd": query_tok * price,
        "demand_usd": (embed_tok + rerank_tok + query_tok) * price,
        "rerank_free_days": (p["voyage_rerank_free_mtok"] * 1e6 / (reranked_day * p["rerank_tokens_per_search"])
                             if reranked_day else float("inf")),
        "free_left_after_bf": max(0.0, free_e - bf_tok),
        "cold_path_usd": bf_tok * price,
    }


def claude_call(p, uncached_in, out, hit):
    s = p["sys_prompt_tokens"]
    sys_cost = s * (hit * p["claude_cache_read_usd_mtok"] + (1.0 - hit) * p["claude_cache_write_usd_mtok"])
    return (sys_cost + uncached_in * p["claude_input_usd_mtok"] + out * p["claude_output_usd_mtok"]) / 1e6


def claude(p, effort="low", hit=None):
    hit = p["cache_hit_rate"] if hit is None else hit
    am = {"low": 1.0, "medium": p["ask_medium_mult"], "high": p["ask_high_mult"]}[effort]
    sm = {"low": 1.0, "medium": p["summary_medium_mult"], "high": p["summary_high_mult"]}[effort]
    ask_in = p["ask_input_tokens_6k"] * p["ask_pack_budget"] / 6000.0
    ask_typ = claude_call(p, ask_in, p["ask_output_tokens"], hit) * am
    ask_sent = claude_call(p, ask_in, p["ask_sentinel_output_tokens"], hit)
    s = p["ask_sentinel_share"]
    ask_exp = (1.0 - s) * ask_typ + s * ask_sent
    sum_exp = claude_call(p, p["summary_input_tokens"], p["summary_output_tokens"], hit) * sm
    sp = p["sys_prompt_tokens"]
    ask_res = (p["claude_cache_write_usd_mtok"] * sp + p["claude_input_usd_mtok"] * (p["ask_max_request_tokens"] - sp)
               + p["claude_output_usd_mtok"] * p["ask_max_tokens"]) / 1e6
    sum_res = (p["claude_cache_write_usd_mtok"] * sp + p["claude_input_usd_mtok"] * p["summary_max_input_tokens"]
               + p["claude_output_usd_mtok"] * p["summary_max_tokens"]) / 1e6
    dpm = days_per_month(p)
    demand = (p["ask_turns_per_day"] * ask_exp + p["summaries_per_day"] * sum_exp) * dpm
    return {
        "ask_typ": ask_typ, "ask_sent": ask_sent, "ask_exp": ask_exp, "sum_exp": sum_exp,
        "ask_warm": claude_call(p, ask_in, p["ask_output_tokens"], 1.0) * am,
        "ask_cold": claude_call(p, ask_in, p["ask_output_tokens"], 0.0) * am,
        "sum_warm": claude_call(p, p["summary_input_tokens"], p["summary_output_tokens"], 1.0) * sm,
        "sum_cold": claude_call(p, p["summary_input_tokens"], p["summary_output_tokens"], 0.0) * sm,
        "ask_res": ask_res, "sum_res": sum_res, "demand": demand,
    }


VM_OPTIONS = [
    ("e2-standard-2 on demand (ruled: Q-26, Q-54)", "ondemand"),
    ("rejected: e2-standard-2, 1-year flexible CUD", "flex1y"),
    ("rejected: e2-standard-2, 1-year E2 resource CUD", "res1y"),
    ("rejected: e2-standard-2, 3-year E2 resource CUD", "res3y"),
    ("rejected: e2-highmem-2 on demand (Q-43)", "hm2"),
]


def vm_price(p, option):
    h = p["hours_per_month"]
    return {
        "ondemand": p["vm_e2s2_ondemand_usd_h"] * h,
        "flex1y": p["vm_e2s2_flex1y_usd_month"],
        "res1y": p["vm_e2s2_res1y_usd_h"] * h,
        "res3y": p["vm_e2s2_res3y_usd_h"] * h,
        "hm2": p["vm_e2hm2_ondemand_usd_month"],
    }[option]


def fixed_lines(p, hi, option, st, vo, cl):
    """GCP, edge and other fixed lines: (label, expected, high, basis)."""
    dpm = days_per_month(p)
    vm = vm_price(p, option)
    disks = (p["boot_disk_gb"] + st["provision_gib"]) * p["pd_balanced_usd_gib"]
    snap_e = (st["need_gib"] * p["snapshot_base_share"] + p["snapshot_churn_gib_day"] * p["snapshot_keep_days"])
    snap_h = (st["need_gib"] * p["snapshot_base_share"] + hi["snapshot_churn_gib_day"] * p["snapshot_keep_days"])
    claude_bytes = (p["ask_turns_per_day"] * p["ask_input_tokens_6k"] + p["summaries_per_day"]
                    * p["summary_input_tokens"]) * CLAUDE_CHARS_PER_TOKEN
    egress_b = (p["calls_per_day"] * p["resp_kb_per_call"] * 1e3
                + vo["reranked_day"] * 50.0 * p["rerank_doc_kb"] * 1e3
                + p["docs_per_day"] * p["embed_doc_kb"] * 1e3
                + p["monitors_total"] * p["matches_per_monitor_day"] * p["webhook_kb_per_match"] * 1e3
                + claude_bytes) * dpm
    egress_gib = egress_b / GIB
    egress_e = max(0.0, egress_gib - p["egress_free_gib"]) * p["egress_usd_gib"]
    egress_h = max(0.0, egress_gib - hi["egress_free_gib"]) * p["egress_usd_gib"]
    log_gib = p["calls_per_day"] * p["log_bytes_per_call"] * dpm / GIB
    log_usd = max(0.0, log_gib - p["logging_free_gib"]) * p["logging_usd_gib"]
    lines = [
        ("VM " + dict((k, v) for v, k in VM_OPTIONS)[option], vm, vm, "12_D1 F6"),
        ("Disks: boot %d + data %d GiB pd-balanced" % (p["boot_disk_gb"], st["provision_gib"]), disks, disks,
         "12_D1 F8; data disk sized here"),
        ("Static IPv4", p["static_ip_usd_month"], p["static_ip_usd_month"], "12_D1 F8"),
        ("Snapshots (%.0f / %.0f GiB)" % (snap_e, snap_h), snap_e * p["snapshot_usd_gib"],
         snap_h * p["snapshot_usd_gib"], "12_D1 F8; churn assumed"),
        ("Backup and control buckets", p["buckets_usd_month"], p["buckets_usd_month"], "12_D1"),
        ("Artifact Registry", p["artifact_registry_usd_month"], hi["artifact_registry_usd_month"], "12_D1"),
        ("Secret Manager", p["secret_manager_usd_month"], hi["secret_manager_usd_month"], "12_D1"),
        ("Logging (%.1f GiB a month)" % log_gib, log_usd, log_usd, "12_D1 F9"),
        ("Monitoring metrics", p["monitoring_usd_month"], hi["monitoring_usd_month"], "12_D1"),
        ("Alert policies (from 2027-09-01)", p["alerting_usd_month"], p["alerting_usd_month"], "12_D1 F9"),
        ("Egress, Standard tier (%.1f GiB a month)" % egress_gib, egress_e, egress_h, "12_D1 F8"),
        ("Capper function and Pub/Sub", p["capper_usd_month"], hi["capper_usd_month"], "12_D1"),
        ("Edge: Caddy and Let's Encrypt, no Cloudflare", p["edge_usd_month"], p["edge_usd_month"], "ledger Q-61"),
    ]
    other = [
        ("DMCA designation ($6 every 3 years)", p["dmca_usd_month"], p["dmca_usd_month"], "05_B2 F2"),
        ("Monthly restore drill", p["restore_drill_usd_month"], p["restore_drill_usd_month"], "12_D1 D11"),
        ("GitHub Actions (within the included $12)", p["github_actions_usd_month"], p["github_actions_usd_month"],
         "12_D1 F13"),
    ]
    gcp_e = sum(e for _, e, _, _ in lines)
    gcp_h = sum(h for _, _, h, _ in lines)
    oth = sum(e for _, e, _, _ in other)
    return {"lines": lines, "other": other, "gcp_e": gcp_e, "gcp_h": gcp_h, "other_usd": oth,
            "egress_gib": egress_gib, "log_gib": log_gib, "vm": vm}


def split(p, fx, voyage_cap):
    """llm_month is the largest step that passes three separate tests (each a different failure, never stacked)."""
    cap = p["cap_usd_month"]
    base = fx["other_usd"] + voyage_cap
    a = cap - p["headroom_min_usd"] - fx["gcp_e"] - base                      # every cap reached, headroom kept
    b = cap - fx["gcp_h"] - base                                              # every cap reached, GCP at its high
    c = (cap - fx["gcp_e"] - base) / (1.0 + p["vendor_backstop_share"])       # our ledger fails; Anthropic's limit holds
    step = p["llm_month_step_usd"]
    llm = max(0.0, math.floor(min(a, b, c) / step) * step)
    all_caps = fx["gcp_e"] + base + llm
    return {"llm": llm, "a": a, "b": b, "c": c, "headroom": cap - all_caps, "all_caps": all_caps,
            "high_caps": fx["gcp_h"] + base + llm,
            "backstop": fx["gcp_e"] + base + llm * (1.0 + p["vendor_backstop_share"]), "voyage_cap": voyage_cap}


def quotas(p, llm_month, voyage_cap, cl, vo):
    dpm = days_per_month(p)
    even = llm_month / dpm
    ask, summ = int(p["ask_daily"]), int(p["summary_daily"])
    acct = ask * cl["ask_exp"] + summ * cl["sum_exp"]
    rerank_budget_day = max(0.0, voyage_cap - vo["embed_usd"] - vo["query_usd"]) / dpm
    affordable = rerank_budget_day / vo["rerank_per_search_usd"]
    rerank_daily = int(math.floor(p["rerank_account_share"] * affordable / 50.0) * 50)
    return {
        "even": even, "ask": ask, "summary": summ, "acct_typ": acct,
        "accounts_full": even / acct if acct else 0.0, "acct_reserve": ask * cl["ask_res"] + summ * cl["sum_res"],
        "llm_day_first": math.floor(p["pacing_factor"] * llm_month / 30.0 * 100 + 1e-9) / 100.0,
        "rerank_affordable": affordable, "rerank_daily": rerank_daily,
        "asks_all": llm_month / cl["ask_exp"] if cl["ask_exp"] else 0, "sums_all": llm_month / cl["sum_exp"],
        "mix_asks": p["ask_dollar_share"] * llm_month / cl["ask_exp"],
        "mix_sums": (1 - p["ask_dollar_share"]) * llm_month / cl["sum_exp"],
    }


def stop_worst(var, limit, pacing, stopped_day):
    """Largest variable spend plus stopped-VM bill when the capper stops the VM with a share u of a 30-day month left.
    Pacing is continuous, so var * (1 - u ** pacing) is spent by then and never more than limit."""
    u = max((30.0 * stopped_day / (pacing * var)) ** (1.0 / (pacing - 1.0)), (1.0 - limit / var) ** (1.0 / pacing))
    return var * (1.0 - u ** pacing) + 30.0 * stopped_day * u


def pace(p, llm_month, demand_day, days=30):
    """One month under 09_C4 D14: llm_day = floor to a cent of pacing_factor x remaining / days left."""
    left, spent, pools, first_short = llm_month, 0.0, [], None
    for d in range(days):
        pool = min(left, math.floor(p["pacing_factor"] * left / (days - d) * 100 + 1e-9) / 100.0)
        use = min(demand_day, pool)
        if use < demand_day and first_short is None:
            first_short = d + 1
        pools.append(pool)
        left -= use
        spent += use
    return {"pools": pools, "spent": spent, "left": left, "first_short": first_short,
            "served": spent / (demand_day * days) if demand_day else 1.0}


def scenario(p, base, hi, option="ondemand", voyage_cap=None):
    st = storage(p)
    vo = voyage(p)
    cl = claude(p)
    fx = fixed_lines(p, hi, option, st, vo, cl)
    if voyage_cap is None:
        voyage_cap = float(math.ceil(vo["demand_usd"]))
    sp = split(p, fx, voyage_cap)
    qu = quotas(p, sp["llm"], voyage_cap, cl, vo)
    return {"st": st, "vo": vo, "cl": cl, "fx": fx, "sp": sp, "qu": qu, "cpu": cpu(p, base)}


# ----------------------------------------------------------------------------------------------------------------
# Report


def build(inputs):
    rows = inputs
    p = {k: v["value"] for k, v in rows.items()}
    hi = {k: (v["high"] if v["high"] is not None else v["value"]) for k, v in rows.items()}
    lo = {k: (v["low"] if v["low"] is not None else v["value"]) for k, v in rows.items()}
    hi["egress_free_gib"] = lo["egress_free_gib"]  # the cost-high case: Episteme has used the shared free tier
    base = dict(p)
    dpm = days_per_month(p)
    A = scenario(p, base, hi, "ondemand")
    vcap = A["sp"]["voyage_cap"]
    lad = ladder(p, lo["gin_tsv_b"])
    st, vo, cl, cp = A["st"], A["vo"], A["cl"], A["cpu"]
    digest = hashlib.sha256(CSV_PATH.read_bytes()).hexdigest()
    counts = {c: sum(1 for v in rows.values() if v["evidence"] == c) for c in CLASSES}

    o = []
    w = o.append
    w("# Capacity and cost worksheet: generated output")
    w("")
    w("Generated by `worksheet.py` from `assumptions.csv` (%d inputs: %s; sha256 `%s`). Do not edit by hand: change the "
      "CSV and run `python3 docs/design/capacity/worksheet.py`; `--check` fails when this file is stale. Notes 13_D2 "
      "and 18_F3 explain the decisions. Units: GB = 10^9 bytes, GiB = 2^30 bytes; a month is %d hours (%.2f days); prices are "
      "USD list prices." % (len(rows), ", ".join("%d %s" % (counts[c], c) for c in CLASSES), digest[:16],
                            p["hours_per_month"], dpm))
    w("")
    w("One configuration: the VM stays on demand (Q-26, Q-54), there is no Cloudflare (Q-61), an account gets %d Ask "
      "turns and %d summaries a day (Q-55), every document is embedded and reranked (Q-35, Q-63), and the window shortens "
      "before the VM grows (Q-43). 13_D2's phase B survives only as a rejected alternative in section 12.5. Design point: "
      "%s documents a day, %s first-page searches a day, %s Ask turns and %s summary generations a day." % (
          p["ask_daily"], p["summary_daily"], num(p["docs_per_day"]), num(p["search_first_pages_per_day"]),
          num(p["ask_turns_per_day"]), num(p["summaries_per_day"])))
    w("")

    # 1. Key results
    w("## 1. Key results")
    w("")
    qa = A["qu"]
    stop_usd = p["capper_stop_ratio"] * math.ceil(A["fx"]["gcp_e"])
    var = vcap + A["sp"]["llm"]
    w(table(["Quantity", "Value"], [
        ["Corpus (%d days)" % p["window_days"], "%s M documents" % num(st["n"] / 1e6, 2)],
        ["Data on disk; data disk provisioned", "%s GB; %d GiB" % (num(st["disk_needed"] / GB, 1), st["provision_gib"])],
        ["Hot set against usable cache", "%s GB of %s GB (%s)" % (num(st["hot"] / GB, 2), num(p["usable_cache_gb"], 1),
                                                                 lad["step"])],
        ["Largest corpus on 8 GB: as designed / with C2's levers", "%s M / %s M documents" % (
            num(p["usable_cache_gb"] * GB / lad["hb"] / 1e6, 2), num(p["usable_cache_gb"] * GB / lad["lb"] / 1e6, 2))],
        ["CPU per day (steady), share of 2 vCPU", "%s CPU-s, %s" % (num(cp["total"]), pct(cp["util"], 1))],
        ["GCP and edge, expected / high", "%s / %s" % (usd(A["fx"]["gcp_e"]), usd(A["fx"]["gcp_h"]))],
        ["`voyage_month` cap", usd(vcap, 0)],
        ["`llm_month` cap", usd(A["sp"]["llm"], 0)],
        ["`variable_month` (Voyage + LLM)", usd(var, 0)],
        ["Every cap reached; headroom", "%s; %s" % (usd(A["sp"]["all_caps"]), usd(A["sp"]["headroom"]))],
        ["Every cap reached with GCP at its high", usd(A["sp"]["high_caps"])],
        ["Every cap reached with GCP at the capper's stop", "%s (%s)" % (
            usd(stop_usd + A["fx"]["other_usd"] + var),
            "over the cap" if stop_usd + A["fx"]["other_usd"] + var > p["cap_usd_month"] else "under the cap")],
        ["Ask, expected cost per turn", usd(cl["ask_exp"], 4)],
        ["Summary, expected cost per generation", usd(cl["sum_exp"], 4)],
        ["`ask_daily` / `summary_daily` (Q-55)", "%d / %d" % (qa["ask"], qa["summary"])],
        ["One account at full LLM quota, a day", usd(qa["acct_typ"], 3)],
        ["Fully active accounts per even day", num(qa["accounts_full"], 1)],
    ]))
    w("")

    # 2. Corpus
    w("## 2. Corpus")
    w("")
    rows_c = []
    for label, q in (("low", lo), ("central", p), ("high", hi)):
        pp = dict(p)
        pp["docs_per_day"] = q["docs_per_day"]
        rows_c.append([label, num(pp["docs_per_day"]), "%s M" % num(corpus(pp) / 1e6, 2),
                       num(pp["docs_per_day"] * p["full_text_share"]),
                       num(pp["docs_per_day"] / (base["docs_per_day"] / base["files_per_day"]), 1)])
    w(table(["Case", "Documents a day", "90-day corpus", "Full-text documents a day", "CC-NEWS files a day"], rows_c))
    w("")
    w("Source: 08_C3 F2 (reconciled; replaces the wave-1 planning range 0.85-3.0 M). The high case assumes CC-NEWS "
      "returns to its November 2025 file rate. Section 12.1 sweeps to 3.0 M to show where the window shortens.")
    w("")

    # 3. Storage
    w("## 3. Storage")
    w("")
    rows_s = []
    for label, b, tier, src in st["items"]:
        rows_s.append([label, num(b), tier, num(b * st["n"] / GB, 2), src])
    rows_s.append(["**Total per document**", "**%s**" % num(st["per_doc"]), "", "**%s**" % num(st["per_doc"] * st["n"] / GB, 2), ""])
    w(table(["Object", "Bytes per document", "Cache tier", "GB at the central corpus", "Source"], rows_s))
    w("")
    rows_o = [[label, num(b / GB, 3)] for label, b in st["ops_parts"]]
    w(table(["Operational state", "GB"], rows_o))
    w("")
    w(table(["Disk line", "GB"], [
        ["Corpus tables x bloat %.2f" % p["bloat_factor"], num(st["corpus_bytes"] / GB, 1)],
        ["Operational state", num(st["ops"] / GB, 2)],
        ["WAL and temporary files", num(st["wal"] / GB, 1)],
        ["**Data on disk**", "**%s** (%s GiB)" % (num(st["disk_needed"] / GB, 1), num(st["need_gib"], 1))],
        ["Data disk to provision (alert at %s)" % pct(p["disk_alert_share"]), "%d GiB" % st["provision_gib"]],
        ["Largest corpus a %d GiB disk holds under the alert" % p["data_disk_min_gb"],
         "%s M documents" % num(st["max_docs_disk"] / 1e6, 2)],
    ]))
    w("")

    # 4. RAM
    w("## 4. RAM and the hot set")
    w("")
    parts, used, page_cache = memory(p)
    rows_m = [[lbl, num(m), src] for lbl, m, src in parts]
    rows_m.append(["Page cache (remainder)", num(page_cache), "derived"])
    rows_m.append(["**Total (e2-standard-2)**", "**%s**" % num(p["mem_total_mib"]), "12_D1 F6"])
    w(table(["Component", "MiB", "Source"], rows_m))
    w("")
    w(table(["Hot-set measure", "Value"], [
        ["Hot bytes per document (search_docs, search_text heap and B-trees, GIN, documents indexes)",
         num(st["hot_b"])],
        ["Hot set at the central corpus", "%s GB" % num(st["hot"] / GB, 2)],
        ["Plus the `documents` heap (hydration; warm)", "%s GB" % num(st["hot_with_meta"] / GB, 2)],
        ["Usable cache on 8 GB (06_C1)", "%s GB" % num(p["usable_cache_gb"], 1)],
        ["Largest corpus whose hot set fits 8 GB", "%s M documents" % num(st["max_docs_cache"] / 1e6, 2)],
        ["Share of `doc_embeddings` that fits in the cache left over", pct(st["emb_cached"])],
        ["Ladder step at the central corpus (Q-43)", lad["step"]],
    ]))
    w("")
    levers = [
        ("As designed: 120-word head, GIN budget, `documents` indexes hot", {}),
        ("`documents` indexes counted warm (ingest probes and hydration only)", {"meta_idx_warm": True}),
        ("GIN at its 1 M measurement (%s B)" % num(lo["gin_tsv_b"]), {"gin": lo["gin_tsv_b"]}),
        ("Head vector cut to 60 words (derived)", {"head_words": 60.0}),
        ("All three levers", {"meta_idx_warm": True, "gin": lo["gin_tsv_b"], "head_words": 60.0}),
        ("Downside: GIN at its post-UPDATE size (%s B)" % num(hi["gin_tsv_b"]), {"gin": hi["gin_tsv_b"]}),
    ]
    w(table(["Hot-set lever", "Hot bytes per document", "Largest corpus on 8 GB"],
            [[lbl, num(hot_bound(p, **kw)[0]), "%s M" % num(hot_bound(p, **kw)[1] / 1e6, 2)] for lbl, kw in levers]))
    w("")
    w("Ladder (Q-43; 18_F3 D2): confirm the hot set on the VM, then apply C2's three levers, then shorten `window_days` in "
      "steps of %d days until the hot set is at most %s GB. Below %d days the operator is asked. The VM stays "
      "e2-standard-2. Section 12.1 gives the window at each volume." % (
          p["window_step_days"], num(p["hot_target_gb"], 1), p["window_floor_days"]))
    w("")

    # 5. CPU
    w("## 5. CPU")
    w("")
    w(table(["Work (steady state, per day)", "CPU-s", "Basis"], [
        ["CC-NEWS adapter: %s files, %s allowlisted pages" % (num(cp["files"], 1), num(cp["allow"])),
         num(cp["ingest"]), "08_C3 F5 x VM factor %.1f" % p["vm_cpu_factor"]],
        ["Database writes, embedding and publish", num(cp["db"]), "08_C3 F12 x VM factor"],
        ["Monitor sweep (%s monitors)" % num(p["monitors_total"]), num(cp["monitors"]), "10_C5 F13 x VM factor"],
        ["Searches, similar and Ask retrieval", num(cp["search"]), "07_C2 section 7"],
        ["Reads and other calls", num(cp["reads"]), "assumed"],
        ["**Total**", "**%s** (%s of 2 vCPU)" % (num(cp["total"]), pct(cp["util"], 1)), ""],
    ]))
    w("")
    w(table(["90-day backfill", "Value"], [
        ["Files; download", "%s; %s TB" % (num(cp["bf_files"]), num(cp["bf_tb"], 2))],
        ["CPU", "%s CPU-h" % num(cp["bf_cpu_h"], 1)],
        ["Wall time at %.1f usable vCPU" % p["usable_vcpu"], "%s h" % num(cp["bf_wall_h"], 1)],
        ["Sustained download rate", "%s MB/s" % num(cp["bf_mb_s"], 1)],
        ["Wall time at VM factor %.1f / %.1f" % (lo["vm_cpu_factor"], hi["vm_cpu_factor"]),
         "%s / %s h" % (num(cp["bf_wall_h"] * lo["vm_cpu_factor"] / p["vm_cpu_factor"], 1),
                        num(cp["bf_wall_h"] * hi["vm_cpu_factor"] / p["vm_cpu_factor"], 1))],
    ]))
    w("")

    # 6. Voyage
    w("## 6. Voyage tokens and cost")
    w("")
    w(table(["Line", "Tokens", "USD", "Basis"], [
        ["Embedding input per document (full-text and teaser-only mix)", num(vo["tok_doc"]), usd(vo["tok_doc"] * p["voyage_usd_per_mtok"] / 1e6, 6),
         "07_C2 D4, F11; 08_C3 mix"],
        ["90-day backfill", "%s M" % num(vo["bf_tok"] / 1e6), "%s once (%s at list)" % (usd(vo["bf_usd"]), usd(vo["bf_list_usd"])),
         "200 M free, one-time assumed"],
        ["Embedding, steady state, a month", "%s M" % num(vo["embed_tok"] / 1e6), usd(vo["embed_usd"]),
         "free tokens used by the backfill"],
        ["Rerank: %s reranked first pages a day, every document (Q-63)" % num(vo["reranked_day"]), "%s M a month" % num(vo["rerank_tok"] / 1e6),
         usd(vo["rerank_usd"]), "07_C2 D9: %s tokens a search" % num(p["rerank_tokens_per_search"])],
        ["Rerank cost per reranked first page", num(p["rerank_tokens_per_search"]), usd(vo["rerank_per_search_usd"], 6), "07_C2 D9"],
        ["Rerank free allowance lasts", "200 M", "%s days at the design traffic" % num(vo["rerank_free_days"], 1), "one-time assumed"],
        ["Query embeddings, a month", "%s M" % num(vo["query_tok"] / 1e6, 2), usd(vo["query_usd"]), "07_C2 section 6"],
        ["Monitor query embeddings", "about 25 per create", "< $0.01", "10_C5 section 6"],
        ["**Voyage demand, a month (steady)**", "", "**%s**" % usd(vo["demand_usd"]), ""],
        ["Cold-path re-embed of the whole corpus (contingency)", "%s M" % num(vo["bf_tok"] / 1e6), usd(vo["cold_path_usd"]),
         "12_D1 D11 (it said about $16)"],
    ]))
    w("")

    # 7. Claude
    w("## 7. Claude Opus 5.5 per call")
    w("")
    w(table(["Route (effort `low`)", "Cache warm", "Cache cold", "Expected at hit rate %s" % pct(p["cache_hit_rate"]),
             "Worst case reserved"], [
        ["Ask, 6,000-token pack", usd(cl["ask_warm"], 4), usd(cl["ask_cold"], 4), usd(cl["ask_typ"], 4), usd(cl["ask_res"], 4)],
        ["Ask, sentinel reply", "", "", usd(cl["ask_sent"], 4), usd(cl["ask_res"], 4)],
        ["Ask, blended (%s sentinels)" % pct(p["ask_sentinel_share"]), "", "", "**%s**" % usd(cl["ask_exp"], 4), ""],
        ["Summary", usd(cl["sum_warm"], 4), usd(cl["sum_cold"], 4), "**%s**" % usd(cl["sum_exp"], 4), usd(cl["sum_res"], 4)],
    ]))
    w("")
    w("Basis: 09_C4 F1 prices and section 8 measured usage (calls 19, 29, 30, 33-35); reservations per 09_C4 D12. "
      "Demand at the design point: %s a month." % usd(cl["demand"]))
    w("")

    # 8. Fixed lines
    w("## 8. Fixed lines")
    w("")
    rows_f = [[la, usd(ea), usd(ha), src] for la, ea, ha, src in A["fx"]["lines"]]
    rows_f.append(["**GCP and edge**", "**%s**" % usd(A["fx"]["gcp_e"]), "**%s**" % usd(A["fx"]["gcp_h"]), ""])
    for la, ea, ha, src in A["fx"]["other"]:
        rows_f.append([la, usd(ea), usd(ha), src])
    w(table(["Line", "Expected", "High", "Source"], rows_f))
    w("")
    w("High: Episteme uses up the free tiers the billing account shares (12_D1), snapshot churn %s GiB a day." %
      num(hi["snapshot_churn_gib_day"]))
    w("")

    # 9. Split
    w("## 9. The $%d cap, split by line" % p["cap_usd_month"])
    w("")
    sp = A["sp"]
    w(table(["GCP and edge (expected)", "Other fixed", "`voyage_month`", "`llm_month`", "Headroom",
             "Every cap reached", "Same, GCP high", "Anthropic backstop case", "Tests (a) / (b) / (c)"], [
        [usd(A["fx"]["gcp_e"]), usd(A["fx"]["other_usd"]), usd(sp["voyage_cap"], 0), "**%s**" % usd(sp["llm"], 0),
         usd(sp["headroom"]), usd(sp["all_caps"]), usd(sp["high_caps"]), usd(sp["backstop"]),
         "%s / %s / %s" % (usd(sp["a"]), usd(sp["b"]), usd(sp["c"]))]]))
    w("")
    w("Rule: `voyage_month` = Voyage demand at the design point, rounded up to a dollar. `llm_month` = the largest "
      "$%d step under all three tests: (a) cap - $%d headroom - GCP expected - other - `voyage_month`; (b) cap - GCP "
      "high - other - `voyage_month`; (c) (cap - GCP expected - other - `voyage_month`) / (1 + %s), the case where our "
      "ledger fails and only Anthropic's workspace limit (`llm_month` + 10%%, 12_D1 D2) holds. `variable_month` = "
      "`voyage_month` + `llm_month`. Anthropic workspace limit: %s. Q-54 rules the $20 line; the rule gives the same." % (
          p["llm_month_step_usd"], p["headroom_min_usd"], pct(p["vendor_backstop_share"]),
          usd(sp["llm"] * (1 + p["vendor_backstop_share"]))))
    w("")
    exp_spend = A["fx"]["gcp_e"] + A["fx"]["other_usd"] + min(vo["demand_usd"], vcap) + min(cl["demand"], sp["llm"])
    bud = math.ceil(A["fx"]["gcp_e"])
    w("- Expected bill at the design point: %s (LLM demand %s against a %s cap; Voyage demand %s)." % (
        usd(exp_spend), usd(cl["demand"]), usd(sp["llm"], 0), usd(vo["demand_usd"])))
    w("- GCP budget amount (12_D1 D2, REQ-D1-34): %s, rounded up from the expected GCP line; the capper stops the VM at "
      "%s (%s x, Q-46)." % (usd(bud, 0), usd(stop_usd), num(p["capper_stop_ratio"], 1)))
    w("- One-time items outside the run rate: backfill embedding %s; LLM-judged evals during the build $20 at most "
      "(Q-27); a cold-path re-embed %s if it is ever needed (raise `voyage_month` and lower `llm_month` by the same "
      "amount that month)." % (usd(vo["bf_usd"]), usd(vo["cold_path_usd"])))
    w("")
    w("Cases against the $%d cap:" % p["cap_usd_month"])
    w("")
    oth = A["fx"]["other_usd"]
    cap = p["cap_usd_month"]
    var_at_signal = max(0.0, cap - oth - stop_usd)
    stopped_day = p["stopped_vm_usd_month"] / dpm
    cases = [
        ("Design-point demand", exp_spend),
        ("Every software cap reached, GCP expected", sp["all_caps"]),
        ("Same, GCP at its high", sp["high_caps"]),
        ("Anthropic backstop case (our LLM ledger fails), GCP expected", sp["backstop"]),
        ("Same, GCP at its high", sp["high_caps"] + p["vendor_backstop_share"] * sp["llm"]),
        ("Every software cap reached, GCP runs to the capper's stop", stop_usd + oth + var),
        ("Same, with the stopped VM's bill to the end of the month, worst day",
         stop_usd + oth + stop_worst(var, var, p["pacing_factor"], stopped_day)),
        ("Same, with `variable_month` cut to %s when the budget feed first reads 100%%, before that much is spent"
         % usd(var_at_signal), stop_usd + oth + var_at_signal),
        ("Same, with the stopped VM's bill to the end of the month, worst day",
         stop_usd + oth + stop_worst(var, var_at_signal, p["pacing_factor"], stopped_day)),
        ("Same as the stop case, with the budget amount set to $%d instead" % math.floor(
            (cap - oth - var) / p["capper_stop_ratio"]),
         p["capper_stop_ratio"] * math.floor((cap - oth - var) / p["capper_stop_ratio"]) + oth + var),
    ]
    w(table(["Case", "Month total", "Against the cap"], [
        [lbl, usd(v), ("%s under" if v <= cap else "**%s over**") % usd(abs(cap - v))] for lbl, v in cases]))
    w("")
    w("Flood egress (no edge network in front of the VM, Q-61):")
    w("")
    rows_e = []
    for g_ib in (200.0, 260.0, 300.0, 350.0, 400.0, 500.0):
        c = max(0.0, g_ib - p["egress_free_gib"]) * p["egress_usd_gib"]
        rows_e.append([num(g_ib), usd(c), usd(A["fx"]["gcp_e"] + c), usd(sp["all_caps"] + c),
                       "stopped" if A["fx"]["gcp_e"] + c >= stop_usd else ("over 100% of the budget" if
                                                                       A["fx"]["gcp_e"] + c >= bud else "")])
    w(table(["Egress in the month, GiB", "Egress cost", "GCP total", "Month total, every cap reached",
             "Capper (%s / %s)" % (usd(bud, 0), usd(stop_usd))], rows_e))
    w("")
    w("The headroom pays for %s GiB above the free tier; the capper stops the VM %s GiB above it (billing data lags by "
      "hours, so the stop is late)." % (num(sp["headroom"] / p["egress_usd_gib"]),
                                       num((stop_usd - A["fx"]["gcp_e"]) / p["egress_usd_gib"])))
    w("")

    # 10. What the LLM budget buys
    w("## 10. What the LLM budget buys")
    w("")
    q = qa
    w(table(["`llm_month`", "Even day", "`llm_day` on day 1 (x%.1f)" % p["pacing_factor"], "All Ask, a month",
             "All summaries, a month", "%s/%s mix (Ask + summaries)" % (pct(p["ask_dollar_share"]), pct(1 - p["ask_dollar_share"])),
             "Ask turns a day (all Ask)"], [
        [usd(sp["llm"], 0), usd(q["even"]), usd(q["llm_day_first"]), num(q["asks_all"]), num(q["sums_all"]),
         "%s + %s" % (num(q["mix_asks"]), num(q["mix_sums"])), num(q["asks_all"] / dpm, 1)]]))
    w("")
    w("### 10.1 Uptake and pacing at %d Asks and %d summaries an account a day" % (q["ask"], q["summary"]))
    w("")
    w("A fully active account spends %s a day (%s a month, %s of `llm_month`) and can reserve up to %s. Ten accounts at a "
      "tenth of their quota count as one. `llm_day` = floor to a cent of %.1f x remaining / days left (09_C4 D14), over a "
      "30-day month; demand is level from day to day and across the day, and reservations are ignored." % (
          usd(q["acct_typ"], 3), usd(q["acct_typ"] * dpm), pct(q["acct_typ"] * dpm / sp["llm"]),
          usd(q["acct_reserve"], 3), p["pacing_factor"]))
    w("")
    rows_u = []
    for n_acc in (1.0, 2.0, 3.0, 5.0, 10.0, 25.0, 50.0, 100.0):
        dem = n_acc * q["acct_typ"]
        pr = pace(p, sp["llm"], dem)
        days_unpaced = sp["llm"] / dem
        rows_u.append([num(n_acc), usd(dem), usd(dem * 30.0),
                       "not used up" if days_unpaced >= 30.0 else num(days_unpaced, 1),
                       pct(pr["served"]), "never" if pr["first_short"] is None else "day %d" % pr["first_short"],
                       "%s / %s / %s" % (usd(pr["pools"][0]), usd(pr["pools"][14]), usd(pr["pools"][26])),
                       "%s / %s" % (num(min(24.0, 24.0 * pr["pools"][0] / dem), 1),
                                    num(min(24.0, 24.0 * pr["pools"][14] / dem), 1)),
                       num(pr["pools"][14] / q["acct_typ"], 1), usd(pr["left"])])
    w(table(["Fully active accounts", "Demand a day", "Demand a month", "Days until `llm_month` is gone, unpaced",
             "Demand served, paced", "First day the pool runs short", "Pool on day 1 / 15 / 27",
             "Hours of service a day, day 1 / 15", "Accounts the day-15 pool serves in full", "Unspent on day 30"], rows_u))
    w("")
    w("Paced, the month never empties before day 30: a saturated month starts at %s a day and shrinks, because each day "
      "may spend %.1f times its even share of what is left. Ask stops for the day when the remainder is under its %s "
      "reservation and summaries under %s; both answer 503 `llm-budget-exhausted` until 00:00 UTC while search, contents, "
      "similar and monitors keep working." % (usd(q["llm_day_first"]), p["pacing_factor"], usd(cl["ask_res"], 3),
                                          usd(cl["sum_res"], 3)))
    w("")

    # 11. Quotas
    w("## 11. Per-feature quotas")
    w("")
    w(table(["Quota", "04_B1 placeholder", "**Value**", "Basis"], [
        ["`ask_daily`", "5", "**%d**" % qa["ask"], "ruled: Q-55"],
        ["`summary_daily`", "20", "**%d**" % qa["summary"], "ruled: Q-55"],
        ["`ask_concurrent`", "1", "1", "09_C4 D8 (kept)"],
        ["`search_daily`", "500", "500", "not cost-bound: no LLM; rerank is soft-capped below"],
        ["`rerank_daily` (soft)", "", "**%d**" % qa["rerank_daily"],
         "floor50(%s x %s affordable reranked pages a day); beyond it, `rerank-skipped`" % (
             pct(p["rerank_account_share"]), num(qa["rerank_affordable"]))],
        ["`read_daily`", "5,000", "5,000", "not cost-bound (database only)"],
        ["`rate_minute`", "60, burst 10", "60, burst 10", "11_C6 D6 (kept)"],
        ["`monitors_active`", "3", "3", "10_C5 D10; global 5,000"],
        ["`keys_active`", "3", "3", "no cost"],
    ]))
    w("")
    w(table(["Quota check", "Value"], [
        ["Even LLM day", usd(qa["even"])],
        ["Typical cost of an account at full LLM quota", "%s (%s of an even day)" % (
            usd(qa["acct_typ"], 3), pct(qa["acct_typ"] / qa["even"]))],
        ["Fully active accounts per even day", num(qa["accounts_full"], 1)],
        ["Worst-case reservations of one account in a day", "%s (%s of the day-1 pool)" % (
            usd(qa["acct_reserve"], 3), pct(qa["acct_reserve"] / qa["llm_day_first"]))],
    ]))
    w("")

    # 12-13. Sweeps
    w("## 12. Sensitivity sweeps")
    w("")

    # 12.1 corpus
    w("### 12.1 Corpus size")
    w("")
    rows = []
    for dpd in (10500.0, 11800.0, 1.5e6 / 90.0, 22500.0, 3.0e6 / 90.0):
        pp = dict(p)
        pp["docs_per_day"] = dpd
        ld = ladder(pp, lo["gin_tsv_b"])
        nominal = corpus(pp)
        pp["window_days"] = ld["window"]
        X = scenario(pp, base, hi, "ondemand", voyage_cap=None)
        rows.append([
            num(dpd), "%s M" % num(nominal / 1e6, 2), num(nominal * ld["hb"] / GB, 2), num(nominal * ld["lb"] / GB, 2),
            ld["step"], "**%d**" % ld["window"], "%s M" % num(ld["served"] / 1e6, 2), num(ld["hot"] / GB, 2),
            num(X["st"]["disk_needed"] / GB, 1), "%d" % X["st"]["provision_gib"], usd(X["vo"]["bf_usd"]),
            usd(X["vo"]["embed_usd"]), pct(X["cpu"]["util"], 1), num(X["cpu"]["bf_wall_h"]), usd(X["fx"]["gcp_e"]),
            usd(X["sp"]["voyage_cap"], 0), usd(X["sp"]["llm"], 0)])
    w(table(["Docs a day", "%d-day corpus" % p["window_days"], "Hot set as designed GB", "Hot set with the levers GB",
             "Ladder step", "Window days", "Served corpus", "Hot set served GB", "Disk GB", "Data disk GiB",
             "Backfill embed", "Embed a month", "CPU share", "Backfill h", "GCP expected", "`voyage_month`",
             "`llm_month` by the rule"], rows))
    w("")
    w("Disk is computed at the as-designed bytes. `llm_month` by the rule is what section 9's rule would give at that "
      "volume; where `voyage_month` grows, the rule lowers `llm_month` (the sum never exceeds the cap).")
    w("")

    # 12.2 traffic
    w("### 12.2 Search traffic")
    w("")
    rows = []
    for fp in (100.0, 300.0, 1000.0, 3000.0, 10000.0):
        pp = dict(p)
        pp["search_first_pages_per_day"] = fp
        pp["similar_first_pages_per_day"] = p["similar_first_pages_per_day"] * fp / p["search_first_pages_per_day"]
        pp["calls_per_day"] = p["calls_per_day"] * fp / p["search_first_pages_per_day"]
        X = scenario(pp, base, hi, "ondemand", voyage_cap=vcap)
        v = X["vo"]
        served = min(1.0, X["qu"]["rerank_affordable"] / v["reranked_day"]) if v["reranked_day"] else 1.0
        rows.append([num(fp), num(pp["calls_per_day"]), num(v["reranked_day"]), usd(v["rerank_usd"]),
                     usd(v["demand_usd"]), pct(served), pct(X["cpu"]["util"], 1), num(X["fx"]["egress_gib"], 1),
                     num(X["fx"]["log_gib"], 1), usd(X["fx"]["gcp_e"]), usd(X["fx"]["gcp_h"])])
    w(table(["First pages a day", "Calls a day", "Reranked a day", "Rerank demand a month", "Voyage demand a month",
             "Reranked under the %s cap" % usd(vcap, 0), "CPU share", "Egress GiB", "Logs GiB",
             "GCP expected", "GCP high"], rows))
    w("")

    # 12.3 answer volume
    w("### 12.3 Answer volume (summaries at twice the Ask turns)")
    w("")
    rows = []
    for asks in (5.0, 10.0, 20.0, 40.0, 80.0):
        pp = dict(p)
        pp["ask_turns_per_day"] = asks
        pp["summaries_per_day"] = 2.0 * asks
        c = claude(pp)
        rows.append([num(asks), num(2 * asks), usd(c["demand"]),
                     pct(min(1.0, A["sp"]["llm"] / c["demand"])),
                     num(min(dpm, A["sp"]["llm"] / (c["demand"] / dpm)), 1),
                     num(math.ceil(c["demand"] / 5.0) * 5.0 / 1, 0)])
    w(table(["Ask turns a day", "Summaries a day", "LLM demand a month", "Served under the cap",
             "Days the cap lasts unpaced", "`llm_month` that serves all ($)"], rows))
    w("")

    # 12.4 effort
    w("### 12.4 Effort level")
    w("")
    rows = []
    for eff in ("low", "medium", "high"):
        c = claude(p, eff)
        qA = quotas(p, A["sp"]["llm"], vcap, c, vo)
        rows.append(["`%s`" % eff, usd(c["ask_exp"], 4), usd(c["sum_exp"], 4), num(qA["asks_all"]),
                     num(qA["sums_all"]), usd(qA["acct_typ"], 3), num(qA["accounts_full"], 1)])
    w(table(["Effort", "Ask expected", "Summary expected", "Asks a month", "Summaries a month",
             "Account-day at full quota", "Fully active accounts per even day"], rows))
    w("")
    w("Effort multipliers are measured on one to two pairs each (09_C4 F3); `medium` Ask is the mean of 1.06 and 1.34.")
    w("")

    # 12.5 VM option
    w("### 12.5 VM pricing: the ruled option and the rejected alternatives")
    w("")
    rows = []
    for label, opt in VM_OPTIONS:
        X = scenario(p, base, hi, opt, voyage_cap=vcap)
        rows.append([label, usd(X["fx"]["vm"]), usd(X["fx"]["gcp_e"]), usd(X["fx"]["gcp_h"]), usd(X["sp"]["llm"], 0),
                     usd(X["sp"]["headroom"]), usd(X["sp"]["high_caps"])])
    w(table(["Option", "VM", "GCP expected", "GCP high", "`llm_month` by the rule", "Headroom",
             "Every cap reached, GCP high"], rows))
    w("")
    w("Only the first row is configured. The others are kept so that the cost of the rulings stays visible; none is a "
      "step of the ladder.")
    w("")

    # 12.6 embedding tokens
    w("### 12.6 Embedding input and tokenizer")
    w("")
    rows = []
    variants = [
        ("08_C3 template `t1` (2,000 characters)", 305.0),
        ("512-token lead at 1.2 tokens a word", None, lo["emb_tokens_full"], lo["emb_tokens_teaser"]),
        ("512-token lead at 1.3 tokens a word (central)", None, p["emb_tokens_full"], p["emb_tokens_teaser"]),
        ("512-token lead at 2.1 tokens a word", None, hi["emb_tokens_full"], hi["emb_tokens_teaser"]),
    ]
    for v in variants:
        if v[1] is not None:
            tok = v[1]
        else:
            tok = p["full_text_share"] * v[2] + (1 - p["full_text_share"]) * v[3]
        x = voyage(p, tok)
        x2 = dict(p)
        x2["docs_per_day"] = hi["docs_per_day"]
        y = voyage(x2, tok)
        rows.append([v[0], num(tok), "%s M" % num(x["bf_tok"] / 1e6), usd(x["bf_usd"]), usd(x["embed_usd"]),
                     usd(y["bf_usd"]), usd(y["embed_usd"])])
    w(table(["Input", "Tokens a document", "Backfill tokens", "Backfill USD", "Steady USD a month",
             "Backfill USD at 2.0 M", "Steady USD at 2.0 M"], rows))
    w("")

    # 12.7 Claude levers
    w("### 12.7 Claude levers: prompt-cache hit rate and pack budget")
    w("")
    rows = []
    for hit in (0.0, 0.3, 0.7, 1.0):
        for pack in (4000.0, 6000.0, 8000.0):
            pp = dict(p)
            pp["ask_pack_budget"] = pack
            c = claude(pp, "low", hit)
            rows.append([pct(hit), num(pack), usd(c["ask_exp"], 4), usd(c["sum_exp"], 4),
                         num(A["sp"]["llm"] / c["ask_exp"])])
    w(table(["Cache hit rate", "Pack budget (tokens)", "Ask expected", "Summary expected", "Asks a month"], rows))
    w("")
    w("Pack budgets other than 6,000 tokens scale the measured input linearly; output is held at the measured mean.")
    w("")

    # 13. Inputs
    w("## 13. Inputs by evidence class")
    w("")
    w(table(["Evidence class", "Inputs", "Names"], [
        [c, num(counts[c]), ", ".join("`%s`" % k for k in sorted(inputs) if inputs[k]["evidence"] == c)]
        for c in CLASSES]))
    w("")
    w("Every input, with its unit, source and range, is in `assumptions.csv`.")
    w("")
    return "\n".join(o)


def main(argv):
    rows = load()
    text = build(rows)
    if "--check" in argv:
        current = OUT_PATH.read_text(encoding="utf-8") if OUT_PATH.exists() else ""
        if current != text:
            print("output.md is stale: run python3 docs/design/capacity/worksheet.py", file=sys.stderr)
            return 1
        print("output.md is current")
        return 0
    OUT_PATH.write_text(text, encoding="utf-8")
    print("wrote", OUT_PATH.name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
