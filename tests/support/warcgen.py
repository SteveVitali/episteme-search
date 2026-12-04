"""The synthetic WARC generator (spec §11.4.4 "Synthetic WARC"; REQ-E1-05; M0.5 owns it, with its manifest format and
the canary helper).

Every page is authored for the project, from an invented vocabulary, over reserved names (``*.example``, ``*.test``)
that the test registry maps (M0.4's ``tests/fixtures/registry/test-outlets.csv``); no page imitates a real outlet and
no third-party text is committed (I-6). The output is rebuilt byte for byte: every record ID, date and digest is
derived from the page, gzip members carry no time stamp, and the vocabulary is drawn with a seeded generator.

Outputs, under ``tests/fixtures/``:

- ``warc/*.warc.gz``: the WARC files this ticket's tests read (later tickets add their pages here, through ``FILES``);
- ``listings/<YYYY>/<MM>/warc.paths.gz``: listings in the archive's form, across a month boundary, each with a bad line
  (the recorded-vendor-output class of §11.4.4, synthetic here);
- ``warc/MANIFEST.json``: every generated file, and every record with its offset, length, host, pre-filter outcome
  under the test registry, payload SHA-256 and planted canaries. The repository scan (``tests/support/warcscan.py``)
  refuses any WARC payload not listed here.

The canary helper follows §11.5.2's word rule: one invented lower-case word of letters and digits, unique per class and
fixture document, so no stemmer or normalizer splits it. M1.3 owns the canary suite that scans for the words.

``python -m tests.support.warcgen`` (``make fixtures``) writes the outputs; ``--check`` fails when they differ.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import random
import re
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

from es.registry.hosts import prefilter_outcome
from tests.support.registry import RESERVED_SUFFIXES, fixture_matcher

__all__ = [
    "CANARY_CLASSES",
    "CANARY_FILES",
    "CANARY_WORD",
    "DATE",
    "DEDUP_FILES",
    "FILES",
    "FIXTURES",
    "LISTINGS",
    "MANIFEST",
    "PIPELINE_FILES",
    "S4_FILES",
    "Page",
    "build",
    "canary",
    "page",
    "pages",
    "plant",
]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
MANIFEST = "warc/MANIFEST.json"
GENERATOR = "tests/support/warcgen.py"

# §11.5.2's canary classes.
CANARY_CLASSES = ("BODY", "TEASER_BODY", "DENY_BODY", "DENY_TEASER", "DESC", "QUERY", "KEY", "TOKEN", "SECRET")
CANARY_WORD = re.compile(r"[a-z][a-z0-9]*[0-9][a-z0-9]*")


def canary(cls: str, document: str) -> str:
    """The canary word of ``cls`` for one fixture document: lower-case letters and digits, starting with ``zq`` and
    ending with a digit, so no English stem or normalizer splits it; unique per (class, document)."""
    if cls not in CANARY_CLASSES:
        raise ValueError(f"unknown canary class {cls!r}")
    digest = hashlib.sha256(f"{cls}\x00{document}".encode()).hexdigest()
    return f"zq{cls.lower().replace('_', '')[:4]}{digest[:10]}{int(digest[10:12], 16) % 10}"


def plant(text: str, word: str) -> str:
    """Append one sentence carrying ``word`` (a canary) to ``text``."""
    if not CANARY_WORD.fullmatch(word):
        raise ValueError(f"{word!r} breaks the canary word rule")
    return f"{text} The filing reference is {word}."


# ---------------------------------------------------------------------------------------------------------------------
# Authored text: an invented vocabulary, combined with a generator seeded by the page key.

_PLACES = ("Northbrook", "Elm Harbor", "Westvale", "Cedar Point", "Lakemont", "Brightwater", "Fernhill", "Stonebridge")
_SUBJECTS = (
    "the town council",
    "the school board",
    "the county planning office",
    "a neighborhood transit group",
    "the harbor authority",
    "volunteers from the public library",
    "the parks department",
    "the water utility",
)
_VERBS = ("approved", "debated", "postponed", "announced", "reviewed", "funded", "questioned", "endorsed")
_OBJECTS = (
    "a plan to repair the old footbridge",
    "new summer hours for the public pool",
    "a study of traffic along the main avenue",
    "a small grant for the community garden",
    "the budget for snow clearing next winter",
    "a proposal to light the riverside path",
    "repairs to the roof of the town hall",
    "a schedule for the weekend farmers market",
)
_TAILS = (
    "after a long public hearing on Tuesday evening.",
    "following months of discussion among residents.",
    "by a narrow vote of five to four.",
    "while several neighbors asked for more detail.",
    "and promised a second meeting before the end of the month.",
    "despite concerns about the cost of materials.",
)
_QUOTES = (
    '"We expect the work to begin in the spring," said a spokesperson for the office.',
    '"Residents have waited a long time for this," one member of the board said.',
    '"The numbers still need a careful look," a local business owner told the meeting.',
    "Officials said a summary of the decision would be posted at the town hall.",
)

_ES_SENTENCES = (
    "El ayuntamiento aprobó el martes un plan para reparar el puente viejo del río.",
    "Los vecinos pidieron más información sobre el costo de las obras.",
    "La biblioteca municipal abrirá también los domingos durante el verano.",
    "Según el concejo, la feria de artesanía se celebrará en la plaza mayor.",
    "Varios comerciantes dijeron que esperan más visitantes este año.",
    "La alcaldía publicará un resumen de la decisión en su tablón de anuncios.",
)


def english_paragraphs(key: str, words: int) -> list[str]:
    """At least ``words`` words of invented English news prose, in paragraphs of three sentences."""
    rng = random.Random(f"en:{key}")  # noqa: S311 -- fixture text, not a secret
    sentences: list[str] = []
    while sum(len(s.split()) for s in sentences) < words:
        if sentences and rng.random() < 0.25:
            sentences.append(rng.choice(_QUOTES))
        else:
            sentences.append(
                f"In {rng.choice(_PLACES)}, {rng.choice(_SUBJECTS)} {rng.choice(_VERBS)} "
                f"{rng.choice(_OBJECTS)} {rng.choice(_TAILS)}"
            )
    return [" ".join(sentences[i : i + 3]) for i in range(0, len(sentences), 3)]


def spanish_paragraphs(key: str, sentences: int) -> list[str]:
    rng = random.Random(f"es:{key}")  # noqa: S311 -- fixture text, not a secret
    chosen = [rng.choice(_ES_SENTENCES) for _ in range(sentences)]
    return [" ".join(chosen[i : i + 3]) for i in range(0, len(chosen), 3)]


# ---------------------------------------------------------------------------------------------------------------------
# Pages and files


DATE = "2026-01-31T23:50:00Z"  # synthetic capture time of every fixture record (not an observation date)


@dataclass(frozen=True)
class Page:
    """One synthetic capture. ``canaries`` maps a class to its planted word. ``head`` and ``body_html``, when set,
    replace the generated head content and body (M0.6's authored pages, ``tests/support/s4pages.py``); ``headers``
    are extra HTTP response headers and ``warc_date`` the record's WARC-Date."""

    key: str
    url: str
    lang: str
    title: str
    description: str
    paragraphs: tuple[str, ...]
    canaries: dict[str, str] = field(default_factory=dict, compare=False)
    extra_bytes: int = 0  # whitespace appended inside the body (the over-size payload)
    head: str | None = None
    body_html: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    warc_date: str = DATE

    @property
    def host(self) -> str:
        return self.url.split("/")[2]

    @property
    def body_text(self) -> str:
        return "\n\n".join(self.paragraphs)

    def html(self) -> bytes:
        if self.head is not None or self.body_html is not None:
            head = self.head if self.head is not None else ""
            body = self.body_html if self.body_html is not None else ""
            return f'<!doctype html><html lang="{self.lang}"><head>{head}</head><body>{body}</body></html>\n'.encode()
        paragraphs = "".join(f"<p>{p}</p>" for p in self.paragraphs)
        padding = " " * self.extra_bytes
        return (
            f'<!doctype html><html lang="{self.lang}"><head><meta charset="utf-8"><title>{self.title}</title>'
            f'<meta name="description" content="{self.description}"></head>'
            f"<body><article><h1>{self.title}</h1>{paragraphs}{padding}</article></body></html>\n"
        ).encode()


def page(key: str, url: str, *, lang: str = "en", words: int = 140, extra_bytes: int = 0) -> Page:
    """A page: English prose of ``words`` words (with a BODY canary when long enough to be full text), or Spanish."""
    title = f"Local report {key.replace('-', ' ')}"
    description = plant(f"A short summary of {key.replace('-', ' ')}.", canary("DESC", key))
    canaries = {"DESC": canary("DESC", key)}
    if lang == "es":
        paragraphs = spanish_paragraphs(key, max(3, words // 12))
    else:
        paragraphs = english_paragraphs(key, words)
        if words >= 100:
            canaries["BODY"] = canary("BODY", key)
            paragraphs[-1] = plant(paragraphs[-1], canaries["BODY"])
    return Page(key, url, lang, title, description, tuple(paragraphs), canaries, extra_bytes)


_DATE = DATE


def _record_id(name: str) -> str:
    return f"<urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'episteme-search-fixture:' + name)}>"


@dataclass(frozen=True)
class Corrupt:
    """A member whose deflate data is damaged after its gzip header (``of`` is the page it was made from)."""

    of: Page


@dataclass(frozen=True)
class Request:
    """A ``request`` record (not a capture: the reader skips it)."""

    of: Page


type Item = Page | Corrupt | Request


def _portable(member: bytes) -> bytes:
    """The gzip member with its header's OS byte set to 255 ("unknown", as Python's ``gzip`` writes it): zlib writes
    the build platform's code there (3 on Linux, 19 on macOS), which would make the rebuild differ by platform."""
    if member[:3] != b"\x1f\x8b\x08":
        raise ValueError("not a gzip member")
    return member[:9] + b"\xff" + member[10:]


def _member(writer_buffer: io.BytesIO, name: str, item: Page | Request) -> bytes:
    start = writer_buffer.tell()
    writer = WARCWriter(writer_buffer, gzip=True)
    target = item if isinstance(item, Page) else item.of
    headers = {
        "WARC-Record-ID": _record_id(f"{name}:{type(item).__name__}:{target.key}"),
        "WARC-Date": target.warc_date,
    }
    if isinstance(item, Page):
        fields = [("Content-Type", "text/html; charset=utf-8"), *item.headers]
        http = StatusAndHeaders("200 OK", fields, protocol="HTTP/1.1")
        html = item.html()  # a length given: warcio then needs no temporary file for the digest
        record = writer.create_warc_record(
            target.url,
            "response",
            payload=io.BytesIO(html),
            length=len(html),
            http_headers=http,
            warc_headers_dict=headers,
        )
    else:
        path = "/" + target.url.split("/", 3)[3]
        http = StatusAndHeaders(f"GET {path} HTTP/1.1", [("Host", target.host)], is_http_request=True)
        record = writer.create_warc_record(target.url, "request", http_headers=http, warc_headers_dict=headers)
    writer.write_record(record)
    return _portable(writer_buffer.getvalue()[start:])


def _warcinfo(name: str) -> bytes:
    buffer = io.BytesIO()
    writer = WARCWriter(buffer, gzip=True)
    info = f"software: {GENERATOR}\r\nformat: WARC File Format 1.1\r\ndescription: synthetic fixture {name}\r\n"
    record = writer.create_warc_record(
        "",
        "warcinfo",
        payload=io.BytesIO(info.encode()),
        length=len(info.encode()),
        warc_content_type="application/warc-fields",
        warc_headers_dict={"WARC-Record-ID": _record_id(f"{name}:warcinfo"), "WARC-Date": _DATE, "WARC-Filename": name},
    )
    writer.write_record(record)
    return _portable(buffer.getvalue())


def _damage(member: bytes) -> bytes:
    damaged = bytearray(member)
    for i in range(24, min(len(damaged) - 8, 120)):
        damaged[i] ^= 0x5A
    return bytes(damaged)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _outcome(host: str) -> str:
    return prefilter_outcome(fixture_matcher().match(host)).value


def build_warc(name: str, items: Sequence[Item]) -> tuple[bytes, list[dict[str, Any]]]:
    """The file's bytes and its manifest records."""
    out = io.BytesIO()
    records: list[dict[str, Any]] = []
    info = _warcinfo(name)
    records.append({"offset": 0, "length": len(info), "type": "warcinfo"})
    out.write(info)
    for item in items:
        if isinstance(item, Corrupt):
            member = _damage(_member(io.BytesIO(), name, item.of))
            records.append({"offset": out.tell(), "length": len(member), "type": "corrupt", "page": item.of.key})
        else:
            member = _member(io.BytesIO(), name, item)
            entry: dict[str, Any] = {"offset": out.tell(), "length": len(member)}
            if isinstance(item, Request):
                entry |= {"type": "request", "page": item.of.key, "target_uri": item.of.url}
            else:
                entry |= {
                    "type": "response",
                    "page": item.key,
                    "target_uri": item.url,
                    "host": item.host,
                    "lang": item.lang,
                    "prefilter": _outcome(item.host),
                    "payload_sha256": _sha(item.html()),
                    "words": len(item.body_text.split()),
                    "canaries": item.canaries,
                }
            records.append(entry)
        out.write(member)
    return out.getvalue(), records


def _mixed() -> list[Item]:
    council = page("gazette-council", "https://gazette.example/news/council-footbridge")
    return [
        Request(council),
        council,
        page("gazette-www-pool", "https://www.gazette.example/news/pool-hours"),
        page("tribune-subdomain-transit", "https://news.tribune.test/local/transit-study"),
        page("capitol-grant", "https://capitol-bulletin.test/releases/garden-grant"),
        page("aggregator-roundup", "https://aggregator.example/roundup/today"),
        page("noticias-presupuesto", "https://noticias.example/ciudad/presupuesto", lang="es"),
        page("blocked-harbor", "https://blocked-courier.test/news/harbor"),
        page("unlisted-story", "https://unlisted.example/story/one"),
        page("nowhere-www", "https://www.nowhere.test/a"),
        page("gazette-feria-es", "https://gazette.example/es/feria", lang="es"),
        page("tribune-brief", "https://tribune.test/brief/weather", words=40),
        page("index-optout-library", "https://index-optout.example/news/library"),
    ]


def _series(prefix: str, n: int) -> list[Page]:
    hosts = ("gazette.example", "tribune.test", "capitol-bulletin.test")
    return [page(f"{prefix}-{i:02d}", f"https://{hosts[i % 3]}/{prefix}/{i:02d}") for i in range(n)]


def _files() -> dict[str, list[Item]]:
    corrupt_pages = _series("corrupt", 5)
    tail_pages = _series("tail", 3)
    big = page("oversize-payload", "https://gazette.example/oversize", extra_bytes=16 * 2**20 + 1)
    return {
        "mixed.warc.gz": _mixed(),
        "segments.warc.gz": list(_series("segment", 12)),
        "corrupt.warc.gz": [*corrupt_pages[:2], Corrupt(corrupt_pages[2]), *corrupt_pages[3:]],
        "corrupt-tail.warc.gz": [*tail_pages[:2], Corrupt(tail_pages[2])],
        "oversize.warc.gz": [
            page("oversize-before", "https://tribune.test/a"),
            big,
            page("oversize-after", "https://tribune.test/b"),
        ],
    }


def _s4_files() -> dict[str, list[Item]]:
    from tests.support.s4pages import s4_pages

    return {"extract.warc.gz": list(s4_pages())}


def _dedup_files() -> dict[str, list[Item]]:
    from tests.support.dedup_pages import dedup_pages

    return {"dedup.warc.gz": list(dedup_pages())}


def _pipeline_files() -> dict[str, list[Item]]:
    from tests.support.pipeline_pages import handoff_pages, pipeline_pages

    return {"handoff.warc.gz": list(handoff_pages()), "pipeline.warc.gz": list(pipeline_pages())}


def _canary_files() -> dict[str, list[Item]]:
    from tests.support.canary_pages import canary_pages

    return {"canary.warc.gz": list(canary_pages())}


def pages() -> dict[str, Page]:
    """Every generated page by URL (a page may sit in more than one file; it is the same page)."""
    return {item.url: item for items in _files().values() for item in items if isinstance(item, Page)}


# The archive paths the fixture server serves each file at (a CC-NEWS-shaped name, so path rules hold).
FILES: dict[str, str] = {
    "mixed.warc.gz": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131221012-00101.warc.gz",
    "segments.warc.gz": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131225537-00102.warc.gz",
    "corrupt.warc.gz": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235301-00103.warc.gz",
    "corrupt-tail.warc.gz": "crawl-data/CC-NEWS/2026/02/CC-NEWS-20260201004410-00104.warc.gz",
    "oversize.warc.gz": "crawl-data/CC-NEWS/2026/02/CC-NEWS-20260201013322-00105.warc.gz",
}

# M0.6's S4 pages (tests/support/s4pages.py): served by the fixture server to S4's tests, listed in no listing.
S4_FILES: dict[str, str] = {
    "extract.warc.gz": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131235959-00106.warc.gz",
}

# M0.7's identity and dedup pages (tests/support/dedup_pages.py): read in place by its tests, listed in no listing.
DEDUP_FILES: dict[str, str] = {
    "dedup.warc.gz": "crawl-data/CC-NEWS/2026/02/CC-NEWS-20260201060000-00107.warc.gz",
}

# M0.8's pipeline pages (tests/support/pipeline_pages.py): read by the pipeline's tests, listed in no listing.
PIPELINE_FILES: dict[str, str] = {
    "handoff.warc.gz": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131230000-00108.warc.gz",
    "pipeline.warc.gz": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131231500-00109.warc.gz",
}

# M1.3's display and canary pages (tests/support/canary_pages.py): read by the canary suite and the K4 test, listed in
# no listing.
CANARY_FILES: dict[str, str] = {
    "canary.warc.gz": "crawl-data/CC-NEWS/2026/01/CC-NEWS-20260131232000-00110.warc.gz",
}

# Listings across the January/February 2026 boundary. Each holds one bad line: a path of another month in January's,
# a name without ``.gz`` in February's. The late January file is listed in January's listing (§4.3).
LISTINGS: dict[str, list[str]] = {
    "2026/01": [
        FILES["mixed.warc.gz"],
        FILES["segments.warc.gz"],
        FILES["corrupt.warc.gz"],
        FILES["corrupt-tail.warc.gz"],
    ],
    "2026/02": [
        FILES["corrupt-tail.warc.gz"],
        FILES["oversize.warc.gz"],
        FILES["oversize.warc.gz"].removesuffix(".gz"),
    ],
}


def build() -> dict[str, bytes]:
    """Every output, by path under ``tests/fixtures/``."""
    outputs: dict[str, bytes] = {}
    manifest: dict[str, Any] = {
        "generator": GENERATOR,
        "registry": "tests/fixtures/registry/test-outlets.csv",
        "files": {},
    }
    archive_paths = {**FILES, **S4_FILES, **DEDUP_FILES, **PIPELINE_FILES, **CANARY_FILES}
    built = {**_files(), **_s4_files(), **_dedup_files(), **_pipeline_files(), **_canary_files()}
    for name, items in built.items():
        data, records = build_warc(name, items)
        rel = f"warc/{name}"
        outputs[rel] = data
        manifest["files"][rel] = {
            "archive_path": archive_paths[name],
            "sha256": _sha(data),
            "size": len(data),
            "records": records,
        }
    for month, lines in LISTINGS.items():
        rel = f"listings/{month}/warc.paths.gz"
        data = gzip.compress(("\n".join(lines) + "\n").encode(), compresslevel=9, mtime=0)
        outputs[rel] = data
        manifest["files"][rel] = {"sha256": _sha(data), "size": len(data), "lines": len(lines)}
    outputs[MANIFEST] = (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode()
    return outputs


def _differences(root: Path) -> list[str]:
    return [rel for rel, data in build().items() if not (root / rel).is_file() or (root / rel).read_bytes() != data]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.support.warcgen", description="build the WARC fixtures")
    parser.add_argument("--check", action="store_true", help="fail when a committed output differs from a rebuild")
    args = parser.parse_args(argv)
    if args.check:
        stale = _differences(FIXTURES)
        for rel in stale:
            print(f"warcgen: stale {rel} (run make fixtures)", file=sys.stderr)
        return 1 if stale else 0
    for rel, data in build().items():
        target = FIXTURES / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    print(f"warcgen: wrote {len(build())} files under tests/fixtures/ (reserved names: {', '.join(RESERVED_SUFFIXES)})")
    return 0


if __name__ == "__main__":
    # Run through the imported module, so pages authored in other modules (s4pages) share its Page class.
    from tests.support import warcgen  # noqa: PLW0406 - the one Page class s4pages also imports

    sys.exit(warcgen.main())
