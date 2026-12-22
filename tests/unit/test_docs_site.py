"""The docs build (spec Part 08 §8.9 "Docs build", §8.8's changelog; M4b.3): REQ-C6-26 (the build fails on a broken
link and on an operation missing from the reference; the Atom feed validates), the docs checklists of REQ-A1-09,
REQ-B2-43 and REQ-B2-33, REQ-C4-32's docs leg, quotas from configuration (Part 10 §10.5), and the Markdown subset.

The repository's own docs are checked for what must hold at every commit (statements present, links resolving, the
feed valid), never for their current wording or counts; the failure cases run on sources planted in ``tmp_path``."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

import es.console.site as site_module
from es.config.quotas import load_quotas
from es.console.markdown import render
from es.console.site import CHANGELOG, SOURCES, DocsBuildError, Site, build_site, changelog_entries
from tests.support.console import built_site

ATOM = "{http://www.w3.org/2005/Atom}"


def _text(html: str) -> str:
    """A page's visible text, whitespace collapsed."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace("&#x27;", "'").replace("&quot;", '"')


def _plant(tmp_path: Path, pages: dict[str, str], changelog: str | None = None) -> tuple[Path, Path]:
    sources = tmp_path / "site"
    sources.mkdir(parents=True)
    for name, text in pages.items():
        (sources / name).write_text(text, encoding="utf-8")
    log = tmp_path / "CHANGELOG.md"
    log.write_text(changelog or "# Changelog\n\n## 2026-12-01 — First\n\nText.\n", encoding="utf-8")
    return sources, log


def _document() -> dict[str, Any]:
    from es.api.app import create_app

    return create_app().openapi()


# ---- the repository's docs ----------------------------------------------------------------------------------------


def test_the_repository_docs_build_with_every_operation_and_schema_in_the_reference() -> None:
    site, document = built_site(), _document()
    reference = site.pages["/docs/reference"].html
    for path, methods in document["paths"].items():
        for method, op in methods.items():
            assert f'id="op-{op["operationId"]}"' in reference, (method, path)
    for name in document["components"]["schemas"]:
        assert f'id="schema-{name}"' in reference, name
    assert {"/", "/docs", "/docs/reference", "/changelog"} <= set(site.pages)


def test_no_page_carries_script_or_fetches_from_elsewhere() -> None:
    for path, page in built_site().pages.items():
        assert "<script" not in page.html.lower(), path
        assert not re.search(r"<(img|link|iframe|object|embed)\b", page.html, re.IGNORECASE), path
        assert not re.search(r"\son[a-z]+\s*=", page.html, re.IGNORECASE), path


def test_req_a1_09_the_coverage_docs_state_the_lag_and_the_ccbot_exclusion() -> None:
    text = _text(built_site().pages["/docs/coverage"].html)
    assert "roughly 3 hours behind publication at the median" in text
    assert "up to a day at the 95th percentile" in text
    assert "excludes publishers who block Common Crawl's crawler, CCBot" in text


def test_req_b2_43_the_docs_credit_cc_news_and_say_how_a_publisher_blocks_ccbot() -> None:
    page = built_site().pages["/docs/coverage"]
    assert "Common Crawl's CC-NEWS" in _text(page.html) and "seed corpus" in _text(page.html)
    assert 'href="https://commoncrawl.org"' in page.html
    assert "User-agent: CCBot\nDisallow: /" in page.html


def test_req_b2_33_the_docs_carry_the_accuracy_notice() -> None:
    notice = "Statements in AI output should not be relied on without checking their accuracy"
    pages = built_site().pages
    assert notice in _text(pages["/docs/ai-output"].html)
    assert notice in _text(pages["/"].html)


