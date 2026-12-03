#!/usr/bin/env python3
"""Checks of the assembled spec. Standard library only; no network.

    check_spec.py [SPEC]        check SPEC (default ../episteme-search-spec.md) and the sources beside this file
    check_spec.py --write-index rewrite the generated block of 90_appendices.md from requirements.csv

Exit status: 0 when every check passes, 1 otherwise.
"""
import csv
import hashlib
import pathlib
import re
import sys
from collections import Counter

HERE = pathlib.Path(__file__).resolve().parent
DOCS = HERE.parent
SPEC = DOCS / "episteme-search-spec.md"
APPENDICES = HERE / "90_appendices.md"
BEGIN, END = "<!-- index:begin (generated from requirements.csv) -->", "<!-- index:end -->"

ID = re.compile(r"REQ-(?:A[1-3]|B[12]|C[1-6]|D[1-3]|E1|F[1-3])-[0-9]{2}")
LOOSE_ID = re.compile(r"REQ-[A-Z]+[0-9]*-[0-9]+")
BUILD_STAGES = ["M0", "M1", "M2", "M3", "M4a", "M4b", "M4c"]
STAGES = BUILD_STAGES + ["spec", "void"]
LEVELS = {"MUST", "SHOULD", "MAY"}
CLOSING_IDS = 105   # ids in §11.1's "Clauses that close later": 46 at ratification, 59 more by Q-97
HUMAN_ROWS = 17     # scheduled HUMAN rows of §11.8: H2 to H8, H11 to H15, H17 to H21 (H21 by Q-99)

# The prior design input may not be named (brief K10), so its name tokens are compared by SHA-256.
TOKEN_HASHES = {
    "4968d0cf3b24d26d1d37f6f9a34aa0aa8ce76a5ca80fe9b63d7e7ca51c884417",
    "736a5b48782eaae2065673cac7497fae468804d5c61d09a7b2c7521aed893a8f",
}
# Pieces are joined so that this file does not contain what it looks for.
FORBIDDEN = {
    "local path": "|".join(["/" + "Users/", "/" + "home/", "/" + "private/tmp", r"[A-Z]:\\\\" + "Users", r"file:" + "//"]),
    "private link": r"claude\." + "ai|docs\\.google\\.com|drive\\.google\\.com",
    "vendor key": r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|\bpa-[A-Za-z0-9_-]{30,}"
                  r"|gh[opusr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE" + " KEY",
    "service key": r"\besk_[0-9A-Za-z]{40,}|\bwhsec_[0-9A-Za-z+/=]{20,}",
    "e-mail address": r"[A-Za-z0-9._+-]+@(?!example\.|[a-z0-9.-]*\.(?:example|test)\b)[A-Za-z0-9-]+\.[A-Za-z]{2,}",
    "unfinished text": r"\bTODO\b|\bTBD\b|\bFIXME\b",
}
EDGE_NAME = re.compile("cloud" + "flare", re.I)

failures = []
report = []


def fail(check, detail):
    failures.append(f"FAIL {check}: {detail}")


def ok(check, detail):
    report.append(f"ok   {check}: {detail}")


def rows():
    with open(HERE / "requirements.csv", newline="") as f:
        return list(csv.DictReader(f))


def note_id(name):
    m = re.match(r"(\d\d_[A-F]\d)_", name)
    return m.group(1) if m else name


def index_block(reqs):
    """Appendix A, one table per part."""
    out = [BEGIN, ""]
    parts = sorted({r["owner_part"] for r in reqs})
    for part in parts:
        mine = [r for r in reqs if r["owner_part"] == part]
        table = requirement_section(part)
        out += [f"### A.{int(part)} Part {part} ({len(mine)} ids)", "",
                f"Rule text and acceptance: §{table}.", "",
                "| Id | Level | Stage | Section | Base note | Amended by |", "|---|---|---|---|---|---|"]
        for r in mine:
            if r["disposition"] == "void":
                base, amended, stage = "withdrawn", r["amended_by"], "void"
            else:
                base, amended, stage = note_id(r["governing_note"]), r["amended_by"] or "—", r["stage"]
            out.append(f"| {r['id']} | {r['level']} | {stage} | §{r['section']} | {base} | {amended} |")
        out.append("")
    out.append(END)
    return "\n".join(out)


