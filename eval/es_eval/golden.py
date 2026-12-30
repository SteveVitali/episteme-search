"""Golden files: the item schema, the labeler vocabulary, the banner and the tier-1 validator (spec Part 10 §10.7;
REQ-D3-04, REQ-D3-05, REQ-F3-08).

A golden file is ``eval/golden/<name>.jsonl``: a header line, then one item per line. Items name documents by
``url_key`` (Part 04 §4.8), never by a ``doc_`` id. A GS-K item holds no query text (no headline is committed, §10.6):
git keeps its anchor and its mode, and the query is computed at run time. A file with any model label carries the
banner, and every report built from model labels prints :func:`report_banner`.

The validator checks the schema, the split rules (the day cut, the outlet holdout with a held-out outlet per scope
class, the 20% reserve), the reserve share and the tag minimums. GS-K and GS-U are not tuned on (§10.7 "Exempt"):
the day cut, the reserve and the scope rule do not bind them, but their test items still hold out their outlets, so
every item maps to a valid ``GoldenExample`` (ADR-010).
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

__all__ = [
    "AUTHORED_LABELER",
    "BANNER",
    "CONSTRUCTION_RULES",
    "FAMILIES",
    "GS_K_LABELER",
    "SAMPLED_LABELER",
    "SCHEMA",
    "SETS",
    "SIZES",
    "GoldenFile",
    "Problem",
    "SetRule",
    "composition_problems",
    "is_model_label",
    "parse_labeler",
    "plan",
    "read_golden_file",
    "report_banner",
    "split_shares",
    "validate_file",
    "validate_golden_file",
    "validate_tree",
]

SCHEMA = "es-golden/1"
BANNER = "model-labelled, not human-validated"
SPLITS = ("dev", "test", "reserve")
SCOPES = ("local", "state", "national")
STAGES = ("draft", "frozen")  # tag minimums and the scope rule bind a frozen set; a draft is still being drawn
DEV_DAYS = range(1, 15)  # S1's days 1 to 14 are dev; 15 to 21 are test (§10.7 "Chronological")
TEST_DAYS = range(15, 22)
S1_DAYS = range(1, 22)  # a set not tuned on (GS-K) anchors anywhere inside S1
POST_SNAPSHOT_DAYS = range(22, 29)  # GS-U: the 7 days after S1 ends
REFERENCE_MODEL = "claude-opus-5.5-xhigh"


@dataclass(frozen=True)
class SetRule:
    text: str  # "required" | "forbidden" | "optional"
    narrative: str
    tuned: bool
    minimums: Mapping[str, int] = field(default_factory=dict)


# §10.7's sets. Tag minimums are §10.7's "Tag minimums" line.
SETS: Mapping[str, SetRule] = {
    "GS-T": SetRule(
        "required",
        "required",
        True,
        {"time-sensitive": 30, "rare-identifier": 20, "deep-detail": 20, "local": 30, "broad": 15},
    ),
    "GS-K": SetRule("forbidden", "forbidden", False),
    "GS-U": SetRule("required", "optional", False),
    "GS-M": SetRule("forbidden", "optional", True),
    "GA": SetRule(
        "required",
        "optional",
        True,
        {"named-person": 15, "numeric": 15, "multi-document": 20, "wire-heavy": 8, "deep-detail": 8},
    ),
    "GA-U": SetRule("required", "optional", True),
    "GA-N": SetRule("required", "optional", True),
    "GA-X": SetRule("optional", "optional", True),
    "GSum": SetRule("forbidden", "optional", True),
}
# §10.7's composition, checked on a frozen set (REQ-D3-03): each set's planned size (GS-T may grow to the derived n,
# never shrink), the 60/20/20 shares of the sets the "Shares" row names (O1: GS-T 72/24/24, GA 30/10/10, GSum 24/8/8),
# one tag of a family on every item with its counts (GS-T's query styles, GA-U's and GA-X's kinds), the scope
# stratification of the anchors (local at least 30%) and the topic cap (no ``topic:`` tag on more than 25% of a set).
SIZES: Mapping[str, int] = {
    "GS-T": 120, "GS-K": 400, "GS-U": 24, "GS-M": 30, "GA": 50, "GA-U": 16, "GA-N": 4, "GA-X": 6, "GSum": 40,
}  # fmt: skip
GROWS = frozenset({"GS-T"})  # §10.7 "Power": GS-T grows to the derived n when sigma passes 0.13
SHARED_SPLITS = frozenset({"GS-T", "GA", "GSum"})
FAMILIES: Mapping[str, Mapping[str, int]] = {
    "GS-T": {"style:keyword": 35, "style:entity": 35, "style:question": 30, "style:agent": 20},
    "GA-U": {"kind:absent": 8, "kind:near-miss": 8},
    "GA-X": {"kind:injected": 3, "kind:attack": 3},
}
STRATIFIED = frozenset({"GS-T", "GS-K", "GS-M", "GA", "GSum"})
LOCAL_SHARE = 0.30
TOPIC_CAP = 0.25
KNOWN_ITEM_MODES = ("headline", "rare-keywords")  # §10.7 GS-K: the anchor's headline, or its 3 rarest keywords

_REQUIRED = (
    "item_id", "set", "as_of", "anchors", "anchor_outlet", "anchor_scope", "anchor_date", "tags", "split", "labeler",
    "provisional", "labels", "labelled_at",
)  # fmt: skip
_OPTIONAL = ("text", "narrative", "settlement")
_HEADER = ("kind", "schema", "set", "version", "snapshot", "manifest_sha256", "s1_first_day", "stage")
_ITEM_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_TAG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*(:[a-z0-9-]+)?")
_OUTLET = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")  # a registry domain
_URL_KEY = re.compile(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]{1,5})?/\S*")  # §4.8: the canonical URL, no scheme
_MODEL = r"[a-z0-9][a-z0-9._-]*"
_PROMPT = r"[A-Za-z0-9][A-Za-z0-9._-]*"
_LABELERS = (
    ("judge", re.compile(rf"judge:(?P<model>{_MODEL})@(?P<prompt>{_PROMPT})")),
    ("reference", re.compile(rf"reference:(?P<model>{re.escape(REFERENCE_MODEL)})@(?P<prompt>{_PROMPT})")),
    ("consensus", re.compile(rf"consensus:(?P<a>{_MODEL}(@{_PROMPT})?)\+(?P<b>{_MODEL}(@{_PROMPT})?)")),
    ("operator", re.compile("operator")),
    # Q-113: three blind reads by the reference model settle a disagreement until the operator does; never operator
    (
        "model-settlement",
        re.compile(rf"model-settlement:(?P<model>{re.escape(REFERENCE_MODEL)})@(?P<prompt>{_PROMPT})"),
    ),
    ("construction", re.compile(r"construction:(?P<rule>[a-z0-9]+(-[a-z0-9]+)*)")),
)
# §10.7 as amended by Q-105 (v1.4; ADR-032): a construction label follows deterministically from how a set was built,
# never a human's or a model's judgment. The registry of rules is closed; each rule belongs to one set.
CONSTRUCTION_RULES: dict[str, str] = {
    "anchor-syndication-group": "GS-K",  # the known item is the anchor and its syndication group
    "authored-item": "GA-X",  # question, documents, markers and allowed outcomes are written together (ADR-056)
    "stratified-draw": "GSum",  # a document drawn by length, scope and topic; nothing is judged (ADR-056)
}
GS_K_LABELER = "construction:anchor-syndication-group"
AUTHORED_LABELER = "construction:authored-item"
SAMPLED_LABELER = "construction:stratified-draw"
LABELER_KINDS = "judge:<model>@<prompt>, reference:claude-opus-5.5-xhigh@<prompt>, consensus:<a>+<b>, operator, "\
    "model-settlement:claude-opus-5.5-xhigh@<prompt> or construction:<rule>"  # fmt: skip


@dataclass(frozen=True, order=True)
class Problem:
    line: int
    rule: str
    message: str
    item_id: str = ""

    def __str__(self) -> str:
        where = f" {self.item_id}" if self.item_id else ""
        return f"line {self.line}{where}: [{self.rule}] {self.message}"


@dataclass(frozen=True)
class GoldenFile:
    header: dict[str, Any]
    items: list[dict[str, Any]]
    source: str = ""

    @property
    def first_day(self) -> date:
        return date.fromisoformat(self.header["s1_first_day"])


def parse_labeler(labeler: str) -> tuple[str, dict[str, str]] | None:
    """(kind, parts) for a labeler of §10.7's vocabulary, else None. Kinds: judge, reference, consensus, operator,
    model-settlement (its model the reference model's, as ``reference``'s is; Q-113), construction (its rule one of
    :data:`CONSTRUCTION_RULES`; an unknown rule is refused)."""
    for kind, pattern in _LABELERS:
        match = pattern.fullmatch(labeler)
        if match:
            parts = {k: v for k, v in match.groupdict().items() if v is not None}
            if kind == "consensus" and parts["a"] == parts["b"]:
                return None  # a consensus needs two labelers
            if kind == "construction" and parts["rule"] not in CONSTRUCTION_RULES:
                return None  # the registry is closed
            return kind, parts
    return None


def is_model_label(labeler: str) -> bool:
    """Every labeler but ``operator`` (settlement only) and ``construction:<rule>`` (no judgment) is a model (§10.7;
    Q-56, Q-105): ``model-settlement:<model>@<prompt>`` included (Q-113)."""
    return labeler != "operator" and not labeler.startswith("construction:")


def report_banner(labelers: Iterable[str]) -> str | None:
    """The line every report using model labels prints (REQ-F3-08): the banner, then the labelers with their versions
    (the prompt version each labeler string names) and how many labels each gave. None without a model label."""
    counts = Counter(labeler for labeler in labelers if is_model_label(labeler))
    if not counts:
        return None
    named = "; ".join(f"{labeler} ({n})" for labeler, n in sorted(counts.items()))
    return f"{BANNER}. Labelers and versions: {named}"


def read_golden_file(path: Path) -> GoldenFile:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"{path}: empty golden file (a header line is required)")
    rows = [json.loads(line) for line in lines]
    return GoldenFile(rows[0], rows[1:], str(path))


def _date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None
    except ValueError:
        return None


def _instant(value: Any) -> bool:
    if not isinstance(value, str) or not value.endswith("Z"):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _check_header(header: Mapping[str, Any]) -> list[Problem]:
    found: list[Problem] = []
    missing = [key for key in _HEADER if key not in header]
    extra = sorted(set(header) - {*_HEADER, "banner"})
    if missing or extra:
        found.append(Problem(1, "schema", f"header: missing {missing}, unknown {extra}"))
    checks = (
        (header.get("kind") == "header", "the first line is the header (kind = header)"),
        (header.get("schema") == SCHEMA, f"schema is {SCHEMA}"),
        (header.get("set") in SETS, f"set is one of {sorted(SETS)}"),
        (isinstance(header.get("version"), int) and header["version"] >= 1, "version is an integer ≥ 1"),
        (isinstance(header.get("snapshot"), str) and bool(header.get("snapshot")), "snapshot names the snapshot"),
        (bool(re.fullmatch(r"[0-9a-f]{64}", str(header.get("manifest_sha256")))), "manifest_sha256 is 64 hex"),
        (_date(header.get("s1_first_day")) is not None, "s1_first_day is a date"),
        (header.get("stage") in STAGES, f"stage is one of {list(STAGES)}"),
    )
    found += [Problem(1, "schema", f"header: {why}") for ok, why in checks if not ok]
    return found


def _anchors_ok(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(isinstance(a, str) and not a.startswith("doc_") and _URL_KEY.fullmatch(a) for a in value)
    )


def _tags_ok(value: Any) -> bool:
    return (
        isinstance(value, list)
        and all(isinstance(tag, str) and _TAG.fullmatch(tag) for tag in value)
        and len(set(value)) == len(value)
    )


# (field, check, what the field must be): one row per field of §10.7's item.
_FIELD_CHECKS: tuple[tuple[str, Callable[[Any], bool], str], ...] = (
    ("item_id", lambda v: isinstance(v, str) and bool(_ITEM_ID.fullmatch(v)), "lower-case letters, digits, . _ -"),
    ("anchors", _anchors_ok, "a non-empty list of url_key (no scheme); documents are never named by doc_ id"),
    ("anchor_outlet", lambda v: isinstance(v, str) and bool(_OUTLET.fullmatch(v)), "the outlet's registry domain"),
    ("anchor_scope", lambda v: v in SCOPES, f"one of {list(SCOPES)}"),
    ("as_of", lambda v: _date(v) is not None, "a date YYYY-MM-DD"),
    ("anchor_date", lambda v: _date(v) is not None, "a date YYYY-MM-DD"),
    ("tags", _tags_ok, "a list of distinct lower-case kebab-case tags"),
    ("split", lambda v: v in SPLITS, f"one of {list(SPLITS)}"),
    (
        "labeler",
        lambda v: isinstance(v, str) and parse_labeler(v) is not None,
        LABELER_KINDS,
    ),
    ("provisional", lambda v: isinstance(v, bool), "true or false"),
    ("labels", lambda v: isinstance(v, dict), "an object"),
    ("labelled_at", _instant, "a UTC instant ending in Z"),
)


def _construction_messages(item: Mapping[str, Any]) -> Iterator[str]:
    """§10.7 (Q-105): GS-K is labelled by construction, exactly :data:`GS_K_LABELER` (never ``operator``, never a
    model), and a construction rule labels only its own set."""
    labeler, set_name = item.get("labeler"), item.get("set")
    if set_name == "GS-K" and isinstance(labeler, str) and labeler != GS_K_LABELER:
        yield (f"labeler: a GS-K item is labelled by construction, exactly {GS_K_LABELER} (§10.7; never operator or "
               f"a model; the kinds are {LABELER_KINDS})")  # fmt: skip
    parsed = parse_labeler(labeler) if isinstance(labeler, str) else None
    if parsed is not None and parsed[0] == "construction" and CONSTRUCTION_RULES[parsed[1]["rule"]] != set_name:
        yield f"labeler: {labeler} labels {CONSTRUCTION_RULES[parsed[1]['rule']]} items only"


def _settlement_messages(item: Mapping[str, Any]) -> Iterator[str]:
    settlement = item.get("settlement")
    if item.get("labeler") == "operator" and not (isinstance(settlement, str) and settlement.strip()):
        yield "an operator label settles a disagreement and records why (settlement)"
    if item.get("labeler") != "operator" and "settlement" in item:
        yield "settlement: only an operator label carries one"


def _host(url_key: str) -> str:
    return url_key.split("/", 1)[0].split(":", 1)[0]


def _under(host: str, outlet: str) -> bool:
    """A host belongs to an outlet when it is the outlet's registry domain or a subdomain of it."""
    return host == outlet or host.endswith("." + outlet)


