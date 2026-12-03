#!/usr/bin/env python3
"""Extract the overview page's two diagrams as standalone SVGs for the README.

The HTML page is the single source. This writes, next to it:
  architecture-light.svg, architecture-dark.svg  (the system map)
  search-light.svg, search-dark.svg              (the search pipeline)

Each SVG carries its own <style> with the page's colours resolved for one theme,
because an image cannot read the page's CSS. Run with --check to fail when the
committed files differ from what the page would produce.
"""
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
PAGE = HERE / "episteme-search-overview.html"

# The page's light-dark() pairs. Dark backgrounds match GitHub's dark theme.
THEMES = {
    "light": dict(ink="#101211", mute="#585f5b", card="#ffffff", field="#b8f5d0",
                  pale="#ecfbf2", acc="#08774c", bg="#ffffff"),
    "dark": dict(ink="#eef1ef", mute="#a4aca7", card="#161b22", field="#11372a",
                 pale="#0f2219", acc="#b8f5d0", bg="#0d1117"),
}

STYLE = """
text{{font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;font-size:12px;fill:{ink}}}
.n{{font-weight:600;font-size:14px}}
.m{{fill:{mute}}}
.t{{font-size:11.5px;paint-order:stroke;stroke:{field};stroke-width:4px}}
.tw{{font-size:11.5px;paint-order:stroke;stroke:{bg};stroke-width:4px}}
.box{{fill:{card};stroke:{ink};stroke-width:1.2}}
.ext{{fill:{bg};stroke:{ink};stroke-width:1.2;stroke-dasharray:5 4}}
.w{{stroke:{ink};stroke-width:1.3;fill:none}}
.a{{stroke:{acc};stroke-width:2.2;fill:none}}
.zone{{fill:{field};stroke:{ink};stroke-width:1.5}}
.gcp{{fill:{pale};stroke:{ink};stroke-width:1;stroke-dasharray:2 3}}
.tip{{fill:{ink}}}
.tipa{{fill:{acc}}}
"""

DIAGRAMS = {"architecture": 'viewBox="0 0 1200 650"', "search": 'viewBox="0 0 1200 250"'}


def extract(page: str, marker: str) -> str:
    start = page.index(f'<svg class="map" {marker}')
    end = page.index("</svg>", start) + len("</svg>")
    return page[start:end]


def standalone(svg: str, theme: dict) -> str:
    width, height = re.search(r'viewBox="0 0 (\d+) (\d+)"', svg).groups()
    head = svg[: svg.index(">") + 1]
    body = svg[len(head):]
    head = re.sub(r' class="map"', "", head)
    head = re.sub(r' style="[^"]*"', "", head)
    head = head.replace("<svg ", f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" ', 1)
    body = body.replace(' fill="currentColor"', ' class="tip"')
    body = body.replace(' style="fill:var(--acc)"', ' class="tipa"')
    body = body.replace(' style="stroke:var(--acc);stroke-width:2"', ' style="stroke:{acc};stroke-width:2"'.format(**theme))
    body = body.replace(" flow", "")
    if "var(" in body:
        raise SystemExit("an unresolved CSS variable is left in the diagram")
    return head + "<style>" + STYLE.format(**theme) + "</style>" + body + "\n"


def main() -> int:
    check = "--check" in sys.argv[1:]
    page = PAGE.read_text()
    stale = []
    for name, marker in DIAGRAMS.items():
        svg = extract(page, marker)
        for theme_name, theme in THEMES.items():
            out = HERE / f"{name}-{theme_name}.svg"
            text = standalone(svg, theme)
            if check:
                if not out.exists() or out.read_text() != text:
                    stale.append(out.name)
            else:
                out.write_text(text)
    if stale:
        print("stale:", ", ".join(stale), "- run docs/overview/build_svgs.py")
        return 1
    print("svgs up to date" if check else "svgs written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