def requirement_section(part):
    """The last section of a part is its requirement table."""
    path = next(HERE.glob(f"{part}_*.md"))
    last = [m.group(1) for m in re.finditer(r"(?m)^## (\d+\.\d+) Requirements$", path.read_text())]
    if len(last) != 1:
        fail("index", f"{path.name}: {len(last)} sections named Requirements")
        return "?"
    return last[0]


def write_index():
    text = APPENDICES.read_text()
    head, rest = text.split(BEGIN, 1)
    tail = rest.split(END, 1)[1]
    APPENDICES.write_text(head + index_block(rows()) + tail)


class Line:
    __slots__ = ("no", "text", "part", "appendix", "section", "fence")

    def __init__(self, no, text, part, appendix, section, fence):
        self.no, self.text, self.part, self.appendix, self.section, self.fence = no, text, part, appendix, section, fence


def parse(text):
    lines, heads = [], set()
    part = appendix = section = None
    fence = False
    for no, raw in enumerate(text.splitlines(), 1):
        if raw.lstrip().startswith("```"):
            fence = not fence
        elif not fence:
            m = re.match(r"# Part (\d\d)\b", raw)
            if m:
                part, appendix, section = m.group(1), None, None
            m = re.match(r"## Appendix ([A-G])\b", raw)
            if m:
                part, appendix, section = None, m.group(1), None
            m = re.match(r"#{2,4} (\d+(?:\.\d+){0,2})[. ]", raw)
            if m:
                number = m.group(1)
                if number in heads:
                    fail("headings", f"line {no}: §{number} appears twice")
                heads.add(number)
                if number.count(".") <= 1 and raw.startswith("## "):
                    section = raw[3:].strip()
        lines.append(Line(no, raw, part, appendix, section, fence))
    return lines, heads


def cells(row):
    return [c.strip() for c in re.split(r"(?<!\\)\|", row.strip())[1:-1]]


def check_ids(lines, reqs):
    by_id = {r["id"]: r for r in reqs}
    if len(by_id) != len(reqs):
        fail("ids", "requirements.csv repeats an id")
    defined = Counter()
    for ln in lines:
        for token in LOOSE_ID.findall(ln.text):
            if not ID.fullmatch(token):
                fail("ids", f"line {ln.no}: {token} does not match the id pattern")
            elif token not in by_id:
                fail("ids", f"line {ln.no}: {token} is unknown")
        m = re.match(r"\| (" + ID.pattern + r")\b", ln.text)
        if not m or ln.fence or not ln.section or not re.fullmatch(r"\d+\.\d+ Requirements", ln.section):
            continue
        rid = m.group(1)
        defined[rid] += 1
        r = by_id.get(rid)
        if r is None:
            continue
        if ln.part != r["owner_part"]:
            fail("ids", f"line {ln.no}: {rid} is defined in Part {ln.part}, owner is Part {r['owner_part']}")
        c = cells(ln.text)
        if r["stage"] == "void":
            if len(c) >= 6:
                fail("ids", f"line {ln.no}: {rid} is withdrawn but stands in a live table")
        else:
            if len(c) != 6:
                fail("ids", f"line {ln.no}: {rid} has {len(c)} cells, not 6")
            elif c[1] != r["level"] or c[2] != r["stage"]:
                fail("ids", f"line {ln.no}: {rid} reads {c[1]} {c[2]}, the CSV has {r['level']} {r['stage']}")
            elif not c[3] or not c[4]:
                fail("ids", f"line {ln.no}: {rid} has no requirement or no acceptance")
    for rid in by_id:
        if defined[rid] != 1:
            fail("ids", f"{rid} is defined {defined[rid]} times")
    ok("ids", f"{len(by_id)} ids, {sum(1 for r in by_id if defined[r] == 1)} defined exactly once")


def check_levels(reqs):
    for r in reqs:
        if r["level"] not in LEVELS:
            fail("levels", f"{r['id']}: level {r['level']!r}")
        if r["stage"] not in STAGES:
            fail("stages", f"{r['id']}: stage {r['stage']!r}")
        if (r["stage"] == "void") != (r["disposition"] == "void"):
            fail("stages", f"{r['id']}: stage {r['stage']} with disposition {r['disposition']}")
    stages, levels = Counter(r["stage"] for r in reqs), Counter(r["level"] for r in reqs)
    ok("stages", ", ".join(f"{s} {stages[s]}" for s in STAGES))
    ok("levels", ", ".join(f"{k} {levels[k]}" for k in ("MUST", "SHOULD", "MAY")))
    return stages