def _outlets(item: Mapping[str, Any]) -> set[str]:
    """Every domain an item draws on: its outlet and each anchor's host (a GA item may anchor several outlets)."""
    return {item["anchor_outlet"], *(_host(anchor) for anchor in item["anchors"])}


def _related(a: str, b: str) -> bool:
    return _under(a, b) or _under(b, a)


def _anchor_messages(item: Mapping[str, Any]) -> Iterator[str]:
    anchors, outlet = item.get("anchors"), item.get("anchor_outlet")
    if (
        isinstance(anchors, list)
        and _anchors_ok(anchors)
        and isinstance(outlet, str)
        and not _under(_host(anchors[0]), outlet)
    ):
        yield f"anchor_outlet: {outlet} is not the outlet of the first anchor ({_host(anchors[0])})"
    labels = item.get("labels")
    if isinstance(labels, dict):
        named = sorted(_text_keys(labels))
        if named:
            yield f"labels: {named} name article text; labels hold judgements, never a document's words"


# Keys that would hold a document's words; refused anywhere inside an item's labels (§10.6).
_TEXT_KEYS = frozenset(
    {
        "headline", "title", "body", "body_text", "article_text", "text", "content", "description",
        "publisher_description", "lede", "html", "snippet", "teaser", "summary_text",
    }
)  # fmt: skip


