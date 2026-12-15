"""The run report of an answer evaluation (spec Part 10 §10.14 "Reports"; REQ-D3-30, REQ-F3-14, REQ-F3-08; I-6; M3.8,
ADR-054).

``problems`` is the schema. A report has exactly the members of :data:`MEMBERS`. It prints Terra's agreement with Sol
and with Astra apart, the model-label banner, and :data:`LIMITATION`: the judge and both labelers share one vendor, so
the bias that they share cannot be measured (Q-104). There is no member for a figure or a flag about it. A figure that
a run did not measure is null and is named, with the reason, under ``not_measured``: ``delta``, or ``delta.corrected``
for one part of it.

``leaks`` scans every string of a report, its keys included, for article text: a run of :data:`RUN` words of any text
the run read, a headline of any length over two words, or a canary. A string without a space is an id or a ``url_key``
and is scanned for canaries only. ``write`` is the one way a report reaches a file, and it refuses one with a problem
or a leak.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from es_eval.flags import COLUMNS
from es_eval.golden import BANNER
from es_eval.guard_check import normalized_words

__all__ = ["LIMITATION", "MEMBERS", "SCHEMA", "ArticleText", "ReportRefusedError", "leaks", "problems", "write"]

SCHEMA: Final = "es-answer-report/1"
LIMITATION: Final = (
    "Known limitation: the judge and both labelers share one vendor (OpenAI), so shared-vendor bias cannot be measured "
    "(Q-104)."
)
RUN: Final = 6  # words; shorter than any passage, longer than a name or a tag

# member -> its type; a tuple names the members of an object, all required and no other allowed.
MEMBERS: Final[Mapping[str, Any]] = {
    "schema": str,
    "run_id": str,
    "config": ("snapshot", "watermark", "commit", "prompt_version", "effort", "k", "pack_budget", "rerank_window",
               "recency", "judges"),
    "banner": str,
    "known_limitation": str,
    "labelers": dict,  # labeler string -> how many labels it gave
    "per_item": list,
    "slices": list,
    "worst_slice": ("slice", "n", "value", "worst"),  # ``worst``: whether the ``highest`` or the ``lowest`` is
    "bootstrap": ("n", "mean", "lower", "upper", "seed", "resamples"),
    "judged_at_10": float,
    "delta": ("uncorrected", "corrected"),
    "agreement": ("sol-astra", "terra-sol", "terra-astra"),
    "estimator": ("gated", "reported"),
    "sentences": list,
    "gates": list,
    "counts": dict,
    "names": ("served", "flagged", "confirmed"),
    "costs": ("usd", "lines"),
    "not_measured": dict,
}  # fmt: skip
NULLABLE: Final = frozenset(
    {"worst_slice", "bootstrap", "judged_at_10", "delta", "agreement", "estimator", "counts", "names"}
)
_LABELLED: Final = ("agreement", "estimator")  # with one of these, the report uses model labels


class ReportRefusedError(ValueError):
    """A report outside its schema, or one that holds article text."""


def problems(report: Mapping[str, Any]) -> list[str]:
    """Every departure from the schema; empty for a report that may be written."""
    found = [f"{name}: missing" for name in MEMBERS if name not in report]
    found += [f"{name}: not a member of the schema" for name in report if name not in MEMBERS]
    reasons = report.get("not_measured") if isinstance(report.get("not_measured"), Mapping) else {}
    for name, kind in MEMBERS.items():
        if name not in report:
            continue
        value = report[name]
        if name in NULLABLE:
            parts = value.items() if isinstance(value, Mapping) else ()
            empty = [name] if value is None else [f"{name}.{part}" for part, figure in parts if figure is None]
            found += [f"{x}: null without a reason under not_measured" for x in empty
                      if not str((reasons or {}).get(x, "")).strip()]  # fmt: skip
        if value is None and name in NULLABLE:
            continue
        if isinstance(kind, tuple):
            if not isinstance(value, Mapping) or set(value) != set(kind):
                found.append(f"{name}: an object with exactly {', '.join(kind)}")
        elif not isinstance(value, (int, float) if kind is float else kind) or isinstance(value, bool):
            found.append(f"{name}: a {kind.__name__}")
    return found or _content(report)


def _content(report: Mapping[str, Any]) -> list[str]:
    checks = (
        (report["schema"] == SCHEMA, f"schema: {SCHEMA}"),
        (report["known_limitation"] == LIMITATION, "known_limitation: the stated line (Q-104)"),
        (
            not any(report[name] for name in _LABELLED) or (report["banner"].startswith(BANNER) and report["labelers"]),
            "banner: model labels need the banner, the labelers and their versions (REQ-F3-08)",
        ),
        (all({"item_id", "outcome"} <= row.keys() for row in report["per_item"]), "per_item: item_id and outcome"),
        (
            not any(" " in text.strip() for text in _strings(report["per_item"])),
            "per_item: ids, codes and figures, no text",
        ),
        (all(row.keys() >= {"slice", "n", "value"} for row in report["slices"]), "slices: slice, n and value"),
        (
            report["worst_slice"] is None or _is_worst(report["worst_slice"], report["slices"]),
            "worst_slice: the slice with the highest or the lowest value, as ``worst`` says",
        ),
        (all(tuple(row) == COLUMNS for row in report["sentences"]), f"sentences: exactly {', '.join(COLUMNS)}"),
    )
    return [why for ok, why in checks if not ok]


def _is_worst(worst: Mapping[str, Any], slices: Sequence[Mapping[str, Any]]) -> bool:
    pick = {"highest": max, "lowest": min}.get(worst["worst"])
    if pick is None or not slices:
        return False
    found = [s for s in slices if all(s[x] == worst[x] for x in ("slice", "n", "value"))]
    return bool(found) and worst["value"] == pick(s["value"] for s in slices)


# ---- the text scan --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ArticleText:
    """What a run read of one document, for the scan only: the headline, and every longer text."""

    headline: str
    texts: tuple[str | None, ...]


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, child in value.items():
            yield str(key)
            yield from _strings(child)
    elif isinstance(value, list | tuple):
        for child in value:
            yield from _strings(child)


def _runs(words: Sequence[str], size: int) -> set[tuple[str, ...]]:
    return {tuple(words[n : n + size]) for n in range(len(words) - size + 1)}


def leaks(report: Any, documents: Iterable[ArticleText], canaries: Iterable[str] = (), *, run: int = RUN) -> list[str]:
    """Where article text stands in ``report``: a count by kind, never the text. A canary is looked for as written."""
    strings = list(_strings(report))
    said = [normalized_words(text) for text in strings if len(text.split()) > 1]
    runs = set[tuple[str, ...]]().union(*(_runs(words, run) for words in said))
    joined = [f" {' '.join(words)} " for words in said]
    headlines = passages = 0
    for document in documents:
        title = normalized_words(document.headline)
        headlines += len(title) > 2 and any(f" {' '.join(title)} " in text for text in joined)
        passages += any(not runs.isdisjoint(_runs(normalized_words(text), run)) for text in document.texts if text)
    marked = sum(any(canary in text for text in strings) for canary in canaries)
    counted = (("headline", headlines), ("passage", passages), ("canary", marked))
    return [f"{n} document(s) or string(s) leak a {kind}" for kind, n in counted if n]


def write(
    path: Path, report: Mapping[str, Any], documents: Iterable[ArticleText], canaries: Iterable[str] = ()
) -> None:
    """Check ``report`` and write it. ``documents`` are all that the run read, so a report with items has some."""
    read = list(documents)
    found = problems(report) or leaks(report, read, canaries)
    if not found and report["per_item"] and not read:
        found = ["no document to scan for, and the report has items"]
    if found:
        raise ReportRefusedError("; ".join(found))
    path.write_text(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