def check_seams(lines, reqs, stages):
    """Every id of a build stage sits in exactly one seam of its stage; spec and withdrawn ids in none."""
    by_id = {r["id"]: r for r in reqs}
    where = {}
    seams = 0
    count_row = None
    order, closing, humans = [], [], []
    for ln in lines:
        if ln.part != "11" or ln.fence or not ln.section:
            continue
        if ln.section.startswith("11.2 "):
            m = re.match(r"\| (M\d[abc]?)\.(\d+) \|", ln.text)
            if not m:
                continue
            seams += 1
            order.append(f"{m.group(1)}.{m.group(2)}")
            for group in cells(ln.text)[2].split("·"):
                fam, _, nums = group.strip().partition(" ")
                for piece in nums.split(","):
                    a, _, b = piece.strip().partition("–")
                    for n in range(int(a), int(b or a) + 1):
                        where.setdefault(f"REQ-{fam}-{n:02d}", []).append((m.group(1), f"{m.group(1)}.{m.group(2)}"))
        elif ln.section.startswith("11.8 "):
            m = re.match(r"\| (H\d+) \|", ln.text)
            if m and len(cells(ln.text)) == 5:
                humans.append(m.group(1))
        elif ln.section.startswith("11.1 ") and re.fullmatch(r"\|( \d+ \|){10}", ln.text.strip()):
            count_row = [int(c) for c in cells(ln.text)]
        elif ln.section.startswith("11.1 "):
            m = re.fullmatch(r"\| (" + ID.pattern + r") \| [^|]+ \| (M\d[abc]?\.\d+(?:, M\d[abc]?\.\d+)*) \|", ln.text.strip())
            if m:
                closing.append((m.group(1), m.group(2).split(", ")))
    for rid, closes in closing:
        own = where.get(rid, [("", "")])[0][1]
        for seam in closes:
            if seam not in order or own not in order:
                fail("seams", f"§11.1 closes {rid} at {seam}: the id or the seam is not in §11.2")
            elif order.index(seam) <= order.index(own):
                fail("seams", f"§11.1 closes {rid} at {seam}, which is not later than its seam {own}")
    if len({rid for rid, _ in closing}) != len(closing):
        fail("seams", "§11.1 lists an id twice in its closing clauses")
    if len(closing) != CLOSING_IDS:
        fail("seams", f"§11.1 lists {len(closing)} ids with a clause that closes later, {CLOSING_IDS} expected")
    if len(humans) != HUMAN_ROWS or len(set(humans)) != len(humans):
        fail("seams", f"§11.8 schedules {len(humans)} HUMAN rows ({', '.join(humans)}), {HUMAN_ROWS} expected")
    for rid, places in where.items():
        if rid not in by_id:
            fail("seams", f"{rid} is in a seam but unknown")
        elif by_id[rid]["stage"] not in BUILD_STAGES:
            fail("seams", f"{rid} is {by_id[rid]['stage']} but sits in seam {places[0][1]}")
        elif len(places) != 1 or places[0][0] != by_id[rid]["stage"]:
            fail("seams", f"{rid} (stage {by_id[rid]['stage']}) sits in {[p[1] for p in places]}")
    for rid, r in by_id.items():
        if r["stage"] in BUILD_STAGES and rid not in where:
            fail("seams", f"{rid} is in no seam")
    want = [stages[s] for s in STAGES] + [len(reqs)]
    if count_row != want:
        fail("seams", f"§11.1 counts {count_row}, the CSV gives {want}")
    ok("seams", f"{seams} seams carry {len(where)} ids; {stages['void']} withdrawn and {stages['spec']} spec ids in none; "
                f"{len(closing)} ids have a clause that closes later; {len(humans)} HUMAN rows in §11.8")


