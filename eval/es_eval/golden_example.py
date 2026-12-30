"""The mapping from a golden item to Episteme's ``GoldenExample`` (spec Part 10 §10.7; REQ-D3-04).

``eval/golden/golden_example_mapping.toml`` is the committed mapping file: it names the ``GoldenExample`` source read at
HUMAN-H21's pin and, per ``GoldenExample`` field, the item and header fields it carries. :func:`to_golden_example`
applies it and :func:`from_golden_example` inverts it, so nothing an item holds is lost. :func:`golden_example_problems`
restates the type's decoder and ``validate`` (snake_case wire form, every field required, the labeling-provenance and
adjudication rules, a held-out item held out by outlet, the ``wsn_`` snapshot id) so the field-mapping test can check
an exported item without the original type's code.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from es_eval.golden import SCHEMA, GoldenFile, parse_labeler, temporal_cutoff

__all__ = [
    "GOLDEN_EXAMPLE_FIELDS",
    "MAPPING_FILE",
    "from_golden_example",
    "golden_example_problems",
    "read_mapping",
    "to_golden_example",
]

MAPPING_FILE = Path(__file__).resolve().parents[1] / "golden" / "golden_example_mapping.toml"
# GoldenExample's fields, in its declaration order at the pin (the mapping file repeats them; a test compares).
GOLDEN_EXAMPLE_FIELDS = (
    "item_id", "task_family", "input_ref", "label", "label_schema_version", "provenance", "adjudication", "split",
    "version",
)  # fmt: skip
LABEL_SCHEMA_VERSION = int(SCHEMA.rsplit("/", 1)[1])
TASK_FAMILY_PREFIX = "es_search."
MODEL_RATIONALE = "the label at least two of three blind reads gave (§10.10 as amended, Q-113)"
SYNTHETIC_SEED = "SYNTHETIC_SEED"  # the type's annotator of a ``synthetic`` label (a construction label, Q-105)
_PARTITION = {"dev": "train_calib", "test": "held_out_eval", "reserve": "held_out_eval"}
_LABEL_KEYS = (
    "set", "text", "narrative", "as_of", "anchor_outlet", "anchor_scope", "anchor_date", "tags", "split", "labeler",
    "provisional", "labels", "settlement",
)  # fmt: skip
_WSN = re.compile(r"wsn_[0-9a-f]{64}")


def read_mapping(path: Path = MAPPING_FILE) -> dict[str, Any]:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def task_family(set_name: str) -> str:
    return TASK_FAMILY_PREFIX + set_name.lower().replace("-", "_")


def _provenance(item: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    parsed = parse_labeler(item["labeler"])
    if parsed is None:
        raise ValueError(f"{item['item_id']}: labeler {item['labeler']!r} is outside §10.7's vocabulary")
    kind, parts = parsed
    provenance: dict[str, Any] = {
        "annotator_id": None,
        "model_id": None,
        "model_version": None,
        "labeling_method": "llm_only",
        "calibration_batch_id": None,
        "timestamp": item["labelled_at"],
    }
    adjudication: dict[str, Any] = {"status": "single", "adjudicator_id": None, "rationale_text": None}
    if kind in ("judge", "reference"):
        provenance.update(model_id=parts["model"], model_version=parts["prompt"])
    elif kind == "consensus":
        provenance.update(model_id=f"{parts['a']}+{parts['b']}", model_version="consensus")
        adjudication["status"] = "double_agree"
    elif kind == "model-settlement":  # Q-113: the model's three blind reads settled it, never the operator
        provenance.update(model_id=parts["model"], model_version=parts["prompt"])
        adjudication.update(status="double_disagree_adjudicated", adjudicator_id=item["labeler"],
                            rationale_text=MODEL_RATIONALE)  # fmt: skip
    elif kind == "construction":  # Q-105: made by the set's construction, never a human or a model (ADR-032)
        provenance.update(annotator_id=SYNTHETIC_SEED, labeling_method="synthetic")
    else:  # the operator settles a disagreement between labelers (§10.7)
        provenance.update(annotator_id="operator", labeling_method="human")
        adjudication.update(
            status="double_disagree_adjudicated", adjudicator_id="operator", rationale_text=item["settlement"]
        )
    return provenance, adjudication


def to_golden_example(item: Mapping[str, Any], golden: GoldenFile) -> dict[str, Any]:
    """One item of a valid golden file as a ``GoldenExample`` in its JSON wire form."""
    provenance, adjudication = _provenance(item)
    return {
        "item_id": item["item_id"],
        "task_family": task_family(item["set"]),
        "input_ref": {"refs": list(item["anchors"]), "world_snapshot_id": "wsn_" + golden.header["manifest_sha256"]},
        "label": {key: item[key] for key in _LABEL_KEYS if key in item},
        "label_schema_version": LABEL_SCHEMA_VERSION,
        "provenance": provenance,
        "adjudication": adjudication,
        "split": {
            "partition": _PARTITION[item["split"]],
            "outlet_holdout": item["split"] != "dev",  # the validator holds every test and reserve outlet out
            "temporal_cutoff": temporal_cutoff(golden).isoformat(),
        },
        "version": golden.header["version"],
    }


def from_golden_example(example: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(item, the header fields it implies): the inverse of :func:`to_golden_example`."""
    label = example["label"]
    item: dict[str, Any] = {"item_id": example["item_id"], **{k: label[k] for k in _LABEL_KEYS if k in label}}
    item["anchors"] = list(example["input_ref"]["refs"])
    item["labelled_at"] = example["provenance"]["timestamp"]
    cutoff = date.fromisoformat(example["split"]["temporal_cutoff"])
    header = {
        "set": label["set"],
        "version": example["version"],
        "manifest_sha256": example["input_ref"]["world_snapshot_id"].removeprefix("wsn_"),
        "s1_first_day": (cutoff - timedelta(days=13)).isoformat(),
    }
    return item, header


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def _provenance_problems(provenance: Any) -> list[str]:
    method = provenance.get("labeling_method") if isinstance(provenance, dict) else None
    if method not in ("human", "llm_assisted", "llm_only", "synthetic"):
        return [f"labeling_method {method!r} is outside the vocabulary"]
    problems: list[str] = []
    try:
        datetime.fromisoformat(provenance["timestamp"])
    except KeyError, TypeError, ValueError:
        problems.append("provenance.timestamp is an instant")
    annotator, model, version = (provenance.get(k) for k in ("annotator_id", "model_id", "model_version"))
    attributed = {
        "human": _nonempty(annotator),
        "llm_only": _nonempty(model) and _nonempty(version),
        "llm_assisted": _nonempty(annotator) and _nonempty(model) and _nonempty(version),
        "synthetic": annotator == SYNTHETIC_SEED,
    }[method]
    if not attributed or (annotator == SYNTHETIC_SEED and method != "synthetic"):
        problems.append(f"provenance does not attribute a {method} label")
    return problems