def test_req_c4_32_the_docs_describe_the_ai_label_model_and_provenance_fields() -> None:
    pages = built_site().pages
    labels = _text(pages["/docs/ai-output"].html)
    for field in ("ai_generated", "model", "provenance"):
        assert f"{field} " in labels, field
    reference = pages["/docs/reference"].html
    for schema in ("Summary", "AskData"):
        section = reference.split(f'id="schema-{schema}"', 1)[1].split("<h3", 1)[0]
        for field in ("ai_generated", "model", "provenance"):
            assert f"<code>{field}</code>" in section, (schema, field)


def test_the_quotas_page_renders_the_values_of_configuration(tmp_path: Path) -> None:
    quotas = (Path(site_module.__file__).parents[2] / "config" / "quotas.toml").read_text(encoding="utf-8")
    changed = tmp_path / "quotas.toml"
    changed.write_text(quotas.replace("search_daily = 500", "search_daily = 777"), encoding="utf-8")
    built = build_site(quotas=load_quotas(changed), document=_document())
    assert "<td>Searches a day</td><td>777</td>" in built.pages["/docs/quotas"].html
    assert "<td>Searches a day</td><td>500</td>" not in built.pages["/docs/quotas"].html


def test_the_changelog_feed_is_valid_atom() -> None:
    feed = ET.fromstring(built_site().atom)  # noqa: S314 -- our own build's output
    assert feed.tag == f"{ATOM}feed"
    for name in ("id", "title", "updated"):  # RFC 4287 §4.1.1: exactly one each
        assert len(feed.findall(f"{ATOM}{name}")) == 1, name
    assert feed.find(f"{ATOM}author/{ATOM}name") is not None
    assert feed.find(f"{ATOM}link[@rel='self']") is not None
    entries = feed.findall(f"{ATOM}entry")
    assert entries
    ids = []
    for entry in entries:
        for name in ("id", "title", "updated"):  # §4.1.2
            assert len(entry.findall(f"{ATOM}{name}")) == 1, name
        assert entry.find(f"{ATOM}link[@rel='alternate']") is not None
        content = entry.find(f"{ATOM}content")
        assert content is not None and content.get("type") == "html"
        ids.append(entry.findtext(f"{ATOM}id"))
    assert len(ids) == len(set(ids)) and all(i and i.startswith("tag:") for i in ids)
    stamps = [feed.findtext(f"{ATOM}updated"), *(e.findtext(f"{ATOM}updated") for e in entries)]
    for stamp in stamps:  # RFC 3339 date-times
        assert stamp and datetime.fromisoformat(stamp).tzinfo is not None
    assert stamps[0] == max(s for s in stamps[1:] if s)
    days = [e[0] for e in changelog_entries(CHANGELOG.read_text(encoding="utf-8"))]
    assert len(days) == len(entries)


def test_the_built_site_round_trips_through_its_file(tmp_path: Path) -> None:
    built = built_site()
    path = tmp_path / "site.json"
    path.write_text(built.to_json(), encoding="utf-8")
    assert Site.load(path) == built
    assert Site.load(tmp_path / "missing.json") is None


# ---- the build's refusals -----------------------------------------------------------------------------------------


def test_a_broken_internal_link_or_anchor_fails_the_build(tmp_path: Path) -> None:
    for link, message in (("/docs/nowhere", "broken internal link"), ("/docs#missing", "anchor"),
                          ("docs/index", "only /, #"), ("/coverage#items", "broken internal link")):  # fmt: skip
        sources, log = _plant(tmp_path / link.replace("/", "_").replace("#", "-"),
                              {"index.md": f"# Docs\n\nSee [there]({link}).\n"})  # fmt: skip
        with pytest.raises(DocsBuildError, match=message):
            build_site(sources=sources, changelog=log, document=_document())
    sources, log = _plant(
        tmp_path / "fine", {"index.md": "# Docs\n\n[a](/docs#docs) [b](/coverage) [c](https://x.example)\n"}
    )
    build_site(sources=sources, changelog=log, document=_document())