def check_refs(lines, heads, reqs):
    parts = {ln.part for ln in lines if ln.part}
    appendices = {ln.appendix for ln in lines if ln.appendix}
    total = 0
    for ln in lines:
        if ln.fence:
            continue
        text = re.sub(r"\d\d_[A-F]\d(?:'s)? §\d+(?:\.\d+)*", "", ln.text)
        for m in re.finditer(r"§(\d+(?:\.\d+){1,2})(?:[–-](\d+(?:\.\d+){1,2}))?", text):
            for number in filter(None, m.groups()):
                total += 1
                if number not in heads:
                    fail("references", f"line {ln.no}: §{number} does not exist")
        for m in re.finditer(r"\bPart (\d\d)(?:'s)? §(\d+)\.", text):
            if int(m.group(1)) != int(m.group(2)):
                fail("references", f"line {ln.no}: {m.group(0)} crosses parts")
        for m in re.finditer(r"\bPart (\d\d)\b", text):
            if m.group(1) not in parts:
                fail("references", f"line {ln.no}: Part {m.group(1)} does not exist")
        for m in re.finditer(r"\bAppendix ([A-Z])\b", text):
            if m.group(1) not in appendices:
                fail("references", f"line {ln.no}: Appendix {m.group(1)} does not exist")
        for m in re.finditer(r"\]\(([^)\s]+)\)", re.sub(r"`[^`]*`", "", text)):
            target = m.group(1).split("#")[0]
            if target and not re.match(r"[a-z]+:", target) and not (DOCS / target).exists():
                fail("references", f"line {ln.no}: link {m.group(1)} does not resolve from docs/")
    for r in reqs:
        if r["section"] not in heads:
            fail("references", f"{r['id']}: section {r['section']} does not exist")
    ok("references", f"{total} section references resolve to {len(heads)} headings")


def check_registers(lines):
    for name, pattern, width in (("Q", r"Q-(\d+)", 100), ("S", r"S-(\d{2,3})", None)):
        rows_ = Counter()
        for ln in lines:
            if ln.appendix == "B":
                m = re.match(r"\| " + pattern + r" \|", ln.text)
                if m:
                    rows_[int(m.group(1))] += 1
        last = max(rows_, default=0)
        if width and last != width:
            fail("registers", f"{name}-1 to {name}-{width} expected, the last row is {name}-{last}")
        for n in range(1, last + 1):
            if rows_[n] != 1:
                fail("registers", f"{name}-{n} has {rows_[n]} rows in Appendix B")
        for ln in lines:
            if ln.fence:
                continue
            for m in re.finditer(r"\b" + pattern + r"\b", ln.text):
                if int(m.group(1)) not in rows_:
                    fail("registers", f"line {ln.no}: {m.group(0)} has no row in Appendix B")
        ok("registers", f"{name}: {len(rows_)} rows, every reference defined")


def check_strings(text, lines):
    sources = {"spec": text}
    for path in sorted(HERE.iterdir()):
        if path.suffix in (".md", ".csv", ".sh", ".py"):
            sources[path.name] = path.read_text()
    for name, body in sources.items():
        for no, raw in enumerate(body.splitlines(), 1):
            for label, pattern in FORBIDDEN.items():
                if label == "unfinished text" and name not in ("spec",):
                    continue
                m = re.search(pattern, raw)
                if m:
                    fail("strings", f"{name}:{no}: {label}: {m.group(0)[:40]}")
            for token in re.findall(r"[a-z0-9]+", raw.lower()):
                if hashlib.sha256(token.encode()).hexdigest() in TOKEN_HASHES:
                    fail("strings", f"{name}:{no}: names the prior design input")
    for ln in lines:
        if EDGE_NAME.search(ln.text) and ln.part != "02" and ln.appendix != "B":
            fail("strings", f"line {ln.no}: names an edge vendor outside the decision register and Part 02 (REQ-F1-26)")
    ok("strings", f"{len(sources)} files scanned")


def check_index(text, reqs):
    if index_block(reqs) not in text:
        fail("index", "Appendix A differs from requirements.csv; run BUILD.sh")
    ok("index", f"Appendix A lists {len(reqs)} ids")


def main(argv):
    if argv == ["--write-index"]:
        write_index()
        return 1 if failures else 0
    spec = pathlib.Path(argv[0]) if argv else SPEC
    text = spec.read_text()
    reqs = rows()
    lines, heads = parse(text)
    check_ids(lines, reqs)
    stages = check_levels(reqs)
    check_seams(lines, reqs, stages)
    check_refs(lines, heads, reqs)
    check_registers(lines)
    check_strings(text, lines)
    check_index(text, reqs)
    print("\n".join(report + failures))
    print(f"{'FAILED' if failures else 'PASSED'}: {len(failures)} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