def _text_keys(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower() in _TEXT_KEYS:
                yield str(key)
            yield from _text_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _text_keys(child)


def _set_messages(item: Mapping[str, Any], rule: SetRule) -> Iterator[str]:
    set_name = item.get("set")
    for key in ("text", "narrative"):
        presence, value = getattr(rule, key), item.get(key)
        if presence == "required" and not (isinstance(value, str) and value.strip()):
            yield f"{key}: required in {set_name}"
        elif presence == "forbidden" and key in item:
            yield f"{key}: not allowed in {set_name} (no headline or article wording is committed)"
        elif key in item and not isinstance(value, str):
            yield f"{key}: a string"
    labels = item.get("labels")
    if set_name == "GS-K" and (not isinstance(labels, dict) or labels.get("mode") not in KNOWN_ITEM_MODES):
        yield f"labels.mode: one of {list(KNOWN_ITEM_MODES)} (git keeps the anchor and its mode)"


def _check_item(item: Mapping[str, Any], line: int, header_set: Any) -> list[Problem]:
    raw_id = item.get("item_id")
    item_id = raw_id if isinstance(raw_id, str) else ""
    messages: list[str] = []
    missing = [key for key in _REQUIRED if key not in item]
    extra = sorted(set(item) - {*_REQUIRED, *_OPTIONAL})
    if missing:
        messages.append(f"missing {missing}")
    if extra:
        messages.append(f"unknown fields {extra} (an item carries §10.7's fields only)")
    messages += [f"{key}: {what}" for key, check, what in _FIELD_CHECKS if key in item and not check(item[key])]
    messages += _settlement_messages(item)
    messages += _construction_messages(item)
    messages += _anchor_messages(item)
    set_name = item.get("set")
    rule = SETS.get(set_name) if isinstance(set_name, str) else None
    if rule is None or set_name != header_set:
        messages.append(f"set {set_name!r} is not the file's set {header_set!r}")
    else:
        messages += _set_messages(item, rule)
    return [Problem(line, "schema", message, item_id) for message in messages]


def _check_splits(golden: GoldenFile, rule: SetRule, lines: Mapping[str, int]) -> list[Problem]:
    found: list[Problem] = []
    first = golden.first_day
    items = golden.items
    set_name = golden.header["set"]
    dev_outlets = set().union(*(_outlets(item) for item in items if item["split"] == "dev"))
    for item in items:
        held_out = item["split"] != "dev"
        line = lines[item["item_id"]]
        shared = sorted(o for o in _outlets(item) if any(_related(o, dev) for dev in dev_outlets)) if held_out else []
        if shared:
            found.append(
                Problem(
                    line,
                    "outlet-holdout",
                    f"{item['split']} anchor's outlet {shared[0]} also anchors a dev item",
                    item["item_id"],
                )
            )
        day = (date.fromisoformat(item["anchor_date"]) - first).days + 1
        if set_name == "GS-U" or (set_name == "GA-U" and "kind:absent" in item["tags"]):
            if day not in POST_SNAPSHOT_DAYS:  # absent from S1 because it happened after it (§10.7)
                message = f"{set_name} anchors lie in the 7 days after S1 (day {day})"
                found.append(Problem(line, "chronological", message, item["item_id"]))
        elif not rule.tuned:
            if day not in S1_DAYS:
                found.append(
                    Problem(line, "chronological", f"{set_name} anchors lie inside S1 (day {day})", item["item_id"])
                )
        else:
            allowed = TEST_DAYS if held_out else DEV_DAYS
            if day not in allowed:
                found.append(
                    Problem(
                        line,
                        "chronological",
                        f"{item['split']} anchor on S1 day {day}; {item['split']} takes days "
                        f"{allowed.start} to {allowed.stop - 1}",
                        item["item_id"],
                    )
                )
    if rule.tuned and items:
        reserve = sum(1 for item in items if item["split"] == "reserve")
        if reserve * 5 < len(items):
            found.append(
                Problem(1, "reserve-share", f"reserve is {reserve} of {len(items)} items; at least 20% is held")
            )
    return found


def _check_frozen(golden: GoldenFile, rule: SetRule) -> list[Problem]:
    found: list[Problem] = []
    if rule.tuned:
        scopes = {item["anchor_scope"] for item in golden.items}
        held_scopes = {item["anchor_scope"] for item in golden.items if item["split"] != "dev"}
        for scope in sorted(scopes - held_scopes):
            found.append(Problem(1, "outlet-holdout", f"no held-out outlet in scope class {scope}"))
    counts = Counter(tag for item in golden.items for tag in item["tags"])
    for tag, minimum in rule.minimums.items():
        if counts[tag] < minimum:
            found.append(Problem(1, "tag-minimum", f"{tag}: {counts[tag]} items, at least {minimum}"))
    return found


def split_shares(n: int) -> dict[str, int]:
    """60% dev, 20% test, 20% reserve of ``n`` items (§10.7 "Shares")."""
    dev, test = round(n * 0.6), round(n * 0.2)
    return {"dev": dev, "test": test, "reserve": n - dev - test}


def _check_composition(golden: GoldenFile, set_name: str) -> list[Problem]:
    items = golden.items
    n = len(items)
    found: list[Problem] = []
    size = SIZES[set_name]
    if n < size or (n != size and set_name not in GROWS):
        planned = f"at least {size}" if set_name in GROWS else str(size)
        found.append(Problem(1, "composition", f"{set_name} holds {n} items; §10.7 plans {planned}"))
    if set_name in SHARED_SPLITS:
        held = Counter(item["split"] for item in items)
        want = split_shares(n)
        if {split: held[split] for split in SPLITS} != want:
            got = "/".join(str(held[split]) for split in SPLITS)
            found.append(
                Problem(1, "composition", f"splits {got}; 60/20/20 of {n} is {'/'.join(map(str, want.values()))}")
            )
    family = FAMILIES.get(set_name, {})
    if family:
        prefix = next(iter(family)).split(":", 1)[0] + ":"
        for item in items:
            own = [tag for tag in item["tags"] if tag.startswith(prefix)]
            if len(own) != 1 or own[0] not in family:
                found.append(Problem(1, "composition", f"{item['item_id']}: exactly one of {sorted(family)}"))
        counts = Counter(tag for item in items for tag in item["tags"] if tag in family)
        found += [
            Problem(1, "composition", f"{tag}: {counts[tag]} items, at least {minimum}")
            for tag, minimum in family.items()
            if counts[tag] < minimum
        ]
    if set_name in STRATIFIED and n:
        local = sum(item["anchor_scope"] == "local" for item in items)
        if local < LOCAL_SHARE * n:
            found.append(Problem(1, "composition", f"local anchors {local} of {n}; at least 30%"))
    topics = Counter(tag for item in items for tag in item["tags"] if tag.startswith("topic:"))
    found += [
        Problem(1, "composition", f"{topic}: {count} of {n} items; no topic passes 25% of a set")
        for topic, count in sorted(topics.items())
        if count > TOPIC_CAP * n
    ]
    return found


def composition_problems(golden: GoldenFile, set_name: str) -> list[str]:
    """§10.7's composition problems of ``golden``'s items as a frozen ``set_name`` (empty when it is met)."""
    return [problem.message for problem in _check_composition(golden, set_name)]


def validate_golden_file(golden: GoldenFile) -> list[Problem]:
    """Every problem of one golden file (empty when it is valid)."""
    found = _check_header(golden.header)
    header_set = golden.header.get("set")
    lines: dict[str, int] = {}
    for offset, item in enumerate(golden.items, start=2):
        if not isinstance(item, dict):
            found.append(Problem(offset, "schema", "an item is a JSON object"))
            continue
        found += _check_item(item, offset, header_set)
        item_id = item.get("item_id")
        if isinstance(item_id, str):
            if item_id in lines:
                found.append(Problem(offset, "schema", "item_id repeats an earlier item", item_id))
            lines.setdefault(item_id, offset)
    if found:
        return sorted(found)  # the split rules read fields the schema has to vouch for first
    scope_of: dict[str, set[str]] = defaultdict(set)
    for item in golden.items:
        scope_of[item["anchor_outlet"]].add(item["anchor_scope"])
    found += [
        Problem(1, "schema", f"outlet {outlet} carries more than one scope class {sorted(scopes)}")
        for outlet, scopes in sorted(scope_of.items())
        if len(scopes) > 1
    ]
    rule = SETS[str(header_set)]
    found += _check_splits(golden, rule, lines)
    if golden.header["stage"] == "frozen":
        found += _check_frozen(golden, rule)
        found += _check_composition(golden, str(header_set))
    model_labelled = any(is_model_label(item["labeler"]) for item in golden.items)
    if model_labelled and golden.header.get("banner") != BANNER:
        found.append(Problem(1, "banner", f'a file with model labels carries "banner": "{BANNER}"'))
    if not model_labelled and "banner" in golden.header:
        found.append(Problem(1, "banner", "the banner marks model labels; this file has none"))
    return sorted(found)


def validate_file(path: Path) -> list[Problem]:
    try:
        golden = read_golden_file(path)
    except (ValueError, json.JSONDecodeError) as exc:
        return [Problem(0, "schema", f"unreadable: {exc}")]
    if not isinstance(golden.header, dict):
        return [Problem(1, "schema", "the header is a JSON object")]
    return validate_golden_file(golden)


def validate_tree(directory: Path) -> dict[str, list[Problem]]:
    """Problems per golden file under ``directory`` (``*.jsonl``); a file without problems is not listed."""
    found: dict[str, list[Problem]] = {}
    for path in sorted(directory.rglob("*.jsonl")):
        problems = validate_file(path)
        if problems:
            found[path.relative_to(directory).as_posix()] = problems
    return found


def temporal_cutoff(golden: GoldenFile) -> date:
    """The last dev day of S1 (day 14): the chronological cut every test and reserve item lies after."""
    return golden.first_day + timedelta(days=DEV_DAYS.stop - 2)


def labelers_of(items: Sequence[Mapping[str, Any]]) -> list[str]:
    return [str(item["labeler"]) for item in items]


def plan(golden: GoldenFile) -> dict[str, Any]:
    """The evaluation plan of one golden file (REQ-A3-26): its split fields item by item (split, S1 day, outlet,
    scope), the counts by split, the held-out outlets by scope class, the tag counts and the validator's problems."""
    first = golden.first_day
    fields = ("item_id", "split", "anchor_date", "anchor_outlet", "anchor_scope", "tags")
    items = [
        {**{key: item[key] for key in fields}, "s1_day": (date.fromisoformat(item["anchor_date"]) - first).days + 1}
        for item in golden.items
    ]
    held: dict[str, set[str]] = defaultdict(set)
    for item in golden.items:
        if item["split"] != "dev":
            held[item["anchor_scope"]].add(item["anchor_outlet"])
    return {
        "set": golden.header.get("set"), "stage": golden.header.get("stage"), "items": len(golden.items),
        "splits": dict(Counter(item["split"] for item in golden.items)),
        "held_out_outlets": {scope: sorted(outlets) for scope, outlets in sorted(held.items())},
        "tags": dict(sorted(Counter(tag for item in golden.items for tag in item["tags"]).items())),
        "problems": [str(problem) for problem in validate_golden_file(golden)],
        "split_fields": items,
    }  # fmt: skip