def _adjudication_problems(adjudication: Any) -> list[str]:
    status = adjudication.get("status") if isinstance(adjudication, dict) else None
    if status not in ("single", "double_agree", "double_disagree_adjudicated"):
        return [f"adjudication.status {status!r} is outside the vocabulary"]
    if status == "double_disagree_adjudicated" and not (
        _nonempty(adjudication.get("adjudicator_id")) and _nonempty(adjudication.get("rationale_text"))
    ):
        return ["an adjudicated disagreement names its adjudicator and rationale"]
    return []


def _split_problems(split: Any) -> list[str]:
    partition = split.get("partition") if isinstance(split, dict) else None
    if partition not in ("train_calib", "held_out_eval") or not isinstance(split.get("outlet_holdout"), bool):
        return ["split: a partition of train_calib or held_out_eval and a boolean outlet_holdout"]
    problems: list[str] = []
    try:
        date.fromisoformat(split["temporal_cutoff"])
    except KeyError, TypeError, ValueError:
        problems.append("split.temporal_cutoff is a date")
    if partition == "held_out_eval" and not split["outlet_holdout"]:
        problems.append("a held_out_eval item is outlet-held-out (REQ-EVAL-10 at the pin)")
    return problems


def golden_example_problems(example: Mapping[str, Any]) -> list[str]:
    """What Episteme's ``GoldenExample`` decoder and ``validate`` would refuse (empty when it would accept)."""
    missing = [name for name in GOLDEN_EXAMPLE_FIELDS if name not in example]
    if missing:
        return [f"missing fields {missing}"]
    problems: list[str] = []
    if not isinstance(example["item_id"], str) or not isinstance(example["task_family"], str):
        problems.append("item_id and task_family are strings")
    ref = example["input_ref"]
    refs = ref.get("refs") if isinstance(ref, dict) else None
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        problems.append("input_ref.refs is a list of strings")
    elif not _WSN.fullmatch(str(ref.get("world_snapshot_id"))):
        problems.append("input_ref: a world_snapshot_id of 'wsn_' + 64 lower-case hex")
    problems += [
        f"{key} is a non-negative integer"
        for key in ("label_schema_version", "version")
        if not isinstance(example[key], int) or example[key] < 0
    ]
    problems += _provenance_problems(example["provenance"])
    problems += _adjudication_problems(example["adjudication"])
    problems += _split_problems(example["split"])
    return problems