def test_an_operation_or_schema_missing_from_the_reference_fails_the_build(monkeypatch: pytest.MonkeyPatch) -> None:
    from es.console.pages import render as real  # what site.py renders the reference with

    def dropping(name: str, **context: Any) -> str:  # a template that loses one operation and one schema
        html = real(name, **context)
        return (
            html.replace('id="op-ep_01"', "").replace('id="schema-Summary"', "") if name == "_reference.html" else html
        )

    monkeypatch.setattr(site_module, "render_template", dropping)
    with pytest.raises(DocsBuildError, match=r"operation op-ep_01 missing.*schema schema-Summary missing"):
        build_site(document=_document())


def test_a_source_naming_an_unknown_value_or_a_malformed_changelog_fails_the_build(tmp_path: Path) -> None:
    sources, log = _plant(tmp_path / "a", {"index.md": "# Docs\n\n{{ plan.no_such_quota }}\n"})
    with pytest.raises(DocsBuildError, match=r"index\.md"):
        build_site(sources=sources, changelog=log, document=_document())
    sources, log = _plant(tmp_path / "b", {"index.md": "# Docs\n"}, "## 2026-12-01 — Old\n\n## 2026-12-02 — New\n")
    with pytest.raises(DocsBuildError, match="newest first"):
        build_site(sources=sources, changelog=log, document=_document())
    sources, log = _plant(tmp_path / "c", {"index.md": "# Docs\n"}, "## December — Undated\n")
    with pytest.raises(DocsBuildError, match="YYYY-MM-DD"):
        build_site(sources=sources, changelog=log, document=_document())
    sources, log = _plant(tmp_path / "d", {"index.md": "# Docs\n"}, "## 2026-12-01 — Same\n\n## 2026-12-01 — Same\n")
    with pytest.raises(DocsBuildError, match="share a date and title"):
        build_site(sources=sources, changelog=log, document=_document())
    sources, log = _plant(tmp_path / "e", {"index.md": "# Docs\n"}, "## 2026-12-01 — Bad\n\n[x](javascript:y)\n")
    with pytest.raises(DocsBuildError, match=r"CHANGELOG\.md: link"):
        build_site(sources=sources, changelog=log, document=_document())
    assert SOURCES.is_dir()


# ---- the Markdown subset -------------------------------------------------------------------------------------------


def test_markdown_escapes_every_character_of_the_source() -> None:
    out = render('# T\n\n<script>alert(1)</script> [x](https://a.example/"a") **<b>**\n\n```\n<i>code</i>\n```\n')
    assert "<script" not in out.html and "&lt;script&gt;" in out.html
    assert 'href="https://a.example/&quot;a&quot;"' in out.html and "<strong>&lt;b&gt;</strong>" in out.html
    for target in ("javascript:alert(1)", "data:text/html,x", "mailto:a@example.com", "relative/page"):
        with pytest.raises(ValueError, match="only /, #"):
            render(f"[x]({target})")
    assert "<pre><code>&lt;i&gt;code&lt;/i&gt;</code></pre>" in out.html


def test_markdown_renders_the_subset_with_anchors_and_links() -> None:
    out = render("# Title {#top}\n\nA `code` and *em* and [link](/docs#top).\n\n- one\n  more\n- two\n\n1. first\n"
                 "\n| a | b |\n|---|---|\n| 1 | 2 |\n\n## Second part\n")  # fmt: skip
    assert out.title == "Title" and out.anchors == {"top", "second-part"}
    assert out.links == ["/docs#top"]
    resumed = render("1. one\n\n```\nx\n```\n\n2. two\n").html  # a numbered list resumed after a code block
    assert "<ol><li>one</li></ol>" in resumed and '<ol start="2"><li>two</li></ol>' in resumed
    assert "<ul><li>one more</li><li>two</li></ul>" in out.html and "<ol><li>first</li></ol>" in out.html
    assert "<table><thead><tr><th>a</th><th>b</th></tr></thead><tbody><tr><td>1</td><td>2</td></tr>" in out.html
    assert "<code>code</code>" in out.html and "<em>em</em>" in out.html
    with pytest.raises(ValueError, match="appears twice"):
        render("# A\n\n# A\n")
